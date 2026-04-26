# Phase 2 Migration Path (Rust + Python Multi-Cell)

## Scope
This document maps implementation order for:
- 2.1 Rust Main Cell orchestrator
- 2.2 Python AI Worker node
- 2.3 Frontend decoupling contracts

## Target Architecture
- Main Cell: Rust orchestrator (control plane)
- Worker Node: Python process (AI compute plane)
- Frontend: any client speaking Core API

## 2.1 Main Cell Rollout
Step A
- Build Rust service with health, hardware, and queue lifecycle endpoints.
- Keep current Tkinter app as a legacy client via adapter.

Step B
- Move FFmpeg launch ownership from Python UI layer to Rust.
- Keep Python for AI-only tasks.

Step C
- Introduce persistent journal and restart recovery.

Tradeoff
- Short term: dual-runtime complexity.
- Long term: strict scheduling and better fault containment.

## 2.2 Worker Node Rollout
Step A
- Use stdio JSON IPC in [media_engine/worker_node.py](media_engine/worker_node.py) for low-friction integration.

Step B
- Add gRPC transport compatible with [contracts/worker_ipc.proto](contracts/worker_ipc.proto).

Step C
- Add model warmup and model-cache lifecycle hooks.

Tradeoff
- IPC is easiest to bootstrap but weaker for distributed scale.
- gRPC is heavier but gives streaming semantics and typed contracts.

## 2.3 Frontend Decoupling
Contract source
- [contracts/core_api_openapi.yaml](contracts/core_api_openapi.yaml)

Frontend options
- Tauri + React/Vue: fast cross-platform UI evolution.
- Rust egui: native single-stack deployment.

Core requirements
- Frontend must be stateless regarding pipeline execution.
- UI only submits jobs and subscribes to events.
- No direct FFmpeg/AI process ownership in UI.

Tradeoff
- Event-driven UI requires stronger state reconciliation logic.
- In exchange, backend reliability no longer depends on frontend lifecycle.

## Exit Criteria for Phase 2
1. Core API can create/cancel/query jobs.
2. Rust main cell owns all FFmpeg lifecycle operations.
3. Python worker only runs AI tasks via IPC/gRPC.
4. Existing UI can operate through API compatibility bridge.
