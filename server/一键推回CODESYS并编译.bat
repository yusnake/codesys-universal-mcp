@echo off
chcp 65001 >nul
echo ===================================================================
echo   将本地修改的 src_mirror\*.st 增量推回 CODESYS 工程并自动编译
echo ===================================================================
python "%~dp0codesys_sync.py" push --build --save
pause
