@echo off
setlocal
pushd "%~dp0"
call build.bat -PortableOnly %*
if errorlevel 1 (
    popd
    exit /b 1
)
start "" "%SystemRoot%\explorer.exe" /select,"%CD%\build\RoleChange-win-x64.zip"
popd
exit /b 0
