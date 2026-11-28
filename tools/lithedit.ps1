# Use -? for commands and examples. This script also runs in Windows PowerShell 5.1.
param(
    [string]$Command,
    [string]$Map,
    [string]$Profile,
    [switch]$All,
    [switch]$Force,
    [switch]$Shipped,
    [switch]$QuitAfterLoad,
    [switch]$Strict,
    [switch]$Quick,
    [string]$Note,
    [string]$Base,
    [switch]$ArgumentsOnly,
    [switch]$EditorLock,
    [switch]$ValidationSource,
    [switch]$StagedSource
)

$ErrorActionPreference = 'Stop'
if (!$Command -or $Command -in '-?', 'help' -or $Map -eq '-?') {
    @'
LithEdit offline map workflow

  setup                                Check requirements, build and stage DEdit
  list                                 Show maps and changes since compilation
  convert <map> [-Force]               Make an editable FoM:R world
  convert -All [-Force]                Convert all supported FoM:R worlds
  edit <map>                           Open the world in DEdit
  editor <user/map|fomr/map> [-Base <shipped-map>]
                                       Open the in-engine editor
  compile <map> [-Profile Terrain|Preview|Final] [-Base <shipped-map>]
                                       Compile and check (default Terrain)
  view <map> [-Shipped]                Fly the latest checked build or original
  check <map> [-Strict]                Check the latest build or original
                                       (-Strict: build must match the original exactly)
  go <map>                             Compile with Preview, check and fly
  handover <map> [-Profile Final|Preview] [-Note "text"] [-Base <shipped-map>]
                                       Package a checked FoM:R world (default Final)

Use fomr/Map, sdk/Map or user/Map to choose a source.
Use -QuitAfterLoad with view or go for an automated load check.
See docs/USER_GUIDE.md for the daily workflow and file locations.
'@
    exit 0
}

. (Join-Path $PSScriptRoot 'guard.ps1')
$root = Split-Path $PSScriptRoot -Parent
$realRoot = Resolve-LitheditPath $root
$project = Join-Path $root 'dedit_project'
$worlds = Join-Path $project 'Worlds'
$assets = Join-Path $root 'run/assets/Worlds'
$sdk = 'C:\FoM-RE\fom_tools_sdk\TOOLS_FOM\Resources'
$snapshotDate = '2026-11-18'
$snapshot = "C:\FoM-RE\fomr\samples\live_$snapshotDate\Resources\Worlds"
$engineSource = 'C:\Tools\lithtech\jupiter-src\repo'
$deditRegistry = 'HKCU:\Software\LithTech Inc.\Jupiter\DEdit'
$powerShell = Join-Path $PSHOME 'powershell.exe'
if ($PSVersionTable.PSEdition -eq 'Core') { $powerShell = Join-Path $PSHOME 'pwsh.exe' }

function Local([string]$Relative) {
    $path = Join-Path $root $Relative
    Assert-LitheditPath $path
    $expected = [IO.Path]::GetFullPath((Join-Path $realRoot $Relative))
    if ((Resolve-LitheditPath $path) -ine $expected -or !(Test-LitheditUnderRoot $expected $realRoot)) {
        throw "Expected a local LithEdit path without junctions or links: $path"
    }
    $path
}

function Start-Log([string]$Name) {
    $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmss.fffffffZ') + "-$PID"
    $directory = Local "build/logs/$Name/$stamp"
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    Write-Host "Logs: $directory"
    $directory
}

function Start-CommandTranscript([string]$Log) {
    $folder = Split-Path (Split-Path $Log) -Leaf
    $file = Local "build/logs/$folder/$(Split-Path $Log -Leaf)/console.txt"
    Start-Transcript -LiteralPath $file | Out-Null
}

function Assert-UnlinkedTree([string]$Path) {
    if (!(Test-Path -LiteralPath $Path -PathType Container)) { return }
    $pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $pending.Push([IO.DirectoryInfo]$Path)
    while ($pending.Count) {
        foreach ($entry in $pending.Pop().EnumerateFileSystemInfos()) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                Assert-LitheditPath $entry.FullName
                throw "Move this linked file or folder out of the LithEdit working tree: $($entry.FullName)"
            }
            if ($entry -is [IO.DirectoryInfo]) { $pending.Push($entry) }
        }
    }
}

function Invoke-Tool([string]$Script, [string[]]$Arguments = @()) {
    $path = Local "tools/$Script"
    & $powerShell -NoProfile -File $path @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Script failed (exit $LASTEXITCODE). See the messages above and the command log." }
}

function Get-Shipped([string]$Name) {
    $path = Join-Path $assets "$Name.dat"
    Assert-LitheditPath $path
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        $original = Join-Path $snapshot "$Name.dat"
        Assert-LitheditPath $original
        $expected = Join-Path (Resolve-LitheditPath $snapshot) "$Name.dat"
        if ((Resolve-LitheditPath $path) -ine $expected) {
            throw "The FoM:R map must come from the approved snapshot: $path"
        }
        $path
    }
}

function Get-Maps {
    foreach ($source in 'fomr', 'sdk', 'user') {
        $folders = @("dedit_project/Worlds/$source")
        if ($source -eq 'user') { $folders += 'dedit_project/Worlds' }
        foreach ($folder in $folders) {
            $path = Local $folder
            if (!(Test-Path -LiteralPath $path -PathType Container)) { continue }
            foreach ($item in Get-ChildItem -LiteralPath $path -File) {
                if ($item.Extension -notin '.lta', '.ltc' -or $item.BaseName -notmatch '^[a-zA-Z0-9_-]+$') { continue }
                [pscustomobject]@{ Source = $source; Name = $item.BaseName; Path = (Local "$folder/$($item.Name)"); Label = "$source/$($item.BaseName)" }
            }
        }
    }
}

