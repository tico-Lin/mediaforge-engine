# Phase 2.1 - Rust Main Cell Blueprint

## Design Goal
Build a Rust orchestrator as the only control plane for hardware probing, job scheduling, filesystem IO, and FFmpeg subprocess lifecycle.

## Why Rust Cell First
- Deterministic ownership model reduces scheduler race conditions.
- Better long-running process supervision than Python thread-heavy control loops.
- Natural fit for high-concurrency IO and bounded worker queues.

## Core Responsibilities
1. Hardware probing
- Probe NVML for GPU model, VRAM, encoder capability.
- Probe CPU core/thread topology.
- Probe FFmpeg runtime capability (-encoders, -hwaccels).

2. Scheduler and state machine
- One global queue with priority classes: interactive > batch > daemon.
- Per-resource semaphores:
  - GPU slots (video AI + hardware encode)
  - CPU slots (software encode + audio DSP)
  - disk IO budget (read/write MBps guard)
- Explicit job states:
  - queued
  - preparing
  - running
  - draining
  - done
  - failed
  - cancelled

3. Subprocess lifecycle
- Spawn FFmpeg in isolated process groups.
- Attach child process handles to supervisor table.
- On cancellation:
  - send graceful stop
  - timeout
  - force kill process tree
- Emit structured termination reason codes.

4. Filesystem and daemon ingestion
- Watch folders using notify crate.
- Stable-file heuristic before enqueue.
- Apply dedupe key: (inode/file-id + size + mtime_ns).

5. API surface for frontends
- Expose command/query API over HTTP+WebSocket or IPC socket.
- Push state updates as event stream, never polling-only.

## Concurrency Model
Recommended runtime: tokio.

- Scheduler actor: single owner of job graph and state transitions.
- Worker actors:
  - ffmpeg_executor
  - ai_worker_client
  - file_probe
- Message channel:
  - tokio::mpsc for command path
  - tokio::broadcast for telemetry/events

## Failure Boundaries
- FFmpeg failure does not crash scheduler actor.
- AI worker timeout marks stage failed and supports fail-soft policy.
- Orchestrator restart can reconstruct in-flight jobs from journal.

## Persistence
- Persist minimal event journal (append-only):
  - job_created
  - stage_started
  - stage_progress
  - stage_finished
  - job_finished
- Use sqlite or log-structured JSONL; replay on startup.

## Suggested Rust Module Layout
- src/main.rs
- src/app/mod.rs
- src/scheduler/mod.rs
- src/executor/ffmpeg.rs
- src/executor/worker_client.rs
- src/hw/probe.rs
- src/io/watcher.rs
- src/api/http.rs
- src/api/ws.rs
- src/state/store.rs

## Engineering Tradeoff
- tokio adds async complexity, but provides controlled scalability for mixed IO + process supervision.
- Strict actor ownership sacrifices some convenience to remove hidden shared-state bugs.
