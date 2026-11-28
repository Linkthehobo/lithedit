param(
    [ValidateRange(1, 3600)][int]$TimeoutSeconds,
    [ValidateSet('Terrain', 'Preview', 'Final')][string]$Profile = 'Terrain',
    [ValidateSet('Sdk', 'Fomr')][string]$Source = 'Sdk',
    [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Map
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'guard.ps1')
$root = Split-Path $PSScriptRoot -Parent
$project = Join-Path $root 'dedit_project'
. (Join-Path $PSScriptRoot 'compile_profiles.ps1')
if (!$PSBoundParameters.ContainsKey('TimeoutSeconds')) {
    $TimeoutSeconds = $profileTimeouts[$Profile]
}
$outputRelative = 'build/' + @{ Sdk = 'sdk'; Fomr = 'fomr-converter' }[$Source] + '/' + $Profile.ToLowerInvariant()
$output = Join-Path $root $outputRelative
$bin = Join-Path $root 'build/tools/RelWithDebInfo'
$sourceRelative = 'Worlds/' + $Source.ToLowerInvariant()
$worldSources = Join-Path $project $sourceRelative
$extension = @{ Sdk = '*.ltc'; Fomr = '*.lta' }[$Source]
$prefix = @{ Sdk = 'SDK'; Fomr = 'FOMR' }[$Source]
$exe = Join-Path $bin 'winpacker.exe'
foreach ($path in @($exe, $worldSources, $output)) { Assert-LitheditPath $path }
$resolvedRoot = Resolve-LitheditPath $root
foreach ($relative in @('build/tools/RelWithDebInfo/winpacker.exe', "dedit_project/$sourceRelative", $outputRelative, "$outputRelative/Worlds", "$outputRelative/batch.jsonl")) {
    $path = Join-Path $root $relative
    $expected = Join-Path $resolvedRoot $relative
    if ((Resolve-LitheditPath $path) -ine $expected) { throw "Unexpected local path: $path" }
}
New-Item -ItemType Directory -Force (Join-Path $output 'Worlds') | Out-Null
$worlds = @(Get-ChildItem -LiteralPath $worldSources -File -Filter $extension |
    Where-Object { !$Map -or $_.BaseName -eq $Map })
if (!$worlds) { throw "No selected worlds in $worldSources" }
Add-Type -Path (Join-Path $PSScriptRoot 'HiddenDesktopProcess.cs')
$failed = 0
foreach ($world in $worlds) {
    if ($world.BaseName -notmatch '^[a-zA-Z0-9_-]+$') { throw "Invalid world name: $world" }
    $destination = Join-Path $output "Worlds/${prefix}_$($world.BaseName).dat"
    Assert-LitheditPath $world.FullName
    if ((Resolve-LitheditPath $destination) -ine (Join-Path $resolvedRoot "$outputRelative/Worlds/${prefix}_$($world.BaseName).dat")) {
        throw "Unexpected output path: $destination"
    }
    # Publish only successful, nonempty results. Keep the previous build if this run fails.
    $work = Join-Path $output ([guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    $pending = Join-Path $work (Split-Path $destination -Leaf)
    $pack = '-file "{0}" -ProjectPath "{1}" -OutFile "{2}" -PackerDir "{3}" -SkipPropDlg -NoPauseWhenDone -LogToFile true -ErrorLog true -CenterWorld false -NumThreads 8 {4}' -f $world.FullName,$project,$pending,(Join-Path $bin 'packers'),$profileOptions[$Profile]
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $child = [HiddenDesktopProcess]::Start($exe, $pack, $work,
        (Join-Path $work 'winpacker.stdout.log'), (Join-Path $work 'winpacker.stderr.log'))
    $process = $child.Process
    try {
        $timeout = !$process.WaitForExit($TimeoutSeconds * 1000)
        if ($timeout) { $process.Kill(); $process.WaitForExit() }
        $exitCode = $process.ExitCode
    } finally {
        try {
            if (!$process.HasExited) { $process.Kill(); $process.WaitForExit() }
        } finally { $child.Dispose() }
    }
    $artifact = Get-Item -LiteralPath $pending -ErrorAction SilentlyContinue
    $success = !$timeout -and $exitCode -eq 200 -and $artifact -and $artifact.Length -gt 0
    if ($success) {
        if (Test-Path -LiteralPath $destination) { [IO.File]::Replace($pending, $destination, [NullString]::Value) }
        else { [IO.File]::Move($pending, $destination) }
    } else { $failed++ }
    [pscustomobject]@{
        Map = $world.BaseName
        Profile = $Profile
        Source = $Source
        ExitCode = $exitCode
        Success = $success
        LogDirectory = $work
        TimedOut = $timeout
        Bytes = $artifact.Length
        Seconds = [math]::Round($timer.Elapsed.TotalSeconds, 2)
    } | ConvertTo-Json -Compress | Tee-Object -FilePath (Join-Path $output 'batch.jsonl') -Append
}
if ($failed) { throw "$failed world builds failed. See batch.jsonl for the WinPacker results." }
