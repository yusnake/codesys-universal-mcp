@echo off
chcp 65001 >nul
setlocal
set "SRC=%~dp0"
set "DST=%USERPROFILE%\.gemini\config\plugins\codesys"

echo ===================================================================
echo   安装 / 更新 CODESYS Universal Antigravity 插件
echo ===================================================================
echo 源目录：%SRC%
echo 目标目录：%DST%
echo.

if not exist "%DST%" mkdir "%DST%"
for %%F in (plugin.json mcp_config.json README.md LICENSE) do (
    if exist "%SRC%%%F" copy /Y "%SRC%%%F" "%DST%\%%F" >nul
)
for %%D in (assets rules skills server) do (
    if exist "%SRC%%%D" (
        xcopy "%SRC%%%D" "%DST%\%%D\" /E /I /Y /Q >nul
    )
)

echo.
echo [完成] 插件已安装至：%DST%
echo 提示：
echo   1. 在 Antigravity【Customizations（自定义）】页面即可看到 CODESYS Universal 并一键启停。
echo   2. 在已打开的 CODESYS / OEM IDE 中点击【工具 -^> 脚本 -^> 执行脚本】，选中：
echo      %DST%\server\watcher.py
echo      即可无损热挂载并连通 30 个纯离线 MCP 工具。
echo.
pause