function Select-Map([string]$Selector, [bool]$AllowShippedOnly) {
    $parts = $Selector -split '[/\\]'
    $name = $parts[-1]
    $matchesFound = @(Get-Maps | Where-Object { $_.Name -eq $name -and ($parts.Count -eq 1 -or $_.Source -eq $parts[0]) })
    if ($matchesFound.Count -eq 1) { return $matchesFound[0] }
    if ($matchesFound.Count -gt 1) {
        Write-Host "Which copy of $name do you want?"
        for ($index = 0; $index -lt $matchesFound.Count; $index++) {
            Write-Host "  $($index + 1). $($matchesFound[$index].Label) ($($matchesFound[$index].Path))"
        }
        $choice = 0
        if ([Console]::IsInputRedirected -or ![int]::TryParse((Read-Host 'Enter a number'), [ref]$choice) -or $choice -lt 1 -or $choice -gt $matchesFound.Count) {
            throw 'Choose a listed number, or run the command with a source such as fomr/TrainingCenter.'
        }
        return $matchesFound[$choice - 1]
    }
    if ($AllowShippedOnly -and ($parts.Count -eq 1 -or $parts[0] -eq 'fomr') -and (Get-Shipped $name)) {
        return [pscustomobject]@{ Source = 'fomr'; Name = $name; Path = ''; Label = "fomr/$name" }
    }
    throw "No editable world named '$Selector'. Run list, or convert a shipped FoM:R map first."
}

function Get-BuildName($World) { "LithEdit_$($World.Source)_$($World.Name)" }

function Get-Compiled($World, [string]$Preset, [switch]$IncludeAttempts) {
    $folder = Local "build/logs/$($World.Name)"
    if (!(Test-Path -LiteralPath $folder -PathType Container)) { return }
    $buildName = Get-BuildName $World
    foreach ($entry in Get-ChildItem -LiteralPath $folder -Directory | Sort-Object Name -Descending) {
        if ($entry.Name -notmatch '^\d{8}T\d{6}\.\d{7}Z-\d+$') { continue }
        $relative = "build/logs/$($World.Name)/$($entry.Name)"
        $receipt = Local "$relative/compiled.json"
        if (!(Test-Path -LiteralPath $receipt -PathType Leaf)) {
            if (!$IncludeAttempts) { continue }
            $receipt = Local "$relative/compiling.json"
            if (!(Test-Path -LiteralPath $receipt -PathType Leaf)) {
                # Older builds recorded the start in the transcript only.
                $console = Local "$relative/console.txt"
                if (Test-Path -LiteralPath $console -PathType Leaf) {
                    $profiles = if ($Preset) { $Preset } else { 'Terrain|Preview|Final' }
                    $pattern = '^Compiling ' + [regex]::Escape($World.Label) + " with ($profiles)\."
                    if (Select-String -LiteralPath $console -Pattern $pattern -Quiet) {
                        return [pscustomobject]@{ Failed = $true; Root = (Local $relative) }
                    }
                }
                continue
            }
            $attempt = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
            if ($attempt.SourcePath -eq $World.Path -and (!$Preset -or $attempt.Profile -eq $Preset)) {
                return [pscustomobject]@{ Failed = $true; Root = (Local $relative) }
            }
            continue
        }
        $record = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
        if ($record.SourcePath -ne $World.Path -or !$World.Path -or ($Preset -and $record.Profile -ne $Preset)) { continue }
        $dat = Local "$relative/Worlds/$buildName.dat"
        if (Test-Path -LiteralPath $dat -PathType Leaf) {
            return [pscustomobject]@{ Dat = $dat; Root = (Local $relative); Hash = $record.SourceHash; Profile = $record.Profile; Record = $record; CheckedAt = (Get-Item -LiteralPath $receipt).LastWriteTimeUtc }
        }
        if ($IncludeAttempts) { return [pscustomobject]@{ Failed = $true; Root = (Local $relative) } }
    }
}

function Get-Hash([string]$Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash }

function Invoke-Gates([string]$Dat, [string]$Name, [string]$Log, [switch]$Compare, [switch]$Handover, [string]$BaseName = $Name, [switch]$Sdk, [string]$EditedSource, [string]$BuildProfile) {
    Assert-LitheditPath $Dat
    $arguments = @($Dat)
    if ($Quick) { $arguments += '-Quick' }
    $original = $null
    if ($Sdk) { $arguments += '-Sdk' }
    elseif ($Compare) {
        $original = Get-Shipped $BaseName
        if ($original) { $arguments += @('-Against', $original) }
        if ($original -and $Strict) { $arguments += '-Strict' }
    }
    if ($EditedSource) {
        $baseWorld = Select-Map "fomr/$BaseName" $false
        $arguments += @('-BaseSource', $baseWorld.Path, '-EditedSource', $EditedSource)
        if ($BuildProfile -eq 'Terrain') { $arguments += '-UnlitProfile' }
        elseif ($BuildProfile) {
            $baseBuild = Get-Compiled $baseWorld $BuildProfile
            if ($baseBuild -and $baseBuild.Hash -eq (Get-Hash $baseWorld.Path)) {
                $arguments += @('-BaseDat', $baseBuild.Dat)
            }
        }
    }
    if ($Handover) { $arguments += '-Handover' }
    $gateLog = Local "build/logs/$Name/$(Split-Path $Log -Leaf)/checks.txt"
    $gate = Local 'tools/check_world.ps1'
    & $powerShell -NoProfile -File $gate @arguments |
        Tee-Object -FilePath $gateLog |
        Where-Object { $_ -match '^\s*(PASS |FAIL |WARN |INFO )' -or $_ -match '\.dat$' } |
        Out-Host
    if ($LASTEXITCODE -ne 0) { throw "World checks FAIL. See $gateLog." }
    if ($original) { Write-Host "Comparison details: $gateLog" }
    Write-Host 'World checks PASS.'
}

function Get-LithEditHead {
    $head = & git -C $root rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not determine the LithEdit revision.' }
    $head
}

