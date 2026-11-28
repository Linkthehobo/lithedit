function Stage-LitheditModules([string]$Output, [string]$Manifest, [string[]]$Names) {
    . (Join-Path $PSScriptRoot 'guard.ps1')
    $built = Join-Path $Output 'game_modules'
    $staged = Join-Path $Output 'game'
    Assert-LitheditPath $built
    $builtDir = Get-Item -LiteralPath $built -Force
    if (!$builtDir.PSIsContainer -or ($builtDir.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected a regular build directory: $built"
    }
    foreach ($name in $Names) {
        $source = Join-Path $built $name
        Assert-LitheditPath $source
        $item = Get-Item -LiteralPath $source -Force
        if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Expected a regular build output: $source"
        }
    }
    Assert-LitheditPath $staged
    Assert-LitheditPath $Manifest
    $resolvedOutput = Resolve-LitheditPath $Output
    $target = Join-Path $resolvedOutput 'game'
    if ((Resolve-LitheditPath $staged) -ine $target) { throw "Unexpected staging path: $staged" }

    if (Test-Path -LiteralPath $target) {
        # Inspect links before recursive deletion, including links below stale directories.
        $pending = [Collections.Generic.Stack[string]]::new()
        $pending.Push($target)
        while ($pending.Count) {
            $item = Get-Item -LiteralPath $pending.Pop() -Force
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Unexpected link in staged game directory: $($item.FullName)"
            }
            if ($item.PSIsContainer) {
                foreach ($child in Get-ChildItem -LiteralPath $item.FullName -Force) {
                    $pending.Push($child.FullName)
                }
            }
        }
        Remove-Item -LiteralPath $target -Recurse -Force
    }
    New-Item -ItemType Directory -Path $target | Out-Null
    $hashes = [ordered]@{}
    foreach ($name in $Names) {
        $destination = Join-Path $target $name
        Copy-Item -LiteralPath (Join-Path $built $name) -Destination $destination
        $hashes[$name] = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $hashes | ConvertTo-Json | Set-Content -LiteralPath $Manifest -Encoding ASCII
}
