param([Parameter(Mandatory)][string]$Editor, [Parameter(Mandatory)][ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$Run)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'guard.ps1')
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root "build/dedit_perf/$Run"
Assert-LitheditPath $out
Assert-LitheditPath $Editor
$Editor = (Resolve-Path -LiteralPath $Editor).Path
New-Item -ItemType Directory -Path $out | Out-Null
Set-Content -LiteralPath (Join-Path $out 'results.csv') -Value 'map,source_bytes,source_sha256,save_sha256,load_ms,save_ms,peak_bytes,brushes,polygons,vertices,nodes,depth,render_only,rebuild_ms,foreground_before,foreground_after'
Add-Type -Path (Join-Path $PSScriptRoot 'HiddenDesktopProcess.cs')
$worlds = Join-Path $root 'dedit_project/Worlds'
$sources = @(Get-ChildItem -LiteralPath "$worlds/fomr" -Filter '*.lta' | Sort-Object Name)
$sources += Get-Item -LiteralPath "$worlds/LithEditRoom.lta", 'C:/FoM-RE/fom_tools_sdk/TOOLS_FOM/Resources/Worlds/Paris.ltc'
foreach ($source in $sources) {
    Assert-LitheditPath $source.FullName
    $group = if ($source.Extension -eq '.ltc') { 'sdk' } elseif ($source.Directory.Name -eq 'Worlds') { 'user' } else { $source.Directory.Name }
    $id = "$group-$($source.BaseName)"
    $saved = Join-Path $out 'saved.lta'
    $stdout = Join-Path $out "$id.stdout"
    $stderr = Join-Path $out "$id.stderr"
    $before = [HiddenDesktopProcess]::GetForegroundWindow()
    $child = [HiddenDesktopProcess]::Start($Editor, ('--measure-lta "{0}" "{1}"' -f $source.FullName, $saved), $out, $stdout, $stderr)
    try {
        if (!$child.Process.WaitForExit(120000)) { throw "Timed out on $id" }
        if ($child.Process.ExitCode -ne 0) { throw "$id exited with $($child.Process.ExitCode)" }
    } finally {
        if (!$child.Process.HasExited) { $child.Process.Kill(); $child.Process.WaitForExit() }
        $child.Dispose()
    }
    $after = [HiddenDesktopProcess]::GetForegroundWindow()
    $stats = Get-Content -LiteralPath $stdout -Tail 1
    if ($stats -notmatch '^\d+\.\d+,\d+\.\d+(,\d+){6}(,\d+,\d+\.\d+)?$') { throw "Invalid probe output for $id" }
    if (($stats -split ',').Count -eq 8) { $stats += ',,' }
    $row = "$group/$($source.BaseName),$($source.Length),$((Get-FileHash -LiteralPath $source.FullName).Hash),$((Get-FileHash -LiteralPath $saved).Hash),$stats,$($before.ToInt64()),$($after.ToInt64())"
    Add-Content -LiteralPath (Join-Path $out 'results.csv') -Value $row
    Remove-Item -LiteralPath $saved
}
