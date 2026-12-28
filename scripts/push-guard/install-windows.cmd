@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
where py >nul 2>nul
if errorlevel 1 (
    python -I -B -X utf8 install.py
) else (
    py -3 -I -B -X utf8 install.py
)
set "result=%errorlevel%"
popd
pause
exit /b %result%
