# Media Engine Pro

Media Engine Pro 是一個以 Python + FFmpeg 為核心的桌面轉檔工具（Tkinter UI），支援影音批次轉檔、音訊處理、硬體編碼、監控資料夾自動處理，以及可選的外部 AI 前處理流程。

## 授權

本專案採用 AGPL-3.0-or-later 授權。詳見 [LICENSE](LICENSE)。

## 主要功能

- 影音批次轉檔（MP4 / MKV / WEBM / FLAC / WAV / ALAC / MP3 / AAC / OGG）
- 編碼器選擇（CPU / NVENC / QSV / AMF）
- 音訊處理（響度標準化、2-pass loudnorm、降噪、de-clip、補樣）
- 影像處理（縮放、反交錯、HDR->SDR、補幀、修復）
- 監控資料夾（daemon）自動加入佇列
- 安全模式與全域限制（限制 workers / threads / bitrate / 解析度）
- 指令預覽、預設檔匯入匯出

## 系統需求

- Windows 10/11（目前主要測試平台）
- Python 3.10+
- FFmpeg / ffprobe 需可由 PATH 呼叫

## 快速開始

1. 建立並啟用虛擬環境

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2. 安裝必要套件（目前核心依賴主要為標準庫與本機 FFmpeg）

```powershell
python -m pip install --upgrade pip
```

3. 啟動程式

```powershell
python converter.py
```

## 建置單檔執行檔（Windows）

```powershell
build_onefile.bat
```

輸出預設在 dist/MediaEnginePro.exe。

## 測試

### 基礎語法檢查

```powershell
python -m compileall .
```

### Smoke 測試

```powershell
python smoke_output_naming.py
python smoke_regression_suite.py
python smoke_engine_e2e.py
```

## 專案結構

```text
converter.py
build_onefile.bat
media_engine/
  constants.py
  engine.py
  i18n.py
  process_utils.py
  tooltip.py
  ui.py
smoke_output_naming.py
smoke_regression_suite.py
smoke_engine_e2e.py
```

## 安全與回報

- 安全議題請先閱讀 [SECURITY.md](SECURITY.md)
- Bug/功能需求請使用 GitHub Issues 模板

## 貢獻

歡迎 PR，請先閱讀 [CONTRIBUTING.md](CONTRIBUTING.md)。
