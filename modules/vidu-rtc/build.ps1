# Build the local Windows x64 ARTC bridge from the official pinned SDK.
param([string]$BuildDirectory, [switch]$InstallSDKOnly)

$ErrorActionPreference = 'Stop'
# Resolve built-ins in the current host even when started from a different PowerShell version.
$env:PSModulePath = Join-Path $PSHOME 'Modules'
if (!$BuildDirectory) {
    $BuildDirectory = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'build\cache\rtc\vidu'
}
$sdkVersion = '7.6.0'
$sdkHash = '5B2D2F5CA7055DE5DAB1486B6C635ABAAD02E7AB0137C68B95183523D3585266'
$sdkDirectory = "AliVCSDK_ARTC-$sdkVersion"
$zipUrl = "https://alivc-demo-cms.alicdn.com/versionProduct/sdk/rtc/windows/$sdkDirectory.zip"
New-Item -Path $BuildDirectory -ItemType Directory -Force | Out-Null
$build = (Resolve-Path -LiteralPath $BuildDirectory).Path
$archive = Join-Path $build "aliyun-artc-$sdkVersion.zip"
if (!(Test-Path -LiteralPath $archive -PathType Leaf)) {
    $download = "${archive}.part"
    Invoke-WebRequest -UseBasicParsing -Uri $zipUrl -OutFile $download
    if ((Get-FileHash -LiteralPath $download).Hash -ne $sdkHash) { throw 'ARTC SDK checksum mismatch.' }
    Move-Item -LiteralPath $download -Destination $archive -Force
}
if ((Get-FileHash -LiteralPath $archive).Hash -ne $sdkHash) { throw 'ARTC SDK checksum mismatch.' }
$sdk = Join-Path $build $sdkDirectory
& tar.exe -xf $archive -C $build "$sdkDirectory/include" "$sdkDirectory/x64/Release"
if ($LASTEXITCODE) { throw 'Could not unpack the pinned Windows ARTC SDK.' }

$runtime = Join-Path $PSScriptRoot 'runtime'
$bridge = Join-Path $build 'rolechange_vidu_artc.dll'
if ($InstallSDKOnly -and !(Test-Path -LiteralPath (Join-Path $runtime (Split-Path -Leaf $bridge)) -PathType Leaf)) {
    throw 'InstallSDKOnly requires the precompiled RoleChange bridge.'
}
$sdkLib = Join-Path $sdk 'x64\Release'
if (!$InstallSDKOnly) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $toolchain = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (!$toolchain) { throw 'Install Visual Studio Build Tools with the MSVC Windows x64 toolchain.' }
    $devcmd = Join-Path $toolchain 'Common7\Tools\VsDevCmd.bat'
    $source = Join-Path $PSScriptRoot 'bridge.cpp'
    $buildCmd = Join-Path $build 'compile-artc.cmd'
    $env:RC_DEV = $devcmd
    $env:RC_SRC = $source
    $env:RC_BUILD = $build
    $env:RC_SDK = $sdk
    $env:RC_BRIDGE = $bridge
    $env:TEMP = $build
    $env:TMP = $build
    $command = @"
@echo off
call "%RC_DEV%" -arch=x64 -host_arch=x64 >nul
if errorlevel 1 exit /b 1
cl.exe /nologo /utf-8 /std:c++17 /EHsc /W3 /O2 /MT /LD "%RC_SRC%" /I"%RC_SDK%\include" /Fo"%RC_BUILD%\bridge.obj" /Fe"%RC_BRIDGE%" /link "%RC_SDK%\x64\Release\AliRTCSdk.lib" ole32.lib uuid.lib
exit /b %errorlevel%
"@
    Set-Content -LiteralPath $buildCmd -Value $command -Encoding ascii
    Push-Location -LiteralPath $build
    try {
        & cmd.exe /d /c (Split-Path -Leaf $buildCmd)
        if ($LASTEXITCODE) { throw 'Failed to build the Vidu ARTC bridge.' }
    } finally {
        Pop-Location
    }
}

New-Item -Path $runtime -ItemType Directory -Force | Out-Null
foreach ($name in @('AliRTCSdk.dll', 'alivcffmpeg.dll', 'alivcx265.dll', 'PluginAAC.dll', 'x264.dll')) {
    Copy-Item -LiteralPath (Join-Path $sdkLib $name) -Destination $runtime -Force
}
if (!$InstallSDKOnly) { Copy-Item -LiteralPath $bridge -Destination $runtime -Force }
Write-Output "Vidu ARTC $sdkVersion runtime ready in $runtime"
