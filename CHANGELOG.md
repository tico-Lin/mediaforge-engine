# Changelog

本專案遵循 Keep a Changelog 格式，並以語意化版本（SemVer）管理。

## [Unreleased]

### Added
- 新增 smoke_regression_suite.py 回歸煙霧測試
- 新增 smoke_engine_e2e.py 端到端測試
- 新增 Rust Core Main Cell 專案 `mediaforge-core/`（Axum + Tokio）
- 新增 Core API 合約 `contracts/core_api_openapi.yaml`
- 新增 Worker IPC 合約 `contracts/worker_ipc.proto`
- 新增 Python Core 整合層：`media_engine/core_adapter.py`、`media_engine/ui_bridge.py`
- 新增 Core 執行引擎：`media_engine/core_engine.py`
- 新增 AI worker 節點：`media_engine/worker_node.py`
- 新增控制層模組：`media_engine/controller.py`
- 新增 Core 驗證腳本：`test_core_integration.py`、`smoke_core_ffmpeg_execution.py`、`smoke_core_cancel_running.py`
- 新增 Phase 2 文檔與整合範例：`docs/phase2/*`、`examples_core_integration.py`

### Changed
- 強化外部 AI 階段取消與進度回報
- 改善輸出命名防覆寫與保留路徑釋放
- 硬體失敗回退改為非遞迴重試
- Rust Core 支援 job journal、排程迴圈與 heterogeneous pipeline（ffmpeg + ai_worker）
- Rust Core 取消流程改為可中止實際子程序樹（Windows `taskkill /T /F`）
- Rust Core 進度更新改為節點級（node start/done）
- UI 新增 feature flag 灰度切換 Core 路徑（`MEDIAFORGE_USE_CORE`）
- UI 新增 Core 狀態徽章與目前 job_id 顯示

### Fixed
- build_onefile.bat 改為專案相對路徑，避免硬編碼失效
- 修正 release build 時可執行檔被占用導致重建失敗的操作流程（先終止舊 core 進程）
