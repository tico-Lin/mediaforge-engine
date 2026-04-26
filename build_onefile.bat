@echo off
setlocal

set "ROOT=%~dp0"
set "PY_EXE=%ROOT%.venv\Scripts\python.exe"

if not exist "%PY_EXE%" (
    echo Python executable not found: %PY_EXE%
    exit /b 1
)

"%PY_EXE%" -m pip install --disable-pip-version-check --quiet pyinstaller
"%PY_EXE%" -m PyInstaller --noconfirm --clean --onefile --windowed --name MediaEnginePro "%ROOT%converter.py"

echo Build done. Output: dist\MediaEnginePro.exe
endlocal
