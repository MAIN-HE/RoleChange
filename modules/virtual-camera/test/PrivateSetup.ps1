# Development-only test. Use the real setup logic with private RegLoadAppKey
# files for both registry views. No device registration and no elevation.
param([Parameter(Mandatory)][string]$Scratch)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$expected = (Resolve-Path -LiteralPath (Join-Path $project '.build')).Path
$fixture = (Resolve-Path -LiteralPath $Scratch).Path
if ((Split-Path -Parent $fixture) -ne $expected -or (Get-ChildItem -Force -LiteralPath $fixture)) {
    throw 'Expected a fresh fixture under the camera build folder.'
}
$env:TEMP = $fixture
$env:TMP = $fixture
$manager = Join-Path $project 'Manage-Camera.ps1'
# Fail closed on future changes to the registry access layer.
$source = Get-Content -Raw -LiteralPath $manager
if ([regex]::Matches($source, '::OpenBaseKey').Count -ne 1 -or
    [regex]::Matches($source, '\$base = Open-CameraRegistry').Count -ne 3) {
    throw 'Review the camera registry test harness before running it.'
}
. $manager -Action Check
$root = $fixture
$directory = Join-Path $fixture $name
foreach ($entry in $entries) {
    if ($entry.Key.EndsWith('\InprocServer32')) {
        $entry.Data[''] = Join-Path $directory ([IO.Path]::GetFileName($entry.Data['']))
    }
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
public static class TestHive {
    [DllImport("advapi32.dll", CharSet=CharSet.Unicode)]
    private static extern int RegLoadAppKeyW(string file, out SafeRegistryHandle result,
                                             uint access, uint options, uint reserved);
    public static RegistryKey Open(string path) {
        SafeRegistryHandle hive;
        int status = RegLoadAppKeyW(path, out hive, 0xf003f, 1, 0);
        if (status != 0) throw new InvalidOperationException("RegLoadAppKey: " + status);
        return RegistryKey.FromHandle(hive);
    }
}
'@

$views = @{}
foreach ($bitness in @('Registry64', 'Registry32')) {
    $views[$bitness] = [TestHive]::Open((Join-Path $fixture ($bitness + '.hiv')))
    $views[$bitness].CreateSubKey('Machine\SOFTWARE\Classes').Dispose()
}
function Open-CameraRegistry([string]$Hive, [string]$View) {
    if ($Hive -eq 'LocalMachine') { return $views[$View].OpenSubKey('Machine', $true) }
    if ($Hive -eq 'ClassesRoot') { return $views[$View].OpenSubKey('Machine\SOFTWARE\Classes', $true) }
    throw 'No other registry views are accessible.'
}
if ((Get-Command Open-CameraRegistry).Definition -match 'OpenBaseKey') { throw 'Real registry must be closed.' }
if ((Split-Path -Parent $directory) -ne $fixture) { throw 'Expected a private installation directory.' }
try {
    if ((Get-CameraState) -ne 'Free') { throw 'Private slots unexpectedly occupied.' }
    Install-Camera
    if ((Get-CameraState) -ne 'Owned') { throw 'Private setup failed.' }
    Uninstall-Camera
    if ((Get-CameraState) -ne 'Free') { throw 'Private uninstallation failed.' }
    $conflict = $views['Registry64'].CreateSubKey(('Machine\SOFTWARE\Classes\CLSID\' + $slots[0].Id))
    $conflict.SetValue('', 'unrelated')
    $blocked = $false
    try { Get-CameraState } catch { $blocked = $_.Exception.Message.StartsWith('UnityCapture slot 8') }
    if (-not $blocked -or $conflict.GetValue('') -ne 'unrelated') { throw 'Foreign registration not protected.' }
    $conflict.Dispose()
    Write-Output 'Private setup, uninstall, and conflict detection passed'
} finally {
    foreach ($view in $views.Values) { $view.Dispose() }
}
