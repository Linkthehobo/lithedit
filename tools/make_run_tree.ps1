param([string]$Source = 'C:\FoM-RE\fomr\samples\live_2026-11-18\Resources')

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'guard.ps1')
Assert-LitheditPath $Source
$expected = 'C:\FoM-RE\fomr\samples\live_2026-11-18\Resources'
$sourcePath = [IO.Path]::GetFullPath($Source).TrimEnd('\')
if ($sourcePath -ine $expected) { throw "Use the approved snapshot Resources directory: $expected" }

function Assert-PlainDirectory([string]$Path) {
    Assert-LitheditPath $Path
    $item = Get-Item -LiteralPath $Path -Force
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected a plain directory: $Path"
    }
}
for ($parent = [IO.DirectoryInfo]$sourcePath; $parent; $parent = $parent.Parent) {
    # This workspace is mounted through the approved RE Workspace junction.
    if ($parent.FullName -ieq 'C:\FoM-RE') {
        $mount = Get-Item -LiteralPath $parent.FullName -Force
        if ($mount.LinkType -eq 'Junction' -and
            @($mount.Target)[0] -ieq 'D:\Games\Community of Mankind\RE Workspace') { continue }
    }
    Assert-PlainDirectory $parent.FullName
}

$names = 'ClientFX', 'Interface', 'Models', 'Music', 'PS', 'RS', 'Shaders', 'Skins', 'Sounds',
    'Sprites', 'SpriteTextures', 'Tex', 'TextureEffectGroups', 'TextureScripts', 'Worlds'
$pending = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
$visited = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($name in $names) {
    $directory = Join-Path $sourcePath $name
    Assert-PlainDirectory $directory
    $pending.Push([IO.DirectoryInfo](Resolve-LitheditPath $directory))
}
# The renderer traverses asset subdirectories too. Resolve links before descending.
while ($pending.Count) {
    $directory = $pending.Pop()
    if (!$visited.Add($directory.FullName)) { continue }
    foreach ($entry in $directory.EnumerateFileSystemInfos()) {
        if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            Assert-LitheditPath $entry.FullName
            if ($entry -is [IO.DirectoryInfo]) {
                $pending.Push([IO.DirectoryInfo](Resolve-LitheditPath $entry.FullName))
            }
        } elseif ($entry -is [IO.DirectoryInfo]) {
            $pending.Push($entry)
        }
    }
}

$run = Join-Path (Split-Path $PSScriptRoot -Parent) 'run'
$assets = Join-Path $run 'assets'
foreach ($directory in @($run, $assets)) {
    Assert-LitheditPath $directory
    if (!(Test-Path -LiteralPath $directory)) { New-Item -ItemType Directory -Path $directory | Out-Null }
    Assert-PlainDirectory $directory
}

foreach ($item in Get-ChildItem -LiteralPath $assets -Force) {
    Assert-LitheditPath $item.FullName
    if ($item.Name -notin $names -or $item.LinkType -ne 'Junction' -or
        (@($item.Target)[0] -ine (Join-Path $sourcePath $item.Name))) {
        throw "Unexpected asset tree entry: $($item.FullName)"
    }
}
foreach ($name in $names) {
    $link = Join-Path $assets $name
    if (!(Test-Path -LiteralPath $link)) {
        New-Item -ItemType Junction -Path $link -Target (Join-Path $sourcePath $name) | Out-Null
    }
}
$assets
