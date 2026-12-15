# Build the Windows x64 bridge using the official pinned Xmax native SDK.
param([string]$BuildDirectory, [switch]$InstallSDKOnly)

$ErrorActionPreference = 'Stop'
# Resolve built-ins in the current host even when started from a different PowerShell version.
$env:PSModulePath = Join-Path $PSHOME 'Modules'
if (!$BuildDirectory) {
    $BuildDirectory = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'build\cache\rtc\xmax'
}
$version = '2.2.1'
$sha256 = '368CA2CD02DC8BAA6EF20438D67EF926C6B952952292029453113B7424CD4F1A'
$package = "XmaxSDK-$version-windows-x64"
New-Item -Path $BuildDirectory -ItemType Directory -Force | Out-Null
$build = (Resolve-Path -LiteralPath $BuildDirectory).Path
$archive = Join-Path $build "xmax-sdk-$version.zip"
if (!(Test-Path -LiteralPath $archive -PathType Leaf)) {
    $download = "$archive.part"
    & curl.exe --fail --location --silent --show-error "https://github.com/Xmax-AI/XmaxSDK-Windows/releases/download/$version/$package.zip" --output $download
    if ($LASTEXITCODE -or (Get-FileHash -LiteralPath $download).Hash -ne $sha256) {
        throw 'Could not download the pinned Xmax SDK.'
    }
    Move-Item -LiteralPath $download -Destination $archive -Force
}
if ((Get-FileHash -LiteralPath $archive).Hash -ne $sha256) { throw 'Xmax SDK checksum mismatch.' }
$sdk = Join-Path $build $package
& tar.exe -xf $archive -C $build "$package/bin" "$package/include" "$package/lib" "$package/LICENSE" "$package/share" "$package/licenses" "$package/THIRD_PARTY.md" "$package/manifest.json"
if ($LASTEXITCODE) { throw 'Could not unpack the pinned Xmax SDK.' }
$manifest = Get-Content -LiteralPath (Join-Path $sdk 'manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($manifest.version -ne $version -or $manifest.platform -ne 'windows-x64' -or
    $manifest.abi.abi_version -ne 2 -or !$manifest.with_agora) { throw 'Incompatible Xmax native SDK.' }

$runtime = Join-Path $PSScriptRoot 'runtime'
$bridge = Join-Path $build 'rolechange_xmax_rtc.dll'
if ($InstallSDKOnly -and !(Test-Path -LiteralPath (Join-Path $runtime (Split-Path -Leaf $bridge)) -PathType Leaf)) {
    throw 'InstallSDKOnly requires the precompiled RoleChange bridge.'
}
if (!$InstallSDKOnly) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    $toolchain = & $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (!$toolchain) { throw 'Install Visual Studio Build Tools with the MSVC Windows x64 toolchain.' }
    $devcmd = Join-Path $toolchain 'Common7\Tools\VsDevCmd.bat'
    $buildCmd = Join-Path $build 'compile-xmax.cmd'
    $source = Join-Path $PSScriptRoot 'bridge.cpp'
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
cl.exe /nologo /utf-8 /std:c++17 /EHsc /W4 /O2 /MT /LD "%RC_SRC%" /I"%RC_SDK%\include" /Fo"%RC_BUILD%\bridge.obj" /Fe"%RC_BRIDGE%" /link "%RC_SDK%\lib\XmaxSDK.lib"
exit /b %errorlevel%
"@
    Set-Content -LiteralPath $buildCmd -Value $command -Encoding ascii
    Push-Location -LiteralPath $build
    try {
        & cmd.exe /d /c (Split-Path -Leaf $buildCmd)
        if ($LASTEXITCODE) { throw 'Failed to build the Xmax RTC bridge.' }
    } finally {
        Pop-Location
    }
}

New-Item -Path $runtime -ItemType Directory -Force | Out-Null
# Keep the native import closure, encoder/decoder pair, video quality and
# processing extensions. SoundTouch and FDK-AAC are direct SDK imports.
$files = @(
    'XmaxSDK.dll', 'agora_rtc_sdk.dll', 'libaosl.dll',
    'libagora-fdkaac.dll', 'libagora-ffmpeg.dll', 'libagora-soundtouch.dll',
    'video_dec.dll', 'video_enc.dll', 'libagora_video_encoder_extension.dll',
    'libagora_video_av1_encoder_extension.dll', 'libagora_video_quality_analyzer_extension.dll',
    'glfw3.dll', 'libagora_clear_vision_extension.dll', 'libagora_content_inspect_extension.dll'
)
foreach ($file in $files) {
    Copy-Item -LiteralPath (Join-Path $sdk "bin\$file") -Destination $runtime -Force
}
if (!$InstallSDKOnly) { Copy-Item -LiteralPath $bridge -Destination $runtime -Force }
Copy-Item -LiteralPath (Join-Path $sdk 'licenses') -Destination $runtime -Recurse -Force
foreach ($name in @('LICENSE', 'THIRD_PARTY.md', 'share\XmaxSDK\THIRD_PARTY_NOTICES.txt')) {
    Copy-Item -LiteralPath (Join-Path $sdk $name) -Destination $runtime -Force
}
Write-Output "Xmax SDK $version runtime ready in $runtime"
