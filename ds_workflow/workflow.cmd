@echo off
setlocal
set "PYTHONUTF8=1"
set "PY=%~dp0..\auto\.venv\Scripts\python.exe"
"%PY%" "%~dp0workflow.py" %*
