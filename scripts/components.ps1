# Optional manual/offline repair. The GUI uses the same checksum-verified installer.
[CmdletBinding()]
param([string]$Cache = (Join-Path $env:LOCALAPPDATA 'RoleChange\components'))
$ErrorActionPreference = 'Stop'
$env:ROLECHANGE_DATA_DIR = Join-Path $env:LOCALAPPDATA 'RoleChange'
New-Item -ItemType Directory -Force -Path $Cache | Out-Null
$env:TMP = $env:TEMP = $Cache
$python = Join-Path $PSScriptRoot 'runtime\python.exe'
& $python -B -X utf8 -u -m server.components --cache $Cache | ForEach-Object {
    $status = $_ | ConvertFrom-Json
    if ($status.ready -or $status.error) { Write-Output $status.message }
}
if ($LASTEXITCODE) { throw 'Video components could not be prepared. Check docs/dependencies.md.' }