function Lock-Build($World) {
    $path = Local "build/logs/$($World.Name)/build.lock"
    [IO.Directory]::CreateDirectory((Split-Path $path -Parent)) | Out-Null
    try { [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'None') }
    catch [IO.IOException] { throw "Another compile or handover is running for $($World.Name)." }
}

function Invoke-Compile($World, [string]$Preset, [string]$Log, [string]$BaseName) {
    $relative = "build/logs/$($World.Name)/$(Split-Path $Log -Leaf)"
    $sourcePath = if ($World.RecordSourcePath) { $World.RecordSourcePath } else { $World.Path }
    $record = [ordered]@{ SourcePath = $sourcePath; Profile = $Preset; SourceHash = (Get-Hash $World.Path) }
    $record | ConvertTo-Json | Set-Content -LiteralPath (Local "$relative/compiling.json") -Encoding UTF8
    . (Local 'tools/compile_profiles.ps1')
    $exe = Local 'build/workflow-tools/RelWithDebInfo/winpacker.exe'
    $packers = Local 'build/workflow-tools/RelWithDebInfo/packers'
    foreach ($file in @($exe, (Local 'build/workflow-tools/RelWithDebInfo/packers/PreProcessor.dll'), (Local 'dedit_project/LithEdit.dep'))) {
        if (!(Test-Path -LiteralPath $file -PathType Leaf)) { throw "Run setup first. Missing: $file" }
    }
    Assert-ProjectResources
    $null = & (Local 'tools/make_run_tree.ps1')
    $buildName = Get-BuildName $World
    $directory = Local "$relative/Worlds"
    $dat = Local "$relative/Worlds/$buildName.dat"
    $receipt = Local "$relative/compiled.json"
    New-Item -ItemType Directory -Path $directory | Out-Null
    $record.LithEdit = Get-LithEditHead
    $jupiter = Local 'build/workflow-tools/jupiter-head.txt'
    if (Test-Path -LiteralPath $jupiter -PathType Leaf) { $record.Jupiter = (Get-Content -LiteralPath $jupiter -Raw).Trim() }
    if (!$BaseName -and $World.Source -eq 'fomr') { $BaseName = $World.Name }
    if ($BaseName) {
        $record.BaseName = $BaseName
        $record.Converter = (Read-ConversionStamps)["fomr/$BaseName"].version
        $shipped = Get-Shipped $BaseName
        if ($shipped) { $record.OriginalHash = Get-Hash $shipped }
    }
    $arguments = '-file "{0}" -ProjectPath "{1}" -OutFile "{2}" -PackerDir "{3}" -SkipPropDlg -NoPauseWhenDone -LogToFile true -ErrorLog true -CenterWorld false -NumThreads 8 {4}' -f $World.Path,$project,$dat,$packers,$profileOptions[$Preset]
    $timer = [Diagnostics.Stopwatch]::StartNew()
    Write-Host "Compiling $($World.Label) with $Preset. Keep the saved world unchanged until this finishes."
    if (!('HiddenDesktopProcess' -as [type])) {
        Add-Type -Path (Local 'tools/HiddenDesktopProcess.cs')
    }
    $foregroundBefore = [HiddenDesktopProcess]::GetForegroundWindow()
    $packer = [HiddenDesktopProcess]::Start($exe, $arguments, $Log,
        (Join-Path $Log 'winpacker.stdout.log'), (Join-Path $Log 'winpacker.stderr.log'))
    $process = $packer.Process
    try {
        $null = $process.Handle
        while (!$process.WaitForExit(1000)) {
            if ($timer.Elapsed.TotalSeconds -ge $profileTimeouts[$Preset]) { throw "$Preset compile reached its time limit. See the WinPacker logs in $Log." }
            if ([int]$timer.Elapsed.TotalSeconds % 10 -eq 0) { Write-Host ("Still compiling ({0:n0}s)..." -f $timer.Elapsed.TotalSeconds) }
        }
        Write-Host ("WinPacker finished in {0:n1}s (exit {1})." -f $timer.Elapsed.TotalSeconds, $process.ExitCode)
        if ($process.ExitCode -ne 200 -or !(Test-Path -LiteralPath $dat -PathType Leaf) -or !(Get-Item -LiteralPath $dat).Length) {
            throw "WinPacker did not produce a usable map. See the WinPacker logs in $Log."
        }
    } finally {
        try {
            if (!$process.HasExited) { $process.Kill(); $process.WaitForExit() }
        } finally {
            $foregroundAfter = [HiddenDesktopProcess]::GetForegroundWindow()
            $packer.Dispose()
            Write-Host ('WinPacker foreground before=0x{0:X} after=0x{1:X}' -f
                $foregroundBefore.ToInt64(), $foregroundAfter.ToInt64())
        }
    }
    if ((Get-Hash $World.Path) -ne $record.SourceHash) { throw 'The world changed while packing. Save it and run compile again.' }
    if ($World.Source -eq 'sdk') { Invoke-Gates $dat $World.Name $Log -Sdk }
    elseif ($BaseName) {
        $editedSource = if ($World.Source -eq 'user') { $World.Path }
        Invoke-Gates $dat $World.Name $Log -Compare -BaseName $BaseName -EditedSource $editedSource -BuildProfile $Preset
    }
    else { Invoke-Gates $dat $World.Name $Log -Compare }
    if ((Get-Hash $World.Path) -ne $record.SourceHash) { throw 'The world changed while compiling. Save it and run compile again.' }
    $record.DatHash = Get-Hash $dat
    $pendingReceipt = Local "$relative/compiled.json.tmp"
    $record | ConvertTo-Json | Set-Content -LiteralPath $pendingReceipt -Encoding UTF8
    [IO.File]::Move($pendingReceipt, $receipt)
    Write-Host "Checked build: $dat"
    return [pscustomobject]@{ Dat = $dat; Root = $Log; Hash = $record.SourceHash; Profile = $Preset; Record = $record }
}

