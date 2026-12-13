@echo off
setlocal
cd /d "%~dp0"
if exist "dist\PaperWeb\PaperWeb.exe" if exist "dist\PaperWeb\_internal\" (
    start "" "dist\PaperWeb\PaperWeb.exe" %*
    exit /b
)

if exist ".venv\Scripts\python.exe" if exist ".venv\Scripts\pythonw.exe" (
    ".venv\Scripts\python.exe" --version >nul 2>&1
    if not errorlevel 1 (
        start "" ".venv\Scripts\pythonw.exe" "main.py" %*
        exit /b
    )
)

echo PaperWeb could not find its Windows build or a working Python environment.
echo Open the Windows package or follow the source setup in README.md.
pause
exit /b 1
