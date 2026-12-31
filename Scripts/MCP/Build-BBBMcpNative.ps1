[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '../../Binaries'),
    [ValidateSet('BBBMcpSupervisor','BBBMcpSupervisorFixture','BBBMcpService','BBBMcpServiceFixture')]
    [string]$Target = 'BBBMcpSupervisor',
    [string]$TemporaryDirectory = 'E:\BBB_Evac\Saved\temp'
)

$ErrorActionPreference = 'Stop'
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
$installation = & $vswhere -latest -products '*' -version '[15.0,)' -property installationPath
if (-not $installation)
{
    throw '未找到 Visual Studio C++ 构建工具'
}
$toolchain = Get-ChildItem -LiteralPath (Join-Path $installation 'VC/Tools/MSVC') -Directory |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'bin/Hostx64/x64/cl.exe') } |
    Sort-Object Name -Descending | Select-Object -First 1
$sdkRoot = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots').KitsRoot10
$sdk = Get-ChildItem -LiteralPath (Join-Path $sdkRoot 'Include') -Directory |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'um/Windows.h') } |
    Sort-Object Name -Descending | Select-Object -First 1
if (-not $toolchain -or -not $sdk)
{
    throw '未找到 x64 C++ 编译器或 Windows SDK'
}
$outputPath = [IO.Path]::GetFullPath($OutputDirectory)
$temporaryPath = [IO.Path]::GetFullPath((Join-Path $TemporaryDirectory ('McpNativeBuild-' + [Guid]::NewGuid().ToString('N'))))
$temporaryRoot = [IO.Path]::GetFullPath('E:\BBB_Evac\Saved\temp')
if (-not $temporaryPath.StartsWith($temporaryRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase))
{
    throw '原生构建临时目录必须位于项目 Saved/temp 内'
}
New-Item -ItemType Directory -Path $outputPath -Force | Out-Null
New-Item -ItemType Directory -Path $temporaryPath -Force | Out-Null
$nativeRoot = Join-Path $PSScriptRoot 'Native'
$compiler = Join-Path $toolchain.FullName 'bin/Hostx64/x64/cl.exe'
$common = @('/nologo', '/O2', '/MT', '/W4', '/WX', '/utf-8',
    ('/I' + (Join-Path $toolchain.FullName 'include')),
    ('/I' + (Join-Path $sdk.FullName 'ucrt')),
    ('/I' + (Join-Path $sdk.FullName 'shared')),
    ('/I' + (Join-Path $sdk.FullName 'um'))
)
try
{
    $link = @('/link', '/SUBSYSTEM:WINDOWS',
        ('/LIBPATH:' + (Join-Path $toolchain.FullName 'lib/x64')),
        ('/LIBPATH:' + (Join-Path $sdkRoot ('Lib/' + $sdk.Name + '/ucrt/x64'))),
        ('/LIBPATH:' + (Join-Path $sdkRoot ('Lib/' + $sdk.Name + '/um/x64'))))
    $source = Join-Path $nativeRoot (($Target -replace 'Fixture$','') + '.cpp')
    $objects = @()
    if ($Target.EndsWith('Fixture'))
    {
        $common += '/DBBB_MCP_FIXTURE'
    }
    if ($Target.StartsWith('BBBMcpService'))
    {
        $objects += Join-Path $temporaryPath 'yyjson.obj'
        & $compiler @common /c (Join-Path $nativeRoot 'ThirdParty/yyjson/yyjson.c') ('/Fo' + $objects[0])
        if ($LASTEXITCODE -ne 0)
        {
            throw 'MCP JSON 库构建失败'
        }
        $link += 'ws2_32.lib'
        $link += 'winsqlite3.lib'
        $link += 'bcrypt.lib'
    }
    & $compiler @common /EHsc /std:c++17 $source `
        @objects ('/Fo' + (Join-Path $temporaryPath ($Target + '.obj'))) `
        ('/Fe:' + (Join-Path $outputPath ($Target + '.exe'))) @link
    if ($LASTEXITCODE -ne 0)
    {
        throw 'MCP 原生构建失败'
    }
}
finally
{
    Remove-Item -LiteralPath $temporaryPath -Recurse -Force
}
Join-Path $outputPath ($Target + '.exe')
