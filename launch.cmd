@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "main.py" %*
    exit /b
)
echo Create the PaperWeb environment and install its dependencies using README.md.
exit /b 1