function Invoke-Handover($World, [string]$Preset, [string]$Log) {
    $baseName = if ($World.Source -eq 'fomr') { $World.Name } else { $Base }
    $original = if ($baseName) { Get-Shipped $baseName }
    if (!$original -or [IO.Path]::GetExtension($World.Path) -ne '.lta') {
        throw 'Handover requires an editable LTA with a shipped snapshot original. For user maps, specify -Base <shipped-map>.'
    }
    $build = Get-Compiled $World -IncludeAttempts
    $sourceHash = Get-Hash $World.Path
    if ($build.Failed) { throw "The latest build failed or is incomplete. Run compile again. See $($build.Root)." }
    $savedAt = (Get-Item -LiteralPath $World.Path).LastWriteTimeUtc
    if ($build -and ($build.Hash -ne $sourceHash -or $savedAt -gt $build.CheckedAt)) {
        $baseArgument = if ($World.Source -eq 'user') { " -Base $baseName" } else { '' }
        throw "Source is stale. Run .\tools\lithedit.ps1 compile $($World.Label) -Profile $Preset$baseArgument first."
    }
    $build = Get-Compiled $World $Preset -IncludeAttempts
    if ($build.Failed) { throw "The latest $Preset build failed or is incomplete. Run compile again. See $($build.Root)." }
    if (!$build -or $build.Hash -ne $sourceHash -or $savedAt -gt $build.CheckedAt -or !$build.Record.DatHash -or !$build.Record.Jupiter -or !$build.Record.LithEdit -or !$build.Record.OriginalHash) {
        $build = Invoke-Compile $World $Preset $Log $baseName
    }
    if ($build.Record.Jupiter -notmatch '^[0-9a-f]{40}$') { throw 'Jupiter build revision is unavailable. Run setup and compile again.' }
    $snapshotPath = Resolve-LitheditPath $original
    if ((Get-Hash $snapshotPath) -ne $build.Record.OriginalHash) { throw 'The shipped snapshot differs from the build record.' }
    $name = [IO.Path]::GetFileNameWithoutExtension($snapshotPath)
    # Use the directory entry to preserve the snapshot's exact filename casing.
    $originalFile = Get-ChildItem -LiteralPath $snapshot -Filter "$name.dat" -File | Where-Object Name -eq "$name.dat"
    $name = $originalFile.BaseName
    $stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmss.fffffffZ')
    $target = Local "build/handover/${name}_$stamp"
    $stage = Local "build/logs/$($World.Name)/$(Split-Path $Log -Leaf)/handover"
    New-Item -ItemType Directory -Path $stage | Out-Null
    $dat = Join-Path $stage $originalFile.Name
    $source = Join-Path $stage (Split-Path $World.Path -Leaf)
    Copy-Item -LiteralPath $build.Dat -Destination $dat
    Copy-Item -LiteralPath $World.Path -Destination $source
    if ((Get-Hash $dat) -ne $build.Record.DatHash -or (Get-Hash $source) -ne $build.Hash) {
        throw 'The package inputs differ from the successful build receipt.'
    }
    Invoke-Gates $dat $World.Name $Log -Compare -Handover -BaseName $baseName -EditedSource $source -BuildProfile $build.Profile
    $metadata = @{ Name = $name; Note = $Note; Original = $originalFile.FullName; DatName = $originalFile.Name; Build = $build.Record; Folder = (Split-Path $target -Leaf) }
    $metadata.OriginalReference = "FoM:R client snapshot $snapshotDate, Resources/Worlds/$($originalFile.Name)"
    $metadataPath = Join-Path $Log 'handover.json'
    $metadata | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $metadataPath -Encoding UTF8
    $zip = Join-Path $Log "${name}_handover.zip"
    & python -I (Local 'tools/handover_report.py') $metadataPath $stage (Join-Path $Log 'checks.txt') $zip
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate the handover report or archive.' }
    if ((Get-Hash $World.Path) -ne $build.Hash -or (Get-Hash $snapshotPath) -ne $build.Record.OriginalHash -or
        (Get-Item -LiteralPath $World.Path).LastWriteTimeUtc -ne $savedAt) {
        throw 'The source or snapshot changed during handover.'
    }
    New-Item -ItemType Directory -Path (Local 'build/handover') -Force | Out-Null
    Move-Item -LiteralPath $zip -Destination $stage
    Move-Item -LiteralPath $stage -Destination $target
    Write-Host "Handover: $target"
}

