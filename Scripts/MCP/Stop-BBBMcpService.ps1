[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$serviceScript = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'mcp_service.py')).Path
$scriptPattern = '(?i)(?:^|\s)"?' + [Regex]::Escape($serviceScript) + '"?(?=\s|$)'
$portPattern = '(?:^|\s)--port\s+"?' + $Port + '"?(?=\s|$)'
$supervisorPath = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../Binaries/BBBMcpSupervisor.exe'))
$taskName = 'BBBMcpService-' + $Port
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($null -ne $task)
{
    $ownedActions = @($task.Actions | Where-Object {
        $_.Execute -eq $supervisorPath -and $_.Arguments -match $portPattern -and
        $_.Arguments -match $scriptPattern
    })
    if ($task.Actions.Count -ne 1 -or $ownedActions.Count -ne 1)
    {
        throw '计划任务身份与本仓库原生守护程序不一致'
    }
    if ($PSCmdlet.ShouldProcess($taskName, '停止本次服务守护任务'))
    {
        Stop-ScheduledTask -TaskName $taskName
    }
}
$services = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe' OR Name = 'BBBMcpSupervisor.exe'" |
    Where-Object {
        ($_.CommandLine -match $scriptPattern -or $_.ExecutablePath -eq $supervisorPath) -and
        $_.CommandLine -match $portPattern
    } |
    Sort-Object @{Expression = { $_.Name -eq 'BBBMcpSupervisor.exe' }; Descending = $true}

foreach ($service in $services)
{
    $current = Get-CimInstance Win32_Process -Filter "ProcessId = $($service.ProcessId)"
    if ($null -eq $current -or $current.CreationDate -ne $service.CreationDate -or
        ($current.CommandLine -notmatch $scriptPattern -and $current.ExecutablePath -ne $supervisorPath) -or
        $current.CommandLine -notmatch $portPattern)
    {
        continue
    }

    if ($PSCmdlet.ShouldProcess("BBB MCP $Port PID $($current.ProcessId)", '结束服务进程'))
    {
        Stop-Process -Id $current.ProcessId -Force
    }
}
