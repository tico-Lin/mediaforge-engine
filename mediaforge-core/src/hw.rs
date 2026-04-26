use std::process::Command;

pub struct HardwareProbe {
    cpu_threads: usize,
}

impl HardwareProbe {
    pub fn new() -> Self {
        let cpu_threads = num_cpus::get();
        HardwareProbe { cpu_threads }
    }

    pub fn cpu_threads(&self) -> usize {
        self.cpu_threads
    }

    pub fn probe_ffmpeg_encoders(&self) -> Vec<String> {
        Self::run_ffmpeg_command(&["-hide_banner", "-encoders"])
            .lines()
            .filter_map(|line| {
                if line.contains("libx264") || line.contains("hevc_nvenc") || line.contains("h264_nvenc") || line.contains("hevc_qsv") {
                    let token = line.split_whitespace().nth(1).unwrap_or("").trim();
                    if token.is_empty() {
                        None
                    } else {
                        Some(token.to_string())
                    }
                } else {
                    None
                }
            })
            .collect()
    }

    pub fn probe_ffmpeg_hwaccels(&self) -> Vec<String> {
        let mut out = Vec::new();
        for line in Self::run_ffmpeg_command(&["-hide_banner", "-hwaccels"]).lines() {
            let t = line.trim();
            if t.is_empty() || t.starts_with("Hardware") {
                continue;
            }
            out.push(t.to_string());
        }
        out
    }

    fn run_ffmpeg_command(args: &[&str]) -> String {
        match Command::new("ffmpeg")
            .args(args)
            .output()
        {
            Ok(output) => String::from_utf8_lossy(&output.stderr).to_string(),
            Err(_) => String::new(),
        }
    }
}
