@echo off
setlocal
set "PY=%~dp0..\auto\.venv\Scripts\python.exe"
"%PY%" "%~dp0workflow.py" %*
