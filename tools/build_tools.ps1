param([switch]$Clean, [switch]$Workflow)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'guard.ps1')
$root = Split-Path $PSScriptRoot -Parent
$source = 'C:\Tools\lithtech\jupiter-src\repo'
$relativeBuild = if ($Workflow) { 'build/workflow-tools' } else { 'build/tools' }
$build = Join-Path $root $relativeBuild
$cmake = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe'
$d3dx = 'C:\Tools\lithtech\deps\d3dx\pkg\build\native'
Assert-LitheditPath $build
if ((Resolve-LitheditPath $build) -ine (Join-Path (Resolve-LitheditPath $root) $relativeBuild)) {
    throw "Unexpected tools build directory: $build"
}

if ($Workflow) {
    $stamp = Join-Path $build 'jupiter-head.txt'
    Assert-LitheditPath $stamp
    if ((Resolve-LitheditPath $stamp) -ine (Join-Path (Resolve-LitheditPath $build) 'jupiter-head.txt')) {
        throw "Unexpected build stamp path: $stamp"
    }
    $head = & git -C $source rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not determine the Jupiter revision.' }
    $dirtyAtStart = & git -C $source status --porcelain --untracked-files=no
    if ($LASTEXITCODE -ne 0) { throw 'Could not check Jupiter source status.' }
    Set-Content -LiteralPath $stamp -Value 'unrecorded' -Encoding ASCII
}

$config = @('-S', $source, '-B', $build, '-G', 'Visual Studio 17 2022', '-A', 'Win32',
    '-DBUILD_NOLF2=OFF', '-DBUILD_ENGINE=OFF', '-DBUILD_LITHEDIT=ON', '-DBUILD_TOOLS=ON', "-DLITHEDIT_D3DX_ROOT=$d3dx")
& $cmake @config
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$arguments = '--build', $build, '--config', 'RelWithDebInfo', '--parallel', '8', '--target', 'DEdit'
if ($Clean) { $arguments += '--clean-first' }
& $cmake @arguments
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

foreach ($name in 'DEdit.exe', 'winpacker.exe', 'packers/PreProcessor.dll') {
    $artifact = Join-Path $build "RelWithDebInfo/$name"
    if (!(Test-Path -LiteralPath $artifact -PathType Leaf)) { throw "Missing build artifact: $artifact" }
    Write-Output $artifact
}

if ($Workflow) {
    $finishedHead = & git -C $source rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $finishedHead -ne $head) { throw 'Jupiter HEAD changed during the build. Run setup again.' }
    $dirtyAtEnd = & git -C $source status --porcelain --untracked-files=no
    if ($LASTEXITCODE -ne 0) { throw 'Could not check Jupiter source status.' }
    if ($dirtyAtStart -or $dirtyAtEnd) { Write-Warning 'Workflow tools built with local Jupiter changes. The build revision is unrecorded.' }
    else { Set-Content -LiteralPath $stamp -Value $head -Encoding ASCII }
}