function Assert-ProjectResources {
    foreach ($name in 'Resources', 'Tex', 'Models') {
        $path = Join-Path $project $name
        Assert-LitheditPath $path
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if (!$item) { continue }
        if (!($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            Assert-UnlinkedTree $path
            continue
        }
        $target = switch ($name) {
            Resources { Join-Path $root 'run/assets' }
            Tex { Join-Path $root 'run/assets/Tex' }
            Models { Join-Path $sdk 'Models' }
        }
        Assert-LitheditPath $target
        if ((Resolve-LitheditPath $path) -ine (Resolve-LitheditPath $target)) { throw "Unexpected project resource link: $path" }
        if ($name -eq 'Models') { Assert-UnlinkedTree (Resolve-LitheditPath $target) }
    }
}

function Assert-ClassIconsDirectory {
    $display = Get-ItemProperty -LiteralPath "$deditRegistry\OptionsDisplay" -ErrorAction SilentlyContinue
    $icons = if ($display -and $null -ne $display.ClassIconsDir) { $display.ClassIconsDir } else { 'ClassIcons' }
    $icons = $icons.Replace('/', '\')
    if (!$icons) { return }
    if (![IO.Path]::IsPathRooted($icons)) { $icons = Join-Path $project $icons }
    Assert-LitheditPath $icons
    if (!(Test-LitheditUnderRoot (Resolve-LitheditPath $icons) (Resolve-LitheditPath $project))) {
        throw "ClassIconsDir resolves outside the DEdit project: $icons"
    }
}

function Invoke-View($World, $Build, [string]$Log) {
    if ($Build) {
        if ($World.Path -and (Get-Hash $World.Path) -ne $Build.Hash) { Write-Host 'The editable world has changed since this build.' }
        Write-Host "Opening checked $($Build.Profile) build: $($Build.Dat)"
    } else {
        if (!(Get-Shipped $World.Name)) { throw 'There is no checked build or shipped copy. Compile the world first.' }
        Write-Host "Opening shipped FoM:R map: $($World.Name)"
    }
    $arguments = @{ World = $World.Name; LogDirectory = $Log }
    if ($Build) {
        $arguments.WorldRoot = $Build.Root
        $arguments.World = Get-BuildName $World
        if (Get-Shipped $arguments.World) { throw 'The checked build name overlaps a shipped world.' }
    }
    if ($QuitAfterLoad) { $arguments.QuitAfterLoad = $true }
    $result = & (Local 'tools/run_world.ps1') @arguments
    $result | Format-List | Out-Host
    if (!$result.Loaded -or $result.TimedOut -or $result.ExitCode -ne 0) { throw "The viewer failed. See $($result.Log)." }
}

function Get-ConverterVersion {
    $version = & python -I (Local 'tools/convert_fomr_world.py') --stamp
    if ($LASTEXITCODE -ne 0 -or $version -cnotmatch '^[0-9]+\+[0-9a-f]+$') {
        throw 'Could not determine the converter version.'
    }
    return $version
}

function Read-ConversionStamps {
    $path = Local 'build/stamps.json'
    $stamps = @{}
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        $stream = [IO.File]::Open($path, 'Open', 'Read', ([IO.FileShare]::Read -bor [IO.FileShare]::Delete))
        $reader = [IO.StreamReader]::new($stream)
        try { $data = $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
        foreach ($entry in $data.PSObject.Properties) {
            $stamps[$entry.Name] = $entry.Value
        }
    }
    return $stamps
}

function Write-ConversionStamp($Label, $Version, $SourcePath) {
    $path = Local 'build/stamps.json'
    $temporary = Local 'build/stamps.json.tmp'
    $lockPath = Local 'build/stamps.lock'
    $digest = Get-Hash $SourcePath
    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    while ($true) {
        try {
            $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
            break
        } catch [IO.IOException] {
            if ([DateTime]::UtcNow -ge $deadline) { throw }
            Start-Sleep -Milliseconds 100
        }
    }
    try {
        $stamps = Read-ConversionStamps
        $stamps[$Label] = @{ version = $Version; sha256 = $digest }
        [IO.File]::WriteAllText($temporary, ($stamps | ConvertTo-Json -Depth 4))
        if ([IO.File]::Exists($path)) { [IO.File]::Replace($temporary, $path, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $path) }
    } finally { $lock.Dispose() }
}

function Write-StalenessWarnings {
    $toolStamp = Local 'build/workflow-tools/jupiter-head.txt'
    $packer = Local 'build/workflow-tools/RelWithDebInfo/packers/PreProcessor.dll'
    if (Test-Path -LiteralPath $packer -PathType Leaf) {
        $head = & git -C $engineSource rev-parse HEAD
        if ($LASTEXITCODE -ne 0) { throw 'Could not determine the Jupiter revision.' }
        $built = if (Test-Path -LiteralPath $toolStamp -PathType Leaf) { ([string](Get-Content -LiteralPath $toolStamp -Raw)).Trim() }
        if ($built -ne $head) {
            $built = if ($built) { $built } else { 'unrecorded' }
            Write-Warning "Workflow tools built from Jupiter $built. Current HEAD is $head. Run .\tools\lithedit.ps1 setup."
        }
    }

    $sources = @(Get-Maps | Where-Object { $_.Source -eq 'fomr' -and [IO.Path]::GetExtension($_.Path) -eq '.lta' })
    if (!$sources.Count) { return }
    $stamps = Read-ConversionStamps
    if (!$stamps.Count) { return }
    $current = Get-ConverterVersion
    foreach ($world in $sources) {
        $stamp = $stamps[$world.Label]
        if (!$stamp -or $stamp.version -eq $current) { continue }
        if ((Get-Hash $world.Path) -eq $stamp.sha256) {
            Write-Warning "$($world.Label) converted by an older converter ($($stamp.version)), unedited. Run .\tools\lithedit.ps1 convert $($world.Label) -Force to regenerate."
        } else {
            Write-Warning "$($world.Label) converted by an older converter ($($stamp.version)), edited since conversion. -Force would discard edits from the working source. Keep the source or merge manually."
        }
    }
}

function Stage-EditorTextures {
    # The engine mounts snapshot resources through junctions. Editor edits use a plain local catalog.
    $source = Join-Path (Split-Path $snapshot -Parent) 'Tex'
    $target = Local 'build/editor-textures/Tex'
    Assert-LitheditPath $source
    if ((Get-Item -LiteralPath $source -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Expected a plain snapshot texture directory: $source"
    }
    Assert-UnlinkedTree (Resolve-LitheditPath $source)
    Assert-UnlinkedTree $target
    & robocopy $source $target '*.dtx' /S /XJ /R:0 /W:0 /NJH /NJS /NDL /NFL /NP
    if ($LASTEXITCODE -ge 8) { throw "Could not stage the editor texture catalog (robocopy $LASTEXITCODE)." }
}

function Initialize-Workflow {
    $vs = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/2022/BuildTools'
    $cmake = Join-Path $vs 'Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe'
    $msvc = Join-Path $vs 'VC/Tools/MSVC'
    $d3dx = 'C:\Tools\lithtech\deps\d3dx\pkg\build\native'
    foreach ($path in @($cmake, $msvc, $d3dx, $engineSource, $sdk)) { Assert-LitheditPath $path }
    if (!(Test-Path -LiteralPath $cmake -PathType Leaf) -or !(Test-Path -LiteralPath $msvc -PathType Container)) {
        throw 'Install Visual Studio 2022 Build Tools with Desktop development with C++ and CMake at the default location.'
    }
    $kits = @(Get-ChildItem -LiteralPath $msvc -Directory | Where-Object {
        (Test-Path -LiteralPath (Join-Path $_.FullName 'bin/Hostx64/x86/cl.exe')) -and
        (Test-Path -LiteralPath (Join-Path $_.FullName 'atlmfc/include/afxwin.h'))
    })
    if (!$kits.Count) { throw 'Add the x86 MSVC compiler and C++ MFC for v143 to Visual Studio 2022 Build Tools.' }
    foreach ($file in 'include/d3dx9.h', 'release/lib/x86/d3dx9.lib', 'release/bin/x86/D3DX9_43.dll') {
        if (!(Test-Path -LiteralPath (Join-Path $d3dx $file) -PathType Leaf)) { throw "Extract Microsoft.DXSDK.D3DX 9.29.952.8 to C:\Tools\lithtech\deps\d3dx\pkg." }
    }
    $python = Get-Command python -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$python) { throw 'Install Python 3.10 or newer and add it to PATH.' }
    Assert-LitheditPath $python.Source
    Assert-LitheditPath 'C:/Tools/lithtech/blender-dat-import/blender-lithtech-dat-import'
    & $python.Source -I -c "import sys; assert sys.version_info >= (3, 10); sys.path.insert(0, 'C:/Tools/lithtech/blender-dat-import/blender-lithtech-dat-import'); from kaitai_lithtech_dat_struct import LithtechDat; print(sys.version.split()[0])"
    if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.10 or newer and check that the local Kaitai DAT parser is installed.' }
    if (!(Test-Path -LiteralPath (Join-Path $engineSource 'CMakeLists.txt'))) { throw "The Jupiter engine source is missing at $engineSource." }
    Write-Host 'Visual Studio, x86 MFC, D3DX and Python are ready. Checking incremental builds.'
    Assert-ProjectResources
    Stage-EditorTextures
    foreach ($relative in 'build/engine', 'build/workflow-tools', 'build/staged_modules.json', 'run', 'dedit_project', 'dedit_project/Worlds') {
        $null = Local $relative
    }
    foreach ($relative in 'build/engine', 'build/workflow-tools', 'dedit_project/Worlds') {
        Assert-UnlinkedTree (Local $relative)
    }
    if (Test-Path -LiteralPath (Join-Path $sdk 'Models') -PathType Container) {
        Assert-UnlinkedTree (Resolve-LitheditPath (Join-Path $sdk 'Models'))
    }
    Invoke-Tool 'build_engine.ps1'
    try { Invoke-Tool 'build_tools.ps1' @('-Workflow') }
    catch { throw "The editor tools could not build. If the workflow's DEdit window is open, save and close it before retrying. $($_.Exception.Message)" }
    if (Test-Path -LiteralPath $sdk -PathType Container) { Invoke-Tool 'setup_dedit_project.ps1' @('-SdkResources', $sdk) }
    else {
        Invoke-Tool 'setup_dedit_project.ps1'
        Write-Host "SDK resources were not found at $sdk. FoM:R and user worlds are available."
    }
    $userWorlds = Local 'dedit_project/Worlds/user'
    New-Item -ItemType Directory -Path $userWorlds -Force | Out-Null
    $marker = Local 'dedit_project/Worlds/user/DirTypeWorlds'
    if (!(Test-Path -LiteralPath $marker)) { New-Item -ItemType File -Path $marker | Out-Null }
    if (!(Test-Path -LiteralPath $deditRegistry)) { $null = New-Item -Path $deditRegistry -Force }
    $protectedRoots = @{
        ProtectedSamplesRoot = 'C:\FoM-RE\fomr\samples'
        ProtectedSdkRoot = 'C:\FoM-RE\fom_tools_sdk'
        ProtectedAssetsRoot = Resolve-LitheditPath (Join-Path $root 'run/assets')
        ProtectedFomrWorldsRoot = Local 'dedit_project/Worlds/fomr'
        ProtectedSdkWorldsRoot = Local 'dedit_project/Worlds/sdk'
    }
    foreach ($name in $protectedRoots.Keys) {
        $null = New-ItemProperty -LiteralPath $deditRegistry -Name $name -Value $protectedRoots[$name] -PropertyType String -Force
    }
    Write-Host 'Ready: DEdit, PreProcessor, offline viewer and the local project.'
}

function Invoke-Convert([string]$Name) {
    $original = Get-Shipped $Name
    if (!$original) { throw "No shipped FoM:R map named '$Name'. Run setup if the snapshot is missing." }
    $stream = [IO.File]::OpenRead($original)
    try {
        if ($stream.ReadByte() -ne 85 -or $stream.ReadByte() -ne 0 -or $stream.ReadByte() -ne 0 -or $stream.ReadByte() -ne 0) {
            throw "$Name uses an older map format. Conversion needs a v85 map."
        }
    } finally { $stream.Dispose() }

    $log = Start-Log $Name
    Start-CommandTranscript $log
    try {
        $null = Local 'build/fomr-converter'
        $null = Local "build/fomr-converter/$Name.json"
        $null = Local 'dedit_project/Worlds/fomr/DirTypeWorlds'
        $output = Local "dedit_project/Worlds/fomr/$Name.lta"
        $null = Local "dedit_project/Worlds/fomr/$Name.lta.tmp"
        # Hold an exclusive workflow lock while backing up and replacing the source.
        $lockPath = Local "build/logs/$Name/convert.lock"
        $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
        try {
            $compressed = Local "dedit_project/Worlds/fomr/$Name.ltc"
            if (Test-Path -LiteralPath $compressed -PathType Leaf) {
                throw "$Name already has a compressed editable source. Move the .ltc out of Worlds/fomr before converting."
            }
            if (Test-Path -LiteralPath $output) {
                if (!$Force) { throw "$Name already has an editable source. It may contain edits. Use convert $Name -Force to back it up and regenerate it." }
                $backup = Local "build/logs/$Name/$(Split-Path $log -Leaf)/$Name.backup.lta"
                Copy-Item -LiteralPath $output -Destination $backup
                if ((Get-Hash $backup) -ne (Get-Hash $output)) { throw 'The backup differs from the current source. Close DEdit and try again.' }
                Write-Host "Source backed up: $backup"
            }
            $arguments = @('-I', (Local 'tools/convert_fomr_world.py'), $Name)
            if ($Force) { $arguments += '--replace' }
            $version = Get-ConverterVersion
            & python @arguments
            if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $output -PathType Leaf)) { throw "Conversion failed for $Name. See $log." }
            Write-ConversionStamp "fomr/$Name" $version $output
            Write-Host "Editable source: $output"
        } finally { $lock.Dispose() }
    } catch {
        Write-Host "Error: $($_.Exception.Message)"
        throw
    } finally { Stop-Transcript | Out-Null }
}

