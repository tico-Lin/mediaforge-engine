# Changelog

本專案遵循 Keep a Changelog 格式，並以語意化版本（SemVer）管理。

## [Unreleased]

### Added
- 新增 smoke_regression_suite.py 回歸煙霧測試
- 新增 smoke_engine_e2e.py 端到端測試

### Changed
- 強化外部 AI 階段取消與進度回報
- 改善輸出命名防覆寫與保留路徑釋放
- 硬體失敗回退改為非遞迴重試

### Fixed
- build_onefile.bat 改為專案相對路徑，避免硬編碼失效
