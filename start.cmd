@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
if exist "runtime\python.exe" (
    "runtime\python.exe" -B -X utf8 -m backend.main --open %*
) else if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -B -X utf8 -m backend.main --open %*
) else (
    python -B -X utf8 -m backend.main --open %*
)
if errorlevel 1 (
    echo 启动未完成，请检查说明文件或使用完整的 Windows 便携包。
    pause
)
popd
endlocal
