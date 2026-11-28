# Copy your own maps, editor backups and editor state to a private folder outside the repo.
# Game-derived data: never copy this into a git repository or a cloud folder.
# Additive only (robocopy /E, no /MIR or /PURGE): files deleted on C: are kept on D:.
param([string]$Destination = 'D:\Backups\LithEdit-maps')

$ErrorActionPreference = 'Stop'
$project = Split-Path $PSScriptRoot -Parent
$sources = @{
    'Worlds-user'    = 'dedit_project\Worlds\user'
    'editor-backups' = 'build\editor-backups'
    'editor-state'   = 'build\editor-state'
}
$failed = $false
foreach ($name in $sources.Keys) {
    $from = Join-Path $project $sources[$name]
    if (-not (Test-Path $from)) { Write-Warning "Missing $from"; continue }
    $to = Join-Path $Destination $name
    robocopy $from $to /E /COPY:DAT /DCOPY:T /R:1 /W:1 /NP /NFL /NDL /XF '*.session.lock' '*.session.guard' | Out-Null
    # robocopy exit codes 0-7 mean success; 8 or more means at least one copy failed.
    if ($LASTEXITCODE -ge 8) { Write-Warning "Copy failed for $name (robocopy $LASTEXITCODE)"; $failed = $true }
    else { Write-Output "$name -> $to" }
}
if ($failed) { exit 1 }
exit 0
