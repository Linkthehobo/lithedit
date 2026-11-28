param(
    [Parameter(Mandatory, Position=0)]
    [string]$Dat,
    [string]$Against,
    [string]$BaseSource,
    [string]$BaseDat,
    [switch]$UnlitProfile,
    [string]$EditedSource,
    # Strict: the candidate must reproduce -Against exactly (repack proof). Without it, comparisons are reported, not enforced,
    # because any real edit changes objects and collision.
    [switch]$Strict,
    [switch]$Sdk,
    [switch]$Handover,
    [switch]$Quick
)

if ($Quick -and ($Strict -or $Handover)) {
    Write-Output 'FAIL incompatible check options: -Quick requires a non-strict compile check.'
    exit 1
}

$checks = Join-Path $PSScriptRoot '../checks'
if ($Handover) { Write-Output '## Delivered DAT' }
if ($BaseSource -or $EditedSource) {
    if (!$BaseSource -or !$EditedSource) {
        Write-Output 'FAIL source gates: supply both -BaseSource and -EditedSource.'
        exit 1
    }
    $sourceArgs = @('--base', $BaseSource, '--edited', $EditedSource, '--brush-and-lighting-only')
    if (!$UnlitProfile) {
        $sourceArgs += @('--dat', $Dat)
        if ($BaseDat) { $sourceArgs += @('--base-dat', $BaseDat) }
    }
    $problems = @(python -I (Join-Path $checks 'source_gates.py') @sourceArgs 2>&1)
    if ($LASTEXITCODE -ne 0) {
        $problems | ForEach-Object { Write-Output "FAIL $_" }
        exit 1
    }
    if ($UnlitProfile) { Write-Output 'PASS source gates: brush properties' }
    else { Write-Output 'PASS source gates: brush properties and lighting coverage' }
}
python -I (Join-Path $checks 'jupiter_server_gate.py') $Dat 2>&1
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($Quick) {
    Write-Output 'INFO Quick skips movement sampling and shipped-original structural, object, lightmap and collision comparisons.'
    exit 0
}
python -I (Join-Path $checks 'movement_quality.py') $Dat 2>&1
if ($Handover -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if ($Sdk) {
    Write-Output 'INFO comparison skipped: SDK sources are Empire Rising-era; shipped originals are FoM:R.'
}
elseif ($Against) {
    if ($Handover) { Write-Output '## Shipped original' }
    python -I (Join-Path $checks 'jupiter_server_gate.py') $Against 2>&1
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $differences = 0
    if ($Handover) {
        python -I (Join-Path $checks 'movement_quality.py') $Against 2>&1
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Write-Output '## Comparison'
    }
    $objects = @(python -I (Join-Path $checks 'objects_exact.py') $Against $Dat 2>&1)
    if ($LASTEXITCODE -ne 0) { $differences++ }
    if ($Handover) { $objects -replace '^PASS |^FAIL ', 'INFO ' | ForEach-Object { $_ -replace 'INFO objects-exact: ([0-9,]+ bytes)$', 'INFO objects-exact: identical ($1)' } }
    else { $objects }
    python -I (Join-Path $checks 'lightmap_compare.py') $Against $Dat 2>&1
    $collision = @((Join-Path $checks 'engine_collision_oracle.py'), $Against, $Dat)
    if ($Strict) { $collision += '--gate' }
    python -I @collision 2>&1
    if ($Handover -and $LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    if ($LASTEXITCODE -ne 0) { $differences++ }
    if ($Strict -and $differences) { exit 1 }
    if ($differences) { Write-Output 'INFO comparison: differs from the original (expected after edits; use -Strict to require an exact repack)' }
}
exit 0
