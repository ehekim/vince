@echo off
chcp 65001 >nul
echo.
set "PY_EXE=%~dp0..\..\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"
"%PY_EXE%" "%~dp0vince_ota.py" --target robot %*
echo.
pause
