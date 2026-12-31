@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1

set "PY=python"
set "VER="
if exist "%SystemRoot%\py.exe" (
    for %%V in (-3.14 -3.13 -3.12 -3.11 -3.10 -3) do (
        if not defined VER (
            "%SystemRoot%\py.exe" %%V -V >nul 2>&1
            if not errorlevel 1 (
                set "PY=%SystemRoot%\py.exe"
                set "VER=%%V"
            )
        )
    )
)

if /I "%~1"=="--check" goto check
"%PY%" %VER% -X utf8 -B -m studio --open --idle-minutes 30
if not errorlevel 1 exit /b 0
echo.
echo [失败] 无法启动 QuadBody Studio，请确认已安装 Python 3.10 及以上版本，并查看上方提示。
pause
exit /b 1

:check
"%PY%" %VER% -X utf8 -B -m studio --check
exit /b %errorlevel%
