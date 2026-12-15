[CmdletBinding()]
param([switch]$Reinstall, [switch]$Native, [switch]$Tests)
$ErrorActionPreference = 'Stop'
# Resolve built-ins in the current host even when started from a different PowerShell version.
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
if (![Environment]::Is64BitProcess) { throw 'Use a 64-bit PowerShell session.' }
$cache = Join-Path $root 'build\cache'
$env:TEMP = Join-Path $cache 'tmp'
$env:TMP = $env:TEMP
$env:npm_config_cache = Join-Path $cache 'npm'
$env:electron_config_cache = Join-Path $cache 'electron'
if (!$env:ELECTRON_MIRROR) {
    # The Electron installer verifies the hash from the npm-locked checksums.json.
    $env:ELECTRON_MIRROR = 'https://npmmirror.com/mirrors/electron/'
}
$env:UV_CACHE_DIR = Join-Path $cache 'uv'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:ELECTRON_RUN_AS_NODE = $null
$env:ROLECHANGE_DATA_DIR = Join-Path $root 'build\tests'
New-Item -ItemType Directory -Force -Path $env:TEMP,$env:ROLECHANGE_DATA_DIR | Out-Null
function Invoke-Required([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE) { throw "Failed: $Program (exit $LASTEXITCODE)" }
}
$runtime = Join-Path $root 'runtime'
$python = Join-Path $runtime 'python.exe'
if ($Reinstall -or !(Test-Path $python)) {
    $zip = Join-Path $cache 'python312.zip'
    if (!(Test-Path $zip)) {
        Invoke-Required 'curl.exe' @('-fsSL','https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip','-o',$zip)
    }
    if ((Get-FileHash -LiteralPath $zip).Hash -ne '4ACBED6DD1C744B0376E3B1CF57CE906F9DC9E95E68824584C8099A63025A3C3') {
        throw 'Unexpected Python archive checksum.'
    }
    Expand-Archive -LiteralPath $zip -DestinationPath $runtime -Force
    @('python312.zip','.','Lib\site-packages','..') | Set-Content -Encoding ascii (Join-Path $runtime 'python312._pth')
}
$packages = Join-Path $runtime 'Lib\site-packages'
$reqHash = (Get-FileHash requirements.txt).Hash
if ($Reinstall -or !(Test-Path "$packages\fastapi") -or !(Test-Path "$cache\requirements.id") -or
    (Get-Content "$cache\requirements.id") -ne $reqHash) {
    Invoke-Required 'uv.exe' @('pip','install','--only-binary',':all:','--python',$python,'--target',$packages,
       '--link-mode','copy','-r','requirements.txt','--index-url','https://pypi.org/simple','--native-tls')
    Set-Content "$cache\requirements.id" $reqHash -Encoding ascii
}
if ($Tests -and ($Reinstall -or !(Test-Path 'build\tools\psutil') -or !(Test-Path 'build\tools\httpx'))) {
    Invoke-Required 'uv.exe' @('pip','install','--python',$python,'--target','build\tools','--link-mode','copy',
        '--index-url','https://pypi.org/simple','--native-tls','httpx==0.28.1','psutil==7.2.2')
}
$crt = Get-ChildItem 'C:\Program Files*\Microsoft Visual Studio\*\*\VC\Redist\MSVC\*\x64\Microsoft.VC*.CRT' -ErrorAction SilentlyContinue |
    Sort-Object FullName -Descending | Select-Object -First 1
if ($crt) {
    foreach ($file in Get-ChildItem -LiteralPath $crt.FullName -Filter 'msvcp140*.dll') {
        if (!(Test-Path (Join-Path $runtime $file.Name)) -and (Get-AuthenticodeSignature $file.FullName).Status -eq 'Valid') {
            Copy-Item -LiteralPath $file.FullName -Destination $runtime
        }
    }
}
foreach ($name in 'frontend','desktop') {
    $lock = (Get-FileHash "$name\package-lock.json").Hash
    if ($Reinstall -or !(Test-Path "$name\node_modules") -or !(Test-Path "$cache\$name.id") -or
        (Get-Content "$cache\$name.id") -ne $lock) {
        Invoke-Required 'npm.cmd' @('--prefix',$name,'ci','--no-audit','--no-fund','--prefer-offline')
        Set-Content "$cache\$name.id" $lock -Encoding ascii
    }
}
Invoke-Required '.\desktop\node_modules\.bin\install-electron.cmd' @()
foreach ($id in 'vidu','xmax') {
    $module = Join-Path $root "modules\$id-rtc"
    if ($Native -or !(Test-Path "$module\runtime\rolechange_*.dll")) {
        Invoke-Required 'powershell.exe' @('-NoProfile','-ExecutionPolicy','RemoteSigned','-File',"$module\build.ps1")
    } elseif (!(Test-Path "$module\runtime\AliRTCSdk.dll") -and !(Test-Path "$module\runtime\XmaxSDK.dll")) {
        Invoke-Required 'powershell.exe' @('-NoProfile','-ExecutionPolicy','RemoteSigned','-File',"$module\build.ps1",'-InstallSDKOnly')
    }
}
# Use the same version, download limits and SHA-256 checks as the portable installer.
Invoke-Required $python @('-B','-X','utf8','-m','server.components','--vidu-web-only','--cache',$cache)
if ($Native -or !(Test-Path 'modules\virtual-camera\WinDevices.exe')) {
    Invoke-Required '.\modules\virtual-camera\build.cmd' @()
}
if ($Tests -and $Native) {
    Invoke-Required '.\modules\virtual-camera\build.cmd' @('test')
    Invoke-Required '.\modules\virtual-camera\build.cmd' @('test32')
}
Invoke-Required 'node.exe' @('desktop/icon.mjs')
