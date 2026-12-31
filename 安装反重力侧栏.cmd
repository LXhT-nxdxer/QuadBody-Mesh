@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1

set "PLUGIN_DIR=%~dp0studio\plugin"
if not exist "%PLUGIN_DIR%\plugin.json" (
    echo [错误] 未找到插件目录：%PLUGIN_DIR%
    pause
    exit /b 1
)

set "AGY="
for %%P in (
    "%LOCALAPPDATA%\agy\bin\agy.exe"
    "%LOCALAPPDATA%\Programs\Antigravity\bin\agy.exe"
    "%LOCALAPPDATA%\Antigravity\bin\agy.exe"
    "%ProgramFiles%\Antigravity\bin\agy.exe"
) do (
    if not defined AGY if exist %%~P set "AGY=%%~P"
)
if not defined AGY set "AGY=agy"

echo === 1. 校验 QuadBody Studio 插件清单 ===
"%AGY%" plugin validate --strict "%PLUGIN_DIR%"
if errorlevel 1 (
    echo.
    echo [失败] 插件校验未通过，或未找到 agy 命令。请确认已安装 Antigravity。
    pause
    exit /b 1
)

echo.
echo === 2. 安装 QuadBody Studio 侧栏插件 ===
"%AGY%" plugin install "%PLUGIN_DIR%"
if errorlevel 1 (
    echo.
    echo [失败] 安装未完成，请查看上方报错信息。
    pause
    exit /b 1
)

echo.
echo [完成] QuadBody Studio 侧栏插件已安装。
echo 使用步骤：
echo   1. 在 Antigravity 插件管理中确认「QuadBody Studio」已启用（如刚安装可重启或刷新一次）。
echo   2. 先双击「打开操控台.cmd」启动本机控制台。
echo   3. 在 Antigravity 侧栏「+」菜单选择 QuadBody Studio，或在对话中说「打开操控台侧栏」。
pause
exit /b 0
