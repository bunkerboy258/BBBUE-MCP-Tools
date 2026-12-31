[CmdletBinding()]
param(
    [string]$ProjectPath = '',
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [string]$PythonPath = '',
    [switch]$InstallAtLogon
)

$ErrorActionPreference = 'Stop'
if (-not $PythonPath)
{
    $PythonPath = (Get-Command python -ErrorAction Stop).Source
}
foreach ($target in 'BBBMcpSupervisor','BBBMcpService')
{
    $binary = Join-Path $PSScriptRoot "../../Binaries/$target.exe"
    if (-not (Test-Path -LiteralPath $binary -PathType Leaf))
    {
        & (Join-Path $PSScriptRoot 'Build-BBBMcpNative.ps1') -Target $target | Out-Host
    }
}
$serviceScript = Join-Path $PSScriptRoot 'mcp_service.py'
$serviceArguments = @('-B', $serviceScript, '--ensure', '--port', "$Port")
if ($ProjectPath)
{
    $serviceArguments += @('--project-file', [IO.Path]::GetFullPath($ProjectPath))
}
$serviceResult = & $PythonPath @serviceArguments
if ($LASTEXITCODE -ne 0)
{
    throw '常驻服务启动失败 具体原因见当前用户 LOCALAPPDATA\BBBMcp\supervisor-native.log'
}
$identity = $serviceResult | ConvertFrom-Json
if ($InstallAtLogon)
{
    $userIdentity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $supervisor = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../Binaries/BBBMcpSupervisor.exe'))
    $directory = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'BBBMcp'
    $actionArguments = '--manifest "' + (Join-Path $directory 'native.json') + '" --port ' + $Port
    $action = New-ScheduledTaskAction -Execute $supervisor -Argument $actionArguments
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $userIdentity
    $settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    $principal = New-ScheduledTaskPrincipal -UserId $userIdentity -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName ('BBBMcpService-' + $Port) -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Start-ScheduledTask -TaskName ('BBBMcpService-' + $Port)
}
[PSCustomObject]@{ Endpoint = "http://127.0.0.1:$Port/mcp"; ProcessId = $identity.process_id; Service = 'ready' }
