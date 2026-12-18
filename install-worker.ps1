$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Install the virtual environment first.' }
$action = New-ScheduledTaskAction -Execute $python -Argument '-X utf8 windows_server.py --worker' -WorkingDirectory $PSScriptRoot
$principal = New-ScheduledTaskPrincipal -UserId (whoami) -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'MJ-Serva-Desktop' -Action $action -Principal $principal -Settings $settings -Force
