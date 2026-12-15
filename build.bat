@echo off
setlocal
pushd "%~dp0"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File "scripts\build.ps1" %*
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
