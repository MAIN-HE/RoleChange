@echo off
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0Manage-Camera.ps1" -Action Uninstall
set "result=%errorlevel%"
pause
exit /b %result%
