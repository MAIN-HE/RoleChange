@echo off
setlocal
set "ELECTRON_RUN_AS_NODE="
if exist "%~dp0build\RoleChange\RoleChange.exe" (
    start "" "%~dp0build\RoleChange\RoleChange.exe" --rolechange-stop
) else if exist "%~dp0desktop\node_modules\electron\dist\electron.exe" (
    start "" "%~dp0desktop\node_modules\electron\dist\electron.exe" "%~dp0desktop" --rolechange-stop
)
