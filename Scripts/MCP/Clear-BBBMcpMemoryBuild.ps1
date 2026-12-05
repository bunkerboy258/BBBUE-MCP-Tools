[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'Low')]
param()

$ErrorActionPreference = 'Stop'
$temporaryRoot = 'E:\BBB_Evac\Saved\temp'
$directory = 'E:\BBB_Evac\Saved\temp\McpNativeCandidate-20261205'
$candidate = Join-Path $directory 'BBBMcpSupervisor.exe'
$expectedHash = '431D9429806C7D3DD44974799AEEF7853DA6802EEA15D1035F21FFCC14D6FB69'

if (-not (Test-Path -LiteralPath $directory))
{
    Write-Output '本次候选构建目录已清理'
    return
}

$resolvedDirectory = [IO.Path]::GetFullPath($directory)
if (-not $resolvedDirectory.StartsWith($temporaryRoot + '\', [StringComparison]::OrdinalIgnoreCase))
{
    throw '候选构建目录超出本次清理范围'
}

$ancestor = Get-Item -LiteralPath $directory -Force
while ($null -ne $ancestor)
{
    if (($ancestor.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)
    {
        throw ('路径包含链接或目录联接，停止清理 ' + $ancestor.FullName)
    }
    $ancestor = $ancestor.Parent
}

$entries = @(Get-ChildItem -LiteralPath $directory -Force)
if (@($entries | Where-Object { $_.PSIsContainer -or $_.FullName -ne $candidate }).Count -gt 0)
{
    throw '目录内存在本次清理清单以外的文件，停止清理'
}

if (Test-Path -LiteralPath $candidate -PathType Leaf)
{
    $file = Get-Item -LiteralPath $candidate -Force
    if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)
    {
        throw '候选文件是链接，停止清理'
    }
    if ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash -ne $expectedHash)
    {
        throw '候选文件内容与本次构建不一致，停止清理'
    }
    $running = @(Get-CimInstance Win32_Process -Filter "Name='BBBMcpSupervisor.exe'" |
        Where-Object { $_.ExecutablePath -eq $candidate })
    if ($running.Count -gt 0)
    {
        throw '候选程序正在运行，停止清理'
    }
    if ($PSCmdlet.ShouldProcess($candidate, '删除已核验的本次临时构建文件'))
    {
        Remove-Item -LiteralPath $candidate -Force
    }
}

if (@(Get-ChildItem -LiteralPath $directory -Force).Count -eq 0)
{
    if ($PSCmdlet.ShouldProcess($directory, '删除已清空的本次临时目录'))
    {
        Remove-Item -LiteralPath $directory
    }
}
