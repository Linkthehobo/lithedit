param(
    [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$World,
    [switch]$QuitAfterLoad,
    [ValidateRange(1, 3600)][int]$TimeoutSeconds = 60,
    [switch]$CheckSockets,
    [string]$CamFile,
    [string]$Shot,
    [string]$WorldRoot,
    [string]$ReloadRoot,
    [string]$EditorInput,
    [string]$StartCam,
    [string]$LogDirectory,
    [switch]$ArgumentsOnly,
    [switch]$EditorPipe
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'guard.ps1')
if ($EditorPipe -and ($ArgumentsOnly -or $EditorInput)) { throw 'Use -EditorPipe by itself for a hidden editor session.' }
if ([bool]$CamFile -ne [bool]$Shot) { throw 'Use -CamFile and -Shot together' }
if ($CamFile) {
    Assert-LitheditPath $CamFile
    Assert-LitheditPath $Shot
    $cameraPath = Get-LitheditLocalPath $CamFile
    $shotPath = Get-LitheditLocalPath $Shot
}
$project = Split-Path $PSScriptRoot -Parent
$run = Join-Path $project 'run'
$assets = & (Join-Path $PSScriptRoot 'make_run_tree.ps1')
$output = Join-Path $project 'build/engine/RelWithDebInfo'
$game = Join-Path $output 'game'
$exe = Join-Path $output 'Lithtech.exe'
foreach ($path in @($output, $game, $exe, (Join-Path $game 'CShell.dll'),
        (Join-Path $game 'Object.lto'), (Join-Path $game 'CRes.dll'), (Join-Path $game 'SRes.dll'))) {
    Assert-LitheditPath $path
    $item = Get-Item -LiteralPath $path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected link: $path" }
}
foreach ($directory in @($run, $output, $game)) {
    if (Test-Path -LiteralPath (Join-Path $directory 'dinput8.dll')) {
        throw "DirectInput must come from Windows. Unexpected dinput8.dll in $directory"
    }
}
if ($WorldRoot) {
    Assert-LitheditPath $WorldRoot
    $WorldRoot = Get-LitheditLocalPath $WorldRoot
}
$worldFile = Join-Path $(if ($WorldRoot) { $WorldRoot } else { $assets }) "Worlds/$World.dat"
Assert-LitheditPath $worldFile
if (!(Test-Path -LiteralPath $worldFile -PathType Leaf)) {
    throw "Unknown top-level world: $World"
}
if (!$LogDirectory) { $LogDirectory = $run }
Assert-LitheditPath $LogDirectory
if ($PSBoundParameters.ContainsKey('LogDirectory')) {
    $resolvedRunLogs = Join-Path (Resolve-LitheditPath $project) 'build/logs'
    $logPath = Get-LitheditLocalPath $LogDirectory
    if (!(Test-LitheditUnderRoot $logPath (Join-Path $project 'build/logs'))) { throw 'Viewer logs must be in the local build/logs folder.' }
    $relativeLog = $logPath.Substring($project.Length).TrimStart('\')
    $resolvedLog = Resolve-LitheditPath $logPath
    if (!(Test-LitheditUnderRoot $resolvedLog $resolvedRunLogs) -or
        $resolvedLog -ine (Join-Path (Resolve-LitheditPath $project) $relativeLog)) {
        throw 'Viewer logs must be in the local build/logs folder.'
    }
    foreach ($suffix in '.log', '.stdout.log') {
        $path = Join-Path $logPath "$World$suffix"
        if ((Resolve-LitheditPath $path) -ine (Join-Path $resolvedLog "$World$suffix")) {
            throw "Unexpected viewer log link: $path"
        }
    }
}
$log = Join-Path $LogDirectory "$World.log"
$stdout = Join-Path $LogDirectory "$World.stdout.log"
Assert-LitheditPath $log
Assert-LitheditPath $stdout
$arguments = @('-rez', ('"{0}"' -f $assets), '-rez', ('"{0}"' -f $game),
    '-config', 'NUL', '-display', 'NUL', '+runworld', "worlds\$World", '+Windowed', '1')
$modelRoot = Join-Path $project 'build/editor-models'
if (Test-Path -LiteralPath $modelRoot -PathType Container) {
    $arguments += '-rez', ('"{0}"' -f (Get-LitheditLocalPath $modelRoot))
}
if ($WorldRoot) { $arguments = @('-rez', ('"{0}"' -f $WorldRoot)) + $arguments }
if ($ReloadRoot) {
    Assert-LitheditPath $ReloadRoot
    $arguments = @('-rez', ('"{0}"' -f (Get-LitheditLocalPath $ReloadRoot))) + $arguments
}
if ($QuitAfterLoad) { $arguments += '+lithedit_quit_after_load', '1' }

if ($CamFile) {
    $arguments += '-camfile', ('"{0}"' -f $cameraPath), '-shot', ('"{0}"' -f $shotPath)
} else {
    # Without a size the engine falls back to 640x480. It only accepts sizes from the display's
    # mode list (PickDefaultMode), so take the largest standard mode that fits with a title bar.
    Add-Type -AssemblyName System.Windows.Forms
    $area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
    $size = @(@(1920, 1080), @(1680, 1050), @(1600, 900), @(1440, 900), @(1366, 768), @(1280, 720), @(1024, 768)) |
        Where-Object { $_[0] -le $area.Width -and $_[1] + 40 -le $area.Height } | Select-Object -First 1
    if ($size) { $arguments += '+ScreenWidth', [string]$size[0], '+ScreenHeight', [string]$size[1] }
}

if ($EditorInput) {
    Assert-LitheditPath $EditorInput
    $EditorInput = Get-LitheditLocalPath $EditorInput
    $arguments += '+lithedit_editor', '1'
}
if ($StartCam) {
    Assert-LitheditPath $StartCam
    $arguments += '-startcam', ('"{0}"' -f (Get-LitheditLocalPath $StartCam))
}

if ($ArgumentsOnly) {
    [ordered]@{
        Exe = $exe
        WorkingDirectory = $run
        Arguments = @($arguments | ForEach-Object { $_.Trim('"') })
    } | ConvertTo-Json -Compress
    return
}

if ($EditorPipe) {
    if (!('HiddenDesktopProcess' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'HiddenDesktopProcess.cs')
    }
    $arguments += '+lithedit_editor', '1', '-noinput', '+CursorCenter', '0', '+NullRender', '1'
    $child = [HiddenDesktopProcess]::Start($exe, ($arguments -join ' '), $run, $stdout, $log, 'NUL', $true)
    try {
        $child.Process.WaitForExit()
        exit $child.Process.ExitCode
    } finally { $child.Dispose() }
}

$automated = $EditorInput -or $QuitAfterLoad -or $CamFile -or $CheckSockets -or
    $PSBoundParameters.ContainsKey('TimeoutSeconds') -or
    (Test-Path Env:LITHEDIT_PROBE_INPUT) -or (Test-Path Env:LITHEDIT_PROBE_OUTPUT)
$timer = [Diagnostics.Stopwatch]::StartNew()
$hidden = $null
if ($automated) {
    $arguments += '-noinput', '+CursorCenter', '0'
    if (!$CamFile) { $arguments += '+NullRender', '1' }
    if (!('HiddenDesktopProcess' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'HiddenDesktopProcess.cs')
    }
    $foregroundBefore = [HiddenDesktopProcess]::GetForegroundWindow()
    $hidden = [HiddenDesktopProcess]::Start($exe, ($arguments -join ' '), $run, $stdout, $log, $(if ($EditorInput) { $EditorInput } else { 'NUL' }))
    $process = $hidden.Process
} else {
    $process = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $run -PassThru `
        -RedirectStandardError $log -RedirectStandardOutput $stdout
    $null = $process.Handle
}
$timedOut = $false
$socketSamples = 0
try {
    if ($CheckSockets) {
        while (!$process.HasExited -and $timer.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
            $udp = @(Get-NetUDPEndpoint -ErrorAction Stop | Where-Object OwningProcess -eq $process.Id)
            $tcp = @(Get-NetTCPConnection -ErrorAction Stop | Where-Object OwningProcess -eq $process.Id)
            $process.Refresh()
            if ($udp.Count -or $tcp.Count) { throw "Unexpected socket owned by PID $($process.Id)" }
            if (!$process.HasExited) { $socketSamples++ }
        }
    }
    $remaining = [Math]::Max(0, $TimeoutSeconds * 1000 - $timer.ElapsedMilliseconds)
    if (!$automated) {
        $process.WaitForExit()
    } else {
        $timedOut = !$process.WaitForExit([int]$remaining)
    }
} finally {
    try {
        if (!$process.HasExited) {
            $process.Kill()
            $process.WaitForExit()
        }
        $processId = $process.Id
        $exitCode = $process.ExitCode
    } finally {
        if ($hidden) {
            $foregroundAfter = [HiddenDesktopProcess]::GetForegroundWindow()
            $hidden.Dispose()
            Add-Content -LiteralPath $log -Encoding ascii -Value (
                'lithedit: hidden desktop PID {0} foreground before=0x{1:X} after=0x{2:X}' -f
                    $processId, $foregroundBefore.ToInt64(), $foregroundAfter.ToInt64())
        } else {
            $process.Dispose()
        }
    }
}
$timer.Stop()
[pscustomobject]@{
    World = $World
    ProcessId = $processId
    CommandLine = '"{0}" {1}' -f $exe, ($arguments -join ' ')
    Log = $log
    Loaded = [bool](Select-String -LiteralPath $log -SimpleMatch "lithedit: world loaded worlds\$World")
    ExitCode = $exitCode
    TimedOut = $timedOut
    Seconds = [Math]::Round($timer.Elapsed.TotalSeconds, 2)
    SocketSamples = $socketSamples
}
