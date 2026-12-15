# Run from 64-bit Windows PowerShell. "Check" never modifies the system.
[CmdletBinding()]
param([ValidateSet('Install', 'Uninstall', 'Check')][string]$Action = 'Check')

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitProcess) { throw 'Use 64-bit Windows PowerShell.' }
$name = 'RoleChange Camera'
$root = [Environment]::GetFolderPath('ProgramFiles')
$directory = Join-Path $root $name
$owner = 'RoleChange.Camera.8.v1'
$category = 'CLSID\{860BB310-5D01-11D0-BD3B-00A0C911CE86}\Instance'
# Registry-format DirectShow REGFILTER2: MERIT_DO_NOT_USE, one output pin,
# MEDIATYPE_Video / MEDIASUBTYPE_NULL. No machine-specific data.
$descriptor = 'AgAAAAAAIAABAAAAAAAAADBwaTMIAAAAAAAAAAEAAAAAAAAAAAAAADB0eTMAAAAAOAAAAEgAAAB2aWRzAAAQAIAAAKoAOJtxAAAAAAAAAAAAAAAAAAAAAA=='
$assets = @{
    'UnityCaptureFilter64.dll' = 'B24F98F84D2D3FDEF9E93FB3F6BFE9856AE548C8582860D8F0819622C87CBD2D'
    'UnityCaptureFilter32.dll' = '1F0378B482EAABD1648A738AB5398E205FC91DEDEA10DBC5DCAD7CDD29813F9F'
    'THIRD_PARTY_NOTICES.txt' = '018B445D19CDE00B61456B0253820094302011E5046BBB60AC8AF9E3C8BF479B'
}
# Slot 8 (the ninth stream) has its own shared memory. Slot 0 and the
# shared property-page classes are deliberately left untouched.
$slots = @(
    @{ View = 'Registry64'; Id = '{5C2CD55C-92AD-4999-8666-912BD3E70019}'; File = 'UnityCaptureFilter64.dll' },
    @{ View = 'Registry32'; Id = '{5C2CD55C-92AD-4999-8666-912BD3E70029}'; File = 'UnityCaptureFilter32.dll' }
)
$entries = foreach ($slot in $slots) {
    $cls = 'CLSID\' + $slot.Id
    $path = Join-Path $directory $slot.File
    @{ View = $slot.View; Key = $cls; Data = @{ '' = $name } }
    @{ View = $slot.View; Key = ($cls + '\InprocServer32'); Data = @{ '' = $path; ThreadingModel = 'Both' } }
    @{ View = $slot.View; Key = ($category + '\' + $slot.Id); Data = @{
        CLSID = $slot.Id; FriendlyName = $name; DevicePath = 'rolechange:camera'
        FilterData = [Convert]::FromBase64String($descriptor)
    } }
}

