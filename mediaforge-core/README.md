# MediaForge Core - Rust Orchestrator

High-performance orchestration layer for multimedia processing, handling FFmpeg lifecycle, job scheduling, and hardware probing.

## Architecture

- **HTTP API** (Axum): RESTful interface on `http://127.0.0.1:17890`
- **Hardware Probe**: CPU thread detection + FFmpeg capability scanning
- **Job Scheduler**: Priority-based queue with UUID tracking
- **Lifecycle Management**: Cross-platform process groups (Windows: CREATE_NEW_PROCESS_GROUP, POSIX: start_new_session)

## Build & Run

### Prerequisites

- Rust 1.70+ (install from https://rustup.rs/)
- Cargo (bundled with Rust)
- FFmpeg in PATH (for capability detection)

### Build

```bash
cd mediaforge-core
cargo build --release
```

### Run

```bash
cargo run --release
```

The server will listen on `http://127.0.0.1:17890`.

## API Endpoints

### Health Check
```
GET /v1/health
```

Response:
```json
{
  "status": "ok",
  "version": "0.1.0"
}
```

### Hardware Information
```
GET /v1/hardware
```

Response:
```json
{
  "cpu_threads": 16,
  "gpus": [],
  "ffmpeg": {
    "encoders": ["libx264", "hevc_nvenc"],
    "hwaccels": ["cuda"]
  }
}
```

### Create Job
```
POST /v1/jobs
Content-Type: application/json

{
  "priority": "batch",
  "pipeline": { ... }
}
```

Response:
```json
{
  "job_id": "550e8400-e29b-41d4-a716-446655440000",
  "state": "queued"
}
```

### List Jobs
```
GET /v1/jobs
```

### Get Job Details
```
GET /v1/jobs/{job_id}
```

### Cancel Job
```
POST /v1/jobs/{job_id}/cancel
```

### Validate Pipeline
```
POST /v1/pipelines/validate
Content-Type: application/json

{
  "nodes": [...],
  "edges": [...]
}
```

## Python Integration

See `media_engine/core_adapter.py` for Python client library.

```python
from media_engine.core_adapter import init_adapter, get_adapter

# Initialize adapter (probe or start Core)
if init_adapter("/path/to/mediaforge-core/target/release/mediaforge-core"):
    adapter = get_adapter()
    job_id = adapter.create_job({"stages": [...]})
else:
    print("Core not available, falling back to legacy engine")
```

## Phase 2.1 Roadmap

- [x] Health/hardware endpoints
- [ ] FFmpeg launch ownership (move from Python to Rust)
- [ ] Persistent journal + restart recovery
- [ ] Worker lifecycle management
