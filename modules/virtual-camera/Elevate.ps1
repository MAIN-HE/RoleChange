$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'Manage-Camera.ps1'
$exe = Join-Path $PSHOME 'powershell.exe'
$arguments = '-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "' + $script + '" -Action Install'
$process = Start-Process -FilePath $exe -WindowStyle Hidden -Verb RunAs -ArgumentList $arguments -Wait -PassThru
exit $process.ExitCode