function Assert-NotLink([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing link at $Path" }
}

function Assert-Asset([string]$Folder, [string]$File) {
    $path = Join-Path $Folder $File
    Assert-NotLink $path
    $sha256 = [Security.Cryptography.SHA256]::Create()
    try {
        $hash = [BitConverter]::ToString($sha256.ComputeHash([IO.File]::ReadAllBytes($path))).Replace('-', '')
    } finally { $sha256.Dispose() }
    if ($hash -ne $assets[$File]) {
        throw "Unexpected file content at $path"
    }
}

function Open-CameraRegistry([string]$Hive, [string]$View) {
    return [Microsoft.Win32.RegistryKey]::OpenBaseKey($Hive, $View)
}

function Get-EntryState($Entry, [string]$Hive) {
    $base = Open-CameraRegistry $Hive $Entry.View
    try {
        $path = $Entry.Key
        if ($Hive -eq 'LocalMachine') { $path = 'SOFTWARE\Classes\' + $path }
        $key = $base.OpenSubKey($path)
        if ($null -eq $key) { return 'Free' }
        try {
            if ($key.GetValue('RoleChangeOwner') -cne $owner) { return 'Occupied' }
            foreach ($field in $Entry.Data.Keys) {
                $actual = $key.GetValue($field)
                $expected = $Entry.Data[$field]
                if ($field -eq 'FilterData') {
                    if ($actual -isnot [byte[]] -or [Convert]::ToBase64String($actual) -cne $descriptor) {
                        return 'Occupied'
                    }
                } elseif ($actual -cne $expected) { return 'Occupied' }
            }
            return 'Owned'
        } finally { $key.Dispose() }
    } finally { $base.Dispose() }
}

function Add-Entry($Entry) {
    if ((Get-EntryState $Entry 'ClassesRoot') -ne 'Free') { throw 'Device slot changed during setup.' }
    $base = Open-CameraRegistry 'LocalMachine' $Entry.View
    try {
        $path = 'SOFTWARE\Classes\' + $Entry.Key
        $key = $base.CreateSubKey($path)
        try {
            if ($key.ValueCount -or $key.SubKeyCount) { throw 'A different device occupies the slot.' }
            $key.SetValue('RoleChangeOwner', $owner)
            $created.Add($Entry)
            foreach ($field in $Entry.Data.Keys) { $key.SetValue($field, $Entry.Data[$field]) }
        } finally { $key.Dispose() }
    } finally { $base.Dispose() }
}

function Remove-Entry($Entry) {
    $base = Open-CameraRegistry 'LocalMachine' $Entry.View
    try {
        $path = 'SOFTWARE\Classes\' + $Entry.Key
        $key = $base.OpenSubKey($path)
        if ($null -eq $key) { return }
        try {
            if ($key.GetValue('RoleChangeOwner') -cne $owner -or $key.SubKeyCount) {
                throw 'Registration changed; cannot remove this key.'
            }
        } finally { $key.Dispose() }
        # Never recursively unregister all UnityCapture slots.
        $base.DeleteSubKey($path, $false)
    } finally { $base.Dispose() }
}

function Get-CameraState {
    Assert-NotLink $root
    $states = foreach ($entry in $entries) {
        Get-EntryState $entry 'ClassesRoot'
        Get-EntryState $entry 'LocalMachine'
    }
    if ($states -contains 'Occupied') { throw 'UnityCapture slot 8 is in use or changed. No changes made.' }
    if ($states -contains 'Owned') {
        if ($states -contains 'Free') { throw 'Incomplete registration. Check setup manually.' }
        Assert-NotLink $directory
        foreach ($file in $assets.Keys) { Assert-Asset $directory $file }
        return 'Owned'
    }
    if (Test-Path -LiteralPath $directory) { throw 'An unrelated installation directory exists. No changes made.' }
    return 'Free'
}

function Install-Camera {
    $created = New-Object 'System.Collections.Generic.List[object]'
    $files = New-Object 'System.Collections.Generic.List[string]'
    foreach ($file in $assets.Keys) { Assert-Asset $PSScriptRoot $file }
    New-Item -Path $directory -ItemType Directory -ErrorAction Stop | Out-Null
    try {
        Assert-NotLink $directory
        foreach ($file in $assets.Keys) {
            [IO.File]::Copy((Join-Path $PSScriptRoot $file), (Join-Path $directory $file), $false)
            $files.Add($file)
            Assert-Asset $directory $file
        }
        foreach ($entry in $entries) { Add-Entry $entry }
        if ((Get-CameraState) -ne 'Owned') { throw 'Verification failed.' }
    } catch {
        $created.Reverse()
        foreach ($entry in $created) { Remove-Entry $entry }
        foreach ($file in $files) {
            Assert-Asset $directory $file
            Remove-Item -LiteralPath (Join-Path $directory $file)
        }
        [IO.Directory]::Delete($directory, $false)
        throw
    }
}

function Uninstall-Camera {
    # A consumer with an active DLL mapping should close before uninstall.
    foreach ($file in $assets.Keys) {
        $path = Join-Path $directory $file
        $stream = [IO.File]::Open($path, 'Open', 'ReadWrite', 'None')
        $stream.Dispose()
    }
    [Array]::Reverse($entries)
    foreach ($entry in $entries) {
        if ((Get-EntryState $entry 'LocalMachine') -ne 'Owned') { throw 'Registration changed.' }
        Remove-Entry $entry
    }
    foreach ($file in $assets.Keys) {
        Assert-Asset $directory $file
        Remove-Item -LiteralPath (Join-Path $directory $file)
    }
    [IO.Directory]::Delete($directory, $false)
}

Assert-NotLink $PSScriptRoot
foreach ($file in $assets.Keys) { Assert-Asset $PSScriptRoot $file }
$state = Get-CameraState
if ($Action -ne 'Check') {
    $principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Right-click the camera batch file and select Run as administrator.'
    }
    if ($Action -eq 'Install' -and $state -eq 'Free') { Install-Camera }
    if ($Action -eq 'Uninstall' -and $state -eq 'Owned') { Uninstall-Camera }
    $state = Get-CameraState
}
Write-Output "$name - slot 8 (x64 and x86) - $state"