try {
    if ($args.Count) { throw "Unknown argument: $($args[0]). Run lithedit.ps1 -? for help." }
    if ($Command -notin 'setup', 'list', 'convert', 'edit', 'editor', 'compile', 'view', 'check', 'go', 'handover') {
        throw "Unknown command '$Command'. Run lithedit.ps1 -? for help."
    }
    if (($All -or $Force) -and $Command -ne 'convert') { throw '-All and -Force are only for convert.' }
    if ($Shipped -and $Command -ne 'view') { throw '-Shipped is only for view.' }
    if ($QuitAfterLoad -and $Command -notin 'view', 'go') { throw '-QuitAfterLoad is only for view or go.' }
    if ($PSBoundParameters.ContainsKey('Base') -and
        ($Command -notin 'compile', 'handover', 'editor' -or $Map -notmatch '^user[/\\]' -or $Base -notmatch '^[A-Za-z0-9_-]+$')) {
        throw 'Use -Base <shipped-map> with editor, compile or handover user/<map>.'
    }
    if ($PSBoundParameters.ContainsKey('Note') -and $Command -ne 'handover') { throw '-Note is only for handover.' }
    if ($EditorLock -and ($Command -ne 'compile' -or !$Quick -or $Map -notmatch '^user[/\\][A-Za-z0-9_-]+$')) {
        throw '-EditorLock requires an editor Quick compile.'
    }
    if ($ValidationSource -and ($Command -ne 'compile' -or !$Quick -or !$Base -or
        $EditorLock -or $Profile -ne 'Preview' -or $Map -cnotmatch '^user/Validate_[0-9a-f]{32}$')) {
        throw '-ValidationSource requires a staged Quick preview validation map and a base.'
    }
    if ($StagedSource -and ($Command -ne 'compile' -or !$Quick -or !$Base -or
        !$EditorLock -or $Profile -ne 'Preview' -or $Map -notmatch '^user[/\\][A-Za-z0-9_-]+$')) {
        throw '-StagedSource requires compile user/<map> -Quick -Profile Preview -Base <shipped-map> -EditorLock.'
    }
    if ($Quick -and ($Command -ne 'compile' -or $Strict)) {
        throw '-Quick is only supported for compile without -Strict.'
    }
    if ($Command -eq 'handover' -and ($Strict -or ($Profile -and $Profile -notin 'Final', 'Preview'))) {
        throw 'Use -Profile Final or Preview with handover. Comparisons are informational.'
    }
    if ($Profile -and $Command -ne 'handover' -and ($Command -ne 'compile' -or $Profile -notin 'Terrain', 'Preview', 'Final')) {
        throw 'Use -Profile Terrain, Preview or Final with compile.'
    }
    if ($Command -in 'setup', 'list') {
        if ($Map) { throw "$Command does not take a map name." }
    } elseif ($Command -eq 'convert' -and $All) {
        if ($Map) { throw 'Choose a map name or -All.' }
    } elseif (!$Map -or $Map -notmatch '^(?:(?:fomr|sdk|user)[/\\])?[A-Za-z0-9_-]+$') {
        throw 'Enter a map name using letters, numbers, underscores or hyphens. Example: fomr/TrainingCenter.'
    }

    if ($Command -eq 'convert') {
        if (!$All) {
            if ($Map -match '^(sdk|user)[/\\]') { throw 'Convert takes FoM:R snapshot maps only.' }
            Invoke-Convert (($Map -split '[/\\]')[-1])
        } else {
            Assert-LitheditPath $assets
            if (!(Test-Path -LiteralPath $assets -PathType Container)) { throw 'Run setup first to stage the FoM:R snapshot.' }
            $failed = 0
            foreach ($file in Get-ChildItem -LiteralPath $assets -Filter '*.dat' -File) {
                if ($file.BaseName -notmatch '^[A-Za-z0-9_-]+$') { continue }
                if ($file.BaseName -eq 'DominionExodus') { Write-Host 'Skipping DominionExodus (older format).'; continue }
                try { Invoke-Convert $file.BaseName } catch { $failed++; Write-Host $_.Exception.Message }
            }
            if ($failed) { throw "$failed maps were kept or could not be converted. See the messages above." }
        }
        exit 0
    }

    if ($ArgumentsOnly -and $Command -ne 'editor') { throw '-ArgumentsOnly requires editor.' }
    if ($Command -eq 'editor') {
        if (!$ArgumentsOnly) {
            $editorArgs = @($Map, '--snapshot-resources', (Split-Path $snapshot -Parent))
            if ($Base) { $editorArgs += '--base', $Base }
            & python -I (Local 'tools/edit_session.py') @editorArgs
            exit $LASTEXITCODE
        }

        if ($Map -notmatch '^user[/\\]([A-Za-z0-9_-]+)$') { throw 'Editor builds require a user map.' }
        $name = $Matches[1]
        $world = [pscustomobject]@{
            Source = 'user'; Name = $name; Label = "user/$name"; Path = (Local "dedit_project/Worlds/user/$name.lta")
        }
        $compiled = Get-Compiled $world Preview -IncludeAttempts
        if (!$compiled -or $compiled.Failed -or $compiled.Hash -ne (Get-Hash $world.Path) -or
            [string]$compiled.Record.BaseName -ne $Base) {
            $lock = Lock-Build $world
            try {
                $Quick = $true
                $compiled = Invoke-Compile $world Preview (Start-Log $name) $Base
            } finally { $lock.Dispose() }
        }
        $buildName = Get-BuildName $world
        if (Get-Shipped $buildName) { throw 'The checked build name overlaps a shipped world.' }
        & (Local 'tools/run_world.ps1') -World $buildName -WorldRoot $compiled.Root -ArgumentsOnly
        exit 0
    }

    $world = $null
    if ($Map) {
        if ($ValidationSource) {
            $name = $Map.Split('/')[1]
            $world = [pscustomobject]@{
                Source = 'user'; Name = $name; Label = $Map
                Path = (Local "build/editor-state/validation/$name.lta")
            }
        } elseif ($StagedSource) {
            $name = ($Map -split '[/\\]')[-1]
            $world = [pscustomobject]@{
                Source = 'user'; Name = $name; Label = $Map
                Path = (Local "build/editor-state/staged/$name.lta")
                RecordSourcePath = (Local "dedit_project/Worlds/user/$name.lta")
            }
        } elseif ($Shipped) {
            $name = ($Map -split '[/\\]')[-1]
            $world = [pscustomobject]@{ Name = $name }
        } else { $world = Select-Map $Map ($Command -in 'view', 'check') }
    }
    $log = Start-Log $(if ($world) { $world.Name } else { "_$Command" })
    Start-CommandTranscript $log
    $buildLock = $null
    try {
        if ($EditorLock) {
            # The Python editor holds the exclusive lock through the child compile.
            try { $buildLock = Lock-Build $world }
            catch {
                if ($_.Exception.Message -ne "Another compile or handover is running for $($world.Name).") { throw }
            }
            if ($buildLock) { throw 'Editor build lock is missing.' }
        } elseif ($Command -in 'compile', 'go', 'handover') { $buildLock = Lock-Build $world }
        switch ($Command) {
            setup { Write-StalenessWarnings; Initialize-Workflow }
            list {
                Write-StalenessWarnings
                $found = @(Get-Maps)
                foreach ($source in 'fomr', 'sdk', 'user') {
                    Write-Host "${source}:"
                    foreach ($item in $found | Where-Object Source -eq $source | Sort-Object Name) {
                        $build = Get-Compiled $item
                        $state = if (!$build) { 'never compiled by this workflow' }
                            elseif ((Get-Hash $item.Path) -ne $build.Hash) { 'edited since compile' }
                            else { "up to date ($($build.Profile))" }
                        Write-Host "  $($item.Label) - $state"
                    }
                    if ($source -notin $found.Source) { Write-Host '  (none)' }
                }
                $converted = @($found | Where-Object Source -eq 'fomr' | ForEach-Object Name)
                Assert-LitheditPath $assets
                if (Test-Path -LiteralPath $assets -PathType Container) {
                    $remaining = @(Get-ChildItem -LiteralPath $assets -File -Filter '*.dat' |
                        Where-Object { $_.BaseName -notin $converted -and $_.BaseName -ne 'DominionExodus' } |
                        ForEach-Object BaseName)
                    if ($remaining.Count) { Write-Host "FoM:R maps you can convert: $($remaining -join ', ')" }
                }
            }
            edit {
                $editor = Local 'build/workflow-tools/RelWithDebInfo/DEdit.exe'
                $descriptor = Local 'dedit_project/LithEdit.dep'
                if (!(Test-Path -LiteralPath $editor) -or !(Test-Path -LiteralPath $descriptor)) { throw 'Run setup before opening DEdit.' }
                Assert-ClassIconsDirectory
                Assert-ProjectResources
                $null = & (Local 'tools/make_run_tree.ps1')
                $previous = $env:LITHEDIT_OPEN_WORLD
                try {
                    $env:LITHEDIT_OPEN_WORLD = $world.Path
                    Start-Process -FilePath $editor -WorkingDirectory $project -ArgumentList ('"{0}"' -f $descriptor)
                } finally { $env:LITHEDIT_OPEN_WORLD = $previous }
                Write-Host "Opening $($world.Path) in DEdit. Save the world before compiling."
            }
            compile {
                if (!$Profile) { $Profile = 'Terrain' }
                if ($Base -and !(Get-Shipped $Base)) { throw "No shipped FoM:R map named '$Base'." }
                $null = Invoke-Compile $world $Profile $log $Base
            }
            handover {
                if (!$Profile) { $Profile = 'Final' }
                Invoke-Handover $world $Profile $log
            }
            go {
                $compiled = Invoke-Compile $world Preview $log
                Invoke-View $world $compiled $log
            }
            view {
                $compiled = if (!$Shipped) { Get-Compiled $world }
                Invoke-View $world $compiled $log
            }
            check {
                $compiled = Get-Compiled $world
                if ($compiled) { Invoke-Gates $compiled.Dat $world.Name $log -Compare -Sdk:($world.Source -eq 'sdk') }
                else {
                    if ($world.Source -eq 'sdk') { throw 'There is no checked SDK build. Compile the world first.' }
                    $original = Get-Shipped $world.Name
                    if (!$original) { throw 'There is no checked build or shipped copy. Compile the world first.' }
                    Write-Host "Checking shipped FoM:R map: $($world.Name)"
                    Invoke-Gates $original $world.Name $log
                }
            }
        }
    } catch {
        Write-Host $_.Exception.Message
        throw
    } finally {
        if ($buildLock) { $buildLock.Dispose() }
        Stop-Transcript | Out-Null
    }
} catch {
    [Console]::Error.WriteLine("Error: $($_.Exception.Message)")
    exit 1
}
exit 0
