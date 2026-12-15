[CmdletBinding()]
param([switch]$Native, [switch]$Verify, [switch]$PortableOnly, [switch]$Staged)
$ErrorActionPreference = 'Stop'
# Resolve built-ins in the current host even when started from a different PowerShell version.
$env:PSModulePath = Join-Path $PSHOME 'Modules'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
& "$PSScriptRoot\setup.ps1" -Native:$Native -Tests:$Verify
function Invoke-BuildStep([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE) { throw "Build failed: $Program (exit $LASTEXITCODE)" }
}
Invoke-BuildStep 'npm.cmd' @('--prefix','frontend','run','typecheck')
Invoke-BuildStep 'npm.cmd' @('--prefix','frontend','run','build')
foreach ($id in @('vidu','xmax')) {
    $probe = & '.\runtime\python.exe' -B -m server.rtc_worker --probe $id
    if ($LASTEXITCODE -or $probe -ne 'ready') { throw "Unable to load $id" }
    Write-Host "$id ready"
}
if ($Verify) {
    Invoke-BuildStep '.\runtime\python.exe' @('-B','-X','utf8','scripts/check.py')
    Invoke-BuildStep 'node.exe' @('tests/vidu-media.cjs')
    Invoke-BuildStep 'node.exe' @('tests/vidu-avatar.cjs')
    Invoke-BuildStep 'npm.cmd' @('--prefix','frontend','run','test:ui')
    Invoke-BuildStep 'node.exe' @('tests/desktop.cjs')
}
if (!$PortableOnly) {
    if ($Staged) { Invoke-BuildStep 'node.exe' @('desktop/pack.mjs','--staged') }
    else { Invoke-BuildStep 'node.exe' @('desktop/pack.mjs') }
}
Invoke-BuildStep 'node.exe' @('desktop/pack.mjs','--external')
$archive = Join-Path $root 'build\RoleChange-win-x64.zip'
# Mark non-ASCII filenames as UTF-8 so the instructions survive other Windows locales.
Invoke-BuildStep 'tar.exe' @('-a','-c','-f',$archive,'--options','zip:hdrcharset=UTF-8','-C','build','RoleChange-Setup')
(Get-FileHash -LiteralPath $archive).Hash | Set-Content -Encoding ascii "$archive.sha256"
if ($Verify) {
    if (!$PortableOnly) {
        if ($Staged) { Invoke-BuildStep 'node.exe' @('tests/desktop.cjs','--staged') }
        else { Invoke-BuildStep 'node.exe' @('tests/desktop.cjs','--packaged') }
    }
    Invoke-BuildStep '.\runtime\python.exe' @('-B','-X','utf8','tests/isolation.py')
    Invoke-BuildStep 'node.exe' @('tests/portable.cjs')
}
if (!$PortableOnly) {
    if ($Staged) { Write-Host 'Staged: build\RoleChange-Staged\RoleChange.exe' }
    else { Write-Host 'Local: build\RoleChange\RoleChange.exe' }
}
Write-Host 'Portable zip (first-run setup included): build\RoleChange-win-x64.zip'
