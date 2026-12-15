@echo off
setlocal
pushd "%~dp0"
set "ELECTRON_RUN_AS_NODE="
set "TEMP=%CD%\build\cache\tmp"
set "TMP=%TEMP%"
set "npm_config_cache=%CD%\build\cache\npm"
if not exist "%TEMP%" mkdir "%TEMP%"
if not exist "runtime\python.exe" goto setup
if not exist "desktop\node_modules\electron\dist\electron.exe" goto setup
if not exist "frontend\node_modules\.bin\vite.cmd" goto setup
goto launch
:setup
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File "scripts\setup.ps1"
if errorlevel 1 goto failed
:launch
call npm.cmd --prefix frontend run build
if errorlevel 1 goto failed
start "" "%CD%\desktop\node_modules\electron\dist\electron.exe" "%CD%\desktop"
popd
exit /b 0
:failed
echo Cannot start RoleChange. See docs\installation.md.
popd
pause
exit /b 1
