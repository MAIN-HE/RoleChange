@echo off
setlocal
pushd "%~dp0"
echo This downloads the official RTC SDKs and pyvirtualcam for this Windows x64 app.
echo Close RoleChange and review docs\dependencies.md before continuing.
choice /C YN /M "Install the video components"
if errorlevel 2 exit /b 1
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy RemoteSigned -File "resources\core\components.ps1"
if errorlevel 1 (echo Installation failed. Check the network and disk permissions.) else (echo Components verified. You can start RoleChange.)
popd
pause
