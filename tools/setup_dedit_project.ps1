param([string]$SdkResources)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'guard.ps1')

$root = Split-Path $PSScriptRoot -Parent
$project = Join-Path $root 'dedit_project'
$assets = & (Join-Path $PSScriptRoot 'make_run_tree.ps1')
$module = Join-Path $root 'build/engine/RelWithDebInfo/game/Object.lto'
$resources = Join-Path $project 'Resources'
$worlds = Join-Path $project 'Worlds'
$worldMarker = Join-Path $worlds 'DirTypeWorlds'
$descriptor = Join-Path $project 'LithEdit.dep'
$stagedModule = Join-Path $project 'Object.lto'

foreach ($path in @($project, $assets, $module, $resources, $worlds, $worldMarker, $descriptor, $stagedModule)) {
    Assert-LitheditPath $path
}
if (!(Test-Path -LiteralPath $assets -PathType Container)) { throw "Missing run assets: $assets" }
if (!(Test-Path -LiteralPath $module -PathType Leaf)) { throw "Missing staged module: $module" }
foreach ($path in @($project, $worlds, $worldMarker, $descriptor, $stagedModule)) {
    $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected project link: $path"
    }
}

$null = New-Item -ItemType Directory -Path $project -Force
$null = New-Item -ItemType Directory -Path $worlds -Force
if (!(Test-Path -LiteralPath $worldMarker)) {
    [IO.File]::WriteAllBytes($worldMarker, [byte[]]@())
}
if (!(Test-Path -LiteralPath $descriptor)) {
    # DEdit accepts an empty .dep and writes its own settings when saving.
    [IO.File]::WriteAllBytes($descriptor, [byte[]]@())
}
if (!(Test-Path -LiteralPath $stagedModule) -or (Get-FileHash -LiteralPath $stagedModule).Hash -ne (Get-FileHash -LiteralPath $module).Hash) {
    Copy-Item -LiteralPath $module -Destination $stagedModule -Force
}
if (!(Test-Path -LiteralPath $resources)) {
    $null = New-Item -ItemType Junction -Path $resources -Target $assets
}
$link = Get-Item -LiteralPath $resources -Force
if ($link.LinkType -ne 'Junction' -or (Resolve-LitheditPath $resources) -ine (Resolve-LitheditPath $assets)) {
    throw "Resources must be a junction to $assets"
}

if ($SdkResources) {
    function Add-ResourceJunction([string]$Path, [string]$Target) {
        Assert-LitheditPath $Path
        Assert-LitheditPath $Target
        if (!(Test-Path -LiteralPath $Target -PathType Container)) { throw "Missing resources: $Target" }
        $existing = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
        if (!$existing) {
            $existing = New-Item -ItemType Junction -Path $Path -Target $Target
        }
        if ($existing.LinkType -ne 'Junction' -or (Resolve-LitheditPath $Path) -ine (Resolve-LitheditPath $Target)) {
            throw "Unexpected resource path: $Path"
        }
    }

    Assert-LitheditPath $SdkResources
    $sdkWorlds = Join-Path $SdkResources 'Worlds'
    $editable = Join-Path $worlds 'sdk'
    Assert-LitheditPath $sdkWorlds
    Assert-LitheditPath $editable
    if ((Resolve-LitheditPath $editable) -ine (Join-Path (Resolve-LitheditPath $worlds) "sdk")) {
        throw "SDK world copies require a local directory: $editable"
    }
    Add-ResourceJunction (Join-Path $project 'Models') (Join-Path $SdkResources 'Models')
    Add-ResourceJunction (Join-Path $project 'Tex') (Join-Path $assets 'Tex')
    $null = New-Item -ItemType Directory -Path $editable -Force
    $sdkMarker = Join-Path $editable 'DirTypeWorlds'
    if (!(Test-Path -LiteralPath $sdkMarker)) {
        [IO.File]::WriteAllBytes($sdkMarker, [byte[]]@())
    }
    foreach ($world in Get-ChildItem -LiteralPath $sdkWorlds -File -Filter '*.ltc') {
        Assert-LitheditPath $world.FullName
        if ($world.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected SDK world link: $world" }
        $copy = Join-Path $editable $world.Name
        Assert-LitheditPath $copy
        if (!(Test-Path -LiteralPath $copy)) {
            Copy-Item -LiteralPath $world.FullName -Destination $copy
            (Get-Item -LiteralPath $copy).IsReadOnly = $false
        }
    }
}
Write-Output $descriptor
