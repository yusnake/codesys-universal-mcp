@echo off
chcp 65001 >nul
echo ===================================================================
echo   从当前 CODESYS 工程拉取最新代码到 src_mirror 并展示改动 Diff
echo ===================================================================
python "%~dp0codesys_sync.py" diff --pull-first
echo.
echo 提示：也可在 Antigravity / VS Code 左侧【源代码管理】查看逐行红绿 Diff。
pause
