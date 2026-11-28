param([switch]$Clean)

$ErrorActionPreference = 'Stop'
$source = 'C:\Tools\lithtech\jupiter-src\repo'
$pinnedEngine = 'adbbe59'
$engineHead = git -C $source rev-parse --short=7 HEAD
if ($engineHead -ne $pinnedEngine) {
    Write-Warning "Engine HEAD is '$engineHead'; LithEdit pins '$pinnedEngine'."
}
$project = Split-Path $PSScriptRoot -Parent
$buildRoot = Join-Path $project 'build'
$buildDir = Join-Path $buildRoot 'engine'
. (Join-Path $PSScriptRoot 'guard.ps1')
$resolvedProject = Resolve-LitheditPath $project
$expectedBuildDir = Join-Path $resolvedProject 'build/engine'
$output = Join-Path $buildDir 'RelWithDebInfo'
Assert-LitheditPath $output
if ((Resolve-LitheditPath $output) -ine (Join-Path $expectedBuildDir 'RelWithDebInfo')) {
    throw "Unexpected engine output path: $output"
}
$cmake = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe'
$d3dx = 'C:\Tools\lithtech\deps\d3dx\pkg\build\native'

$configArgs = @(
    '-S', $source, '-B', $buildDir, '-G', 'Visual Studio 17 2022', '-A', 'Win32',
    '-DBUILD_NOLF2=OFF', '-DBUILD_LITHEDIT=ON', '-DBUILD_TOOLS=OFF', "-DLITHEDIT_D3DX_ROOT=$d3dx", "-DLITHEDIT_GAME_SOURCE=$project/game"
)
& $cmake @configArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$buildArgs = @('--build', $buildDir, '--config', 'RelWithDebInfo', '--parallel', '8')
if ($Clean) { $buildArgs += '--clean-first' }
& $cmake @buildArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

. (Join-Path $PSScriptRoot 'stage_modules.ps1')
$moduleNames = 'CShell.dll', 'Object.lto', 'CRes.dll', 'SRes.dll'
Stage-LitheditModules $output (Join-Path $buildRoot 'staged_modules.json') $moduleNames
# The NuGet import library expects this legacy runtime beside the executable.
Copy-Item -LiteralPath (Join-Path $d3dx 'release/bin/x86/D3DX9_43.dll') -Destination $output
foreach ($name in @('Lithtech.exe', 'Server.dll', 'game/CShell.dll', 'game/Object.lto', 'game/CRes.dll', 'game/SRes.dll')) {
    $file = Join-Path $output $name
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing build artifact: $file"
    }
    Write-Output $file
}
exit 0
