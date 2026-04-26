use axum::{
    extract::{Path, Json, State},
    http::StatusCode,
    routing::{get, post},
    Router,
};
use chrono::Utc;
use serde::{Deserialize, Serialize};
use std::path::PathBuf;
use std::sync::Arc;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::Command;
use tokio::sync::RwLock;
use tokio::time::{sleep, Duration};
use uuid::Uuid;
use std::collections::HashMap;

const JOURNAL_FILE: &str = "mediaforge-core-jobs.json";
#[cfg(windows)]
const CREATE_NEW_PROCESS_GROUP: u32 = 0x00000200;

mod hw;
mod scheduler;
mod job;

use hw::HardwareProbe;
use job::{Job, JobState};

#[derive(Clone)]
pub struct AppState {
    jobs: Arc<RwLock<HashMap<String, Job>>>,
    hw_probe: Arc<HardwareProbe>,
    journal_path: Arc<PathBuf>,
    running_pids: Arc<RwLock<HashMap<String, u32>>>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct HealthReply {
    status: String,
    version: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct HardwareSnapshot {
    cpu_threads: usize,
    gpus: Vec<GpuInfo>,
    ffmpeg: FfmpegCapability,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct GpuInfo {
    name: String,
    vendor: String,
    vram_mb: u32,
    encoder_caps: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct FfmpegCapability {
    encoders: Vec<String>,
    hwaccels: Vec<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct CreateJobRequest {
    priority: Option<String>,
    pipeline: serde_json::Value,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct CreateJobReply {
    job_id: String,
    state: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct JobSummary {
    job_id: String,
    state: String,
    created_at: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct JobDetail {
    job_id: String,
    state: String,
    created_at: String,
    updated_at: String,
    progress_percent: u32,
    stages: Vec<StageStatus>,
    last_error: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct StageStatus {
    stage_id: String,
    state: String,
    message: String,
    progress_percent: u32,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ValidationReply {
    valid: bool,
    errors: Vec<String>,
}

async fn health() -> Json<HealthReply> {
    Json(HealthReply {
        status: "ok".to_string(),
        version: "0.2.0".to_string(),
    })
}

async fn get_hardware(State(state): State<AppState>) -> Json<HardwareSnapshot> {
    let hw = &state.hw_probe;
    let encoders = hw.probe_ffmpeg_encoders();
    let hwaccels = hw.probe_ffmpeg_hwaccels();
    Json(HardwareSnapshot {
        cpu_threads: hw.cpu_threads(),
        gpus: vec![],
        ffmpeg: FfmpegCapability {
            encoders: if encoders.is_empty() {
                vec!["libx264".to_string()]
            } else {
                encoders
            },
            hwaccels: if hwaccels.is_empty() {
                vec!["none".to_string()]
            } else {
                hwaccels
            },
        },
    })
}

async fn create_job(
    State(state): State<AppState>,
    Json(req): Json<CreateJobRequest>,
) -> (StatusCode, Json<CreateJobReply>) {
    let job_id = Uuid::new_v4().to_string();
    let stages = pipeline_node_ids(&req.pipeline);
    {
        let mut jobs = state.jobs.write().await;
        let now = Utc::now();
        let job = Job {
            id: job_id.clone(),
            state: JobState::Queued,
            created_at: now,
            updated_at: now,
            priority: req.priority.unwrap_or_else(|| "batch".to_string()),
            pipeline: req.pipeline,
            progress: 0,
            stages,
            last_error: None,
        };
        jobs.insert(job_id.clone(), job);
    }
    let _ = persist_jobs(&state).await;
    
    (
        StatusCode::ACCEPTED,
        Json(CreateJobReply {
            job_id,
            state: "queued".to_string(),
        }),
    )
}

async fn list_jobs(State(state): State<AppState>) -> Json<Vec<JobSummary>> {
    let jobs = state.jobs.read().await;
    let summaries = jobs
        .values()
        .map(|j| JobSummary {
            job_id: j.id.clone(),
            state: j.state.as_str().to_string(),
            created_at: j.created_at.to_rfc3339(),
        })
        .collect();
    Json(summaries)
}

async fn get_job(
    State(state): State<AppState>,
    Path(job_id): Path<String>,
) -> Result<Json<JobDetail>, StatusCode> {
    let jobs = state.jobs.read().await;
    jobs.get(&job_id)
        .map(|j| JobDetail {
            job_id: j.id.clone(),
            state: j.state.as_str().to_string(),
            created_at: j.created_at.to_rfc3339(),
            updated_at: j.updated_at.to_rfc3339(),
            progress_percent: j.progress,
            stages: j
                .stages
                .iter()
                .map(|s| StageStatus {
                    stage_id: s.clone(),
                    state: j.state.as_str().to_string(),
                    message: j.last_error.clone().unwrap_or_default(),
                    progress_percent: j.progress,
                })
                .collect(),
            last_error: j.last_error.clone(),
        })
        .map(Json)
        .ok_or(StatusCode::NOT_FOUND)
}

async fn cancel_job(
    State(state): State<AppState>,
    Path(job_id): Path<String>,
) -> StatusCode {
    {
        let mut jobs = state.jobs.write().await;
        if let Some(job) = jobs.get_mut(&job_id) {
            job.state = JobState::Cancelled;
            job.updated_at = Utc::now();
            job.last_error = Some("cancel requested".to_string());
        } else {
            return StatusCode::NOT_FOUND;
        }
    }

    let running_pid = {
        let pids = state.running_pids.read().await;
        pids.get(&job_id).copied()
    };
    if let Some(pid) = running_pid {
        let _ = terminate_pid_tree(pid).await;
    }
    let _ = persist_jobs(&state).await;
    StatusCode::ACCEPTED
}

async fn validate_pipeline(
    Json(pipeline): Json<serde_json::Value>,
) -> Json<ValidationReply> {
    let mut errors = Vec::new();
    if pipeline.get("nodes").and_then(|x| x.as_array()).is_none() {
        errors.push("pipeline.nodes must be an array".to_string());
    }
    if pipeline.get("edges").and_then(|x| x.as_array()).is_none() {
        errors.push("pipeline.edges must be an array".to_string());
    }
    Json(ValidationReply {
        valid: errors.is_empty(),
        errors,
    })
}

async fn persist_jobs(state: &AppState) -> Result<(), String> {
    let snapshot: Vec<Job> = {
        let jobs = state.jobs.read().await;
        jobs.values().cloned().collect()
    };
    let payload = serde_json::to_vec_pretty(&snapshot).map_err(|e| e.to_string())?;
    tokio::fs::write(state.journal_path.as_ref(), payload)
        .await
        .map_err(|e| e.to_string())
}

fn load_jobs_from_journal(path: &PathBuf) -> HashMap<String, Job> {
    let Ok(content) = std::fs::read_to_string(path) else {
        return HashMap::new();
    };
    let Ok(list) = serde_json::from_str::<Vec<Job>>(&content) else {
        return HashMap::new();
    };
    let mut out = HashMap::new();
    for job in list {
        out.insert(job.id.clone(), job);
    }
    out
}

fn pipeline_node_ids(pipeline: &serde_json::Value) -> Vec<String> {
    let mut out = Vec::new();
    let Some(nodes) = pipeline.get("nodes").and_then(|x| x.as_array()) else {
        return out;
    };
    for node in nodes {
        if let Some(id) = node.get("id").and_then(|x| x.as_str()) {
            out.push(id.to_string());
        }
    }
    out
}

async fn register_running_pid(state: &AppState, job_id: &str, pid: u32) {
    let mut pids = state.running_pids.write().await;
    pids.insert(job_id.to_string(), pid);
}

async fn clear_running_pid(state: &AppState, job_id: &str) {
    let mut pids = state.running_pids.write().await;
    pids.remove(job_id);
}

async fn terminate_pid_tree(pid: u32) -> Result<(), String> {
    #[cfg(windows)]
    {
        let status = Command::new("taskkill")
            .arg("/PID")
            .arg(pid.to_string())
            .arg("/T")
            .arg("/F")
            .status()
            .await
            .map_err(|e| format!("taskkill spawn failed: {e}"))?;
        if status.success() {
            return Ok(());
        }
        return Err(format!("taskkill failed with status {status}"));
    }

    #[cfg(unix)]
    {
        use nix::sys::signal::{killpg, Signal};
        use nix::unistd::Pid;

        let pg = Pid::from_raw(pid as i32);
        killpg(pg, Signal::SIGTERM).map_err(|e| format!("killpg failed: {e}"))?;
        return Ok(());
    }

    #[allow(unreachable_code)]
    Err("terminate pid tree unsupported on this platform".to_string())
}

async fn update_job_progress(state: &AppState, job_id: &str, progress: u32) {
    let mut jobs = state.jobs.write().await;
    if let Some(job) = jobs.get_mut(job_id) {
        job.progress = progress.min(100);
        job.updated_at = Utc::now();
    }
}

fn build_ffmpeg_args(config: &serde_json::Value) -> Result<Vec<String>, String> {
    let input = config
        .get("input")
        .and_then(|x| x.as_str())
        .ok_or_else(|| "ffmpeg config.input is required".to_string())?;
    let output = config
        .get("output")
        .and_then(|x| x.as_str())
        .ok_or_else(|| "ffmpeg config.output is required".to_string())?;

    let mut args = vec![
        "-y".to_string(),
        "-hide_banner".to_string(),
        "-loglevel".to_string(),
        "error".to_string(),
        "-i".to_string(),
        input.to_string(),
    ];

    if let Some(codec) = config.get("codec").and_then(|x| x.as_str()) {
        args.push("-c:v".to_string());
        args.push(codec.to_string());
    }
    if let Some(crf) = config.get("crf") {
        args.push("-crf".to_string());
        args.push(crf.to_string());
    }
    if let Some(preset) = config.get("preset").and_then(|x| x.as_str()) {
        args.push("-preset".to_string());
        args.push(preset.to_string());
    }
    if let Some(extra_args) = config.get("extra_args").and_then(|x| x.as_array()) {
        for token in extra_args {
            if let Some(s) = token.as_str() {
                args.push(s.to_string());
            }
        }
    }
    args.push(output.to_string());
    Ok(args)
}

async fn run_ffmpeg_node(state: &AppState, job_id: &str, config: &serde_json::Value) -> Result<(), String> {
    let args = build_ffmpeg_args(config)?;

    let mut cmd = Command::new("ffmpeg");
    cmd.args(args);
    #[cfg(windows)]
    {
        cmd.creation_flags(CREATE_NEW_PROCESS_GROUP);
    }

    let child = cmd.spawn().map_err(|e| format!("spawn ffmpeg failed: {e}"))?;
    let pid = child.id().ok_or_else(|| "ffmpeg child has no pid".to_string())?;
    register_running_pid(state, job_id, pid).await;
    let output = child
        .wait_with_output()
        .await
        .map_err(|e| format!("wait ffmpeg failed: {e}"))?;
    clear_running_pid(state, job_id).await;

    if output.status.success() {
        return Ok(());
    }

    let stderr = String::from_utf8_lossy(&output.stderr);
    let tail: String = stderr.lines().rev().take(6).collect::<Vec<_>>().into_iter().rev().collect::<Vec<_>>().join("\n");
    Err(format!("ffmpeg failed: {}", tail))
}

async fn run_ai_worker_node(state: &AppState, job_id: &str, config: &serde_json::Value) -> Result<(), String> {
    let task_type = config
        .get("task_type")
        .and_then(|x| x.as_str())
        .unwrap_or("llm_prompt");
    let python_exec = std::env::var("MEDIAFORGE_PYTHON").unwrap_or_else(|_| "python".to_string());

    let request = serde_json::json!({
        "action": "execute",
        "run_id": Uuid::new_v4().to_string(),
        "task_type": task_type,
        "params": config,
    });

    let mut cmd = Command::new(python_exec);
    cmd.arg("-m").arg("media_engine.worker_node");
    cmd.stdin(std::process::Stdio::piped());
    cmd.stdout(std::process::Stdio::piped());
    cmd.stderr(std::process::Stdio::null());
    #[cfg(windows)]
    {
        cmd.creation_flags(CREATE_NEW_PROCESS_GROUP);
    }

    let mut child = cmd
        .spawn()
        .map_err(|e| format!("spawn worker node failed: {e}"))?;
    let pid = child.id().ok_or_else(|| "worker child has no pid".to_string())?;
    register_running_pid(state, job_id, pid).await;

    {
        let stdin = child
            .stdin
            .as_mut()
            .ok_or_else(|| "worker stdin unavailable".to_string())?;
        let line = serde_json::to_string(&request).map_err(|e| e.to_string())? + "\n";
        stdin
            .write_all(line.as_bytes())
            .await
            .map_err(|e| format!("write worker request failed: {e}"))?;
    }

    let stdout = child
        .stdout
        .take()
        .ok_or_else(|| "worker stdout unavailable".to_string())?;
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    reader
        .read_line(&mut line)
        .await
        .map_err(|e| format!("read worker response failed: {e}"))?;
    let _ = child.kill().await;
    clear_running_pid(state, job_id).await;

    let reply: serde_json::Value = serde_json::from_str(line.trim())
        .map_err(|e| format!("invalid worker response: {e}"))?;
    if reply.get("ok").and_then(|x| x.as_bool()) == Some(true) {
        Ok(())
    } else {
        Err(format!(
            "worker failed: {}",
            reply
                .get("error")
                .and_then(|x| x.as_str())
                .unwrap_or("unknown")
        ))
    }
}

async fn execute_pipeline(state: &AppState, job_id: &str, pipeline: &serde_json::Value) -> Result<(), String> {
    let nodes = pipeline
        .get("nodes")
        .and_then(|x| x.as_array())
        .ok_or_else(|| "pipeline.nodes missing".to_string())?;

    let node_count = nodes.len().max(1);

    for (idx, node) in nodes.iter().enumerate() {
        let start_pct = ((idx * 100) / node_count) as u32;
        update_job_progress(state, job_id, start_pct).await;
        let _ = persist_jobs(state).await;

        let kind = node.get("kind").and_then(|x| x.as_str()).unwrap_or("");
        let cfg = node.get("config").unwrap_or(&serde_json::Value::Null);
        match kind {
            "ffmpeg" => run_ffmpeg_node(state, job_id, cfg).await?,
            "ai_worker" => run_ai_worker_node(state, job_id, cfg).await?,
            _ => return Err(format!("unsupported node kind: {kind}")),
        }

        let done_pct = (((idx + 1) * 100) / node_count) as u32;
        update_job_progress(state, job_id, done_pct).await;
        let _ = persist_jobs(state).await;
    }
    Ok(())
}

async fn scheduler_loop(state: AppState) {
    loop {
        sleep(Duration::from_millis(350)).await;

        let maybe_job = {
            let jobs = state.jobs.read().await;
            jobs.values()
                .find(|j| matches!(j.state, JobState::Queued))
                .map(|j| (j.id.clone(), j.pipeline.clone()))
        };

        let Some((job_id, pipeline)) = maybe_job else {
            continue;
        };

        {
            let mut jobs = state.jobs.write().await;
            if let Some(job) = jobs.get_mut(&job_id) {
                if !matches!(job.state, JobState::Queued) {
                    continue;
                }
                job.state = JobState::Running;
                job.progress = 0;
                job.updated_at = Utc::now();
                job.last_error = None;
            }
        }
        let _ = persist_jobs(&state).await;

        let run_result = execute_pipeline(&state, &job_id, &pipeline).await;

        {
            let mut jobs = state.jobs.write().await;
            if let Some(job) = jobs.get_mut(&job_id) {
                if matches!(job.state, JobState::Cancelled) {
                    job.updated_at = Utc::now();
                } else {
                    match run_result {
                        Ok(_) => {
                            job.state = JobState::Done;
                            job.progress = 100;
                            job.updated_at = Utc::now();
                            job.last_error = None;
                        }
                        Err(err) => {
                            job.state = JobState::Failed;
                            job.progress = job.progress.max(1);
                            job.updated_at = Utc::now();
                            job.last_error = Some(err);
                        }
                    }
                }
            }
        }
        clear_running_pid(&state, &job_id).await;
        let _ = persist_jobs(&state).await;
    }
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt::init();

    let hw_probe = Arc::new(HardwareProbe::new());
    let journal_path = Arc::new(
        std::env::current_dir()
            .unwrap_or_else(|_| PathBuf::from("."))
            .join(JOURNAL_FILE),
    );
    let restored_jobs = load_jobs_from_journal(journal_path.as_ref());
    let state = AppState {
        jobs: Arc::new(RwLock::new(restored_jobs)),
        hw_probe,
        journal_path,
        running_pids: Arc::new(RwLock::new(HashMap::new())),
    };

    tokio::spawn(scheduler_loop(state.clone()));

    let app = Router::new()
        .route("/v1/health", get(health))
        .route("/v1/hardware", get(get_hardware))
        .route("/v1/jobs", post(create_job))
        .route("/v1/jobs", get(list_jobs))
        .route("/v1/jobs/:job_id", get(get_job))
        .route("/v1/jobs/:job_id/cancel", post(cancel_job))
        .route("/v1/pipelines/validate", post(validate_pipeline))
        .with_state(state);

    let listener = tokio::net::TcpListener::bind("127.0.0.1:17890")
        .await
        .expect("Failed to bind");

    tracing::info!("MediaForge Core listening on 127.0.0.1:17890");

    axum::serve(listener, app)
        .await
        .expect("Server error");
}
