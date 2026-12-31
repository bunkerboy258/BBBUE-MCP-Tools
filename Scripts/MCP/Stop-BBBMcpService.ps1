[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000
)

$ErrorActionPreference = 'Stop'
$binary = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../../Binaries/BBBMcpService.exe'))
$manifest = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'BBBMcp\native.json'
$pattern = '\s--manifest\s+"?' + [Regex]::Escape($manifest) + '"?\s+--port\s+"?' + $Port + '"?$'
$processes = @(Get-CimInstance Win32_Process -Filter "Name='BBBMcpService.exe'" |
    Where-Object { $_.ExecutablePath -eq $binary -and $_.CommandLine -match $pattern })
if (!$processes.Count) { return }
if ($processes.Count -ne 1) { throw '服务身份冲突' }
$service = Get-Process -Id $processes[0].ProcessId
if ($service.Path -ne $binary -or [Math]::Abs(($service.StartTime - $processes[0].CreationDate).TotalMilliseconds) -gt 1)
{
    throw '服务身份已变化'
}
if ($PSCmdlet.ShouldProcess("BBB MCP $Port PID $($service.Id)", '空闲时正常关闭服务及守护'))
{
    $signal = [Threading.EventWaitHandle]::OpenExisting("Local\BBBMcpStop_$($service.Id)")
    try { $signal.Set() | Out-Null } finally { $signal.Dispose() }
    if (-not $service.WaitForExit(2500)) { throw '服务正在处理连接或任务，已保留运行' }
}
