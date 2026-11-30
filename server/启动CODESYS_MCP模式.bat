@echo off
chcp 65001 >nul
if "%~1"=="" (
    python "%~dp0launcher.py"
) else (
    python "%~dp0launcher.py" "%~1"
)
