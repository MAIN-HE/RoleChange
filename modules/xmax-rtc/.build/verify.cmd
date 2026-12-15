@echo off
setlocal
pushd "%~dp0"
for /f "usebackq tokens=*" %%V in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS=%%V"
if not defined VS exit /b 1
set "TMP=%CD%"
set "TEMP=%CD%"
set "ROLECHANGE_DATA_DIR=%~dp0..\..\..\build\tests\xmax-offline"
call "%VS%\Common7\Tools\VsDevCmd.bat" -arch=x64 -host_arch=x64 >nul
if errorlevel 1 exit /b 1
set "SDK=%~dp0..\..\..\build\cache\rtc\xmax\XmaxSDK-2.2.1-windows-x64"
cl.exe /nologo /utf-8 /std:c++17 /EHsc /W4 /O2 /MT verify.cpp /I"%SDK%\include" /Fe:verify.exe /link "%SDK%\lib\XmaxSDK.lib"
if errorlevel 1 exit /b 1
set "PATH=%~dp0..\runtime;%~dp0..\..\..\runtime;%SystemRoot%\System32;%SystemRoot%"
verify.exe
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
