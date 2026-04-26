# Contributing Guide

感謝你願意貢獻這個專案。

## 開發前準備

1. Fork 專案並建立分支
2. 建立虛擬環境並啟用
3. 確認本機可執行 ffmpeg / ffprobe

## 分支命名建議

- feat/<short-description>
- fix/<short-description>
- docs/<short-description>
- chore/<short-description>

## 提交規範（建議）

- feat: 新功能
- fix: 修正問題
- refactor: 重構（無行為改變）
- test: 測試相關
- docs: 文件更新
- chore: 維護性調整

範例：

- feat: add ai stage progress indicator
- fix: prevent output overwrite collision

## Pull Request 要求

1. 說明變更目的與影響範圍
2. 附上測試結果（至少 smoke 測試）
3. 不要混入無關格式化
4. 若有 UI 改動，附上截圖或錄影

## 本機測試清單

```powershell
python -m compileall .
python smoke_output_naming.py
python smoke_regression_suite.py
python smoke_engine_e2e.py
```

## Code Style

- 優先小而清晰的函式
- 變更以最小必要範圍為原則
- 保持現有命名與風格一致
- 註解僅在必要時補充「為什麼」，而非「做了什麼」
