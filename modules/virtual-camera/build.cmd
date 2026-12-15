@echo off
setlocal
pushd "%~dp0"
if not exist .build mkdir .build
set "TMP=%CD%\.build"
set "TEMP=%TMP%"
set "VSCMD_SKIP_SENDTELEMETRY=1"
set "TARGET=x64"
if /i "%~1"=="test32" set "TARGET=x86"
for /f "tokens=*" %%i in ('"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath') do set "VSROOT=%%i"
if not defined VSROOT exit /b 1
call "%VSROOT%\Common7\Tools\VsDevCmd.bat" -host_arch=x64 -arch=%TARGET% -no_logo || exit /b 1
set "CXX=/nologo /O2 /W4 /std:c++17 /EHsc /MT /utf-8 /DUNICODE /D_UNICODE"
set "LIBS=ole32.lib oleaut32.lib strmiids.lib"
if /i "%~1"=="test" goto probe
if /i "%~1"=="test32" goto probe
cl %CXX% WinDevices.cpp /Fo.build\WinDevices.obj /FeWinDevices.exe %LIBS% || exit /b 1
popd
exit /b 0
:probe
cl %CXX% TestFilter.cpp /Fo.build\TestFilter-%TARGET%.obj /Fe.build\TestFilter-%TARGET%.exe %LIBS% advapi32.lib || exit /b 1
popd
exit /b 0
