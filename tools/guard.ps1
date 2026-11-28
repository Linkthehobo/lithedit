function Get-LitheditLocalPath([string]$Path) {
    $local = $Path.Replace('/', '\')
    if ($local -match '^\\\\[?]\\[a-zA-Z]:\\') { $local = $local.Substring(4) }
    if ($local.StartsWith('\\')) { throw "Refusing UNC or device path: $local" }
    $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($local)
    if ($full.StartsWith('\\')) { throw "Refusing UNC or device path: $full" }
    $full
}

function Test-LitheditUnderRoot([string]$Path, [string]$Root) {
    $Path.Equals($Root, [StringComparison]::OrdinalIgnoreCase) -or
        $Path.StartsWith($Root.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase)
}

function Resolve-LitheditPath([string]$Path, [string[]]$Forbidden, [int]$LinkDepth = 0) {
    if ($LinkDepth -gt 63) { throw "Too many links while resolving: $Path" }
    $full = Get-LitheditLocalPath $Path
    foreach ($root in $Forbidden) {
        if (Test-LitheditUnderRoot $full $root) { throw "Refusing a path in the live install: $full" }
    }

    $parent = [IO.Path]::GetDirectoryName($full)
    if (!$parent) { return $full }
    $resolvedParent = Resolve-LitheditPath $parent $Forbidden $LinkDepth
    $resolved = [IO.Path]::Combine($resolvedParent, [IO.Path]::GetFileName($full))
    foreach ($root in $Forbidden) {
        if (Test-LitheditUnderRoot $resolved $root) { throw "Refusing a path in the live install: $resolved" }
    }

    $item = Get-Item -LiteralPath $resolved -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        $target = @($item.Target)[0]
        if (!$target) { throw "Cannot resolve reparse point: $resolved" }
        if (![IO.Path]::IsPathRooted($target)) { $target = [IO.Path]::Combine($resolvedParent, $target) }
        return Resolve-LitheditPath $target $Forbidden ($LinkDepth + 1)
    }
    $resolved
}

function Assert-LitheditPath([string]$Path) {
    # Keep the lexical and resolved roots so aliases to either are refused.
    $root = $env:LITHEDIT_FORBIDDEN_ROOT
    if (!$root) { $root = 'D:\Games\Community of Mankind\FoMR' }
    $root = (Get-LitheditLocalPath $root).TrimEnd('\')
    $realRoot = Resolve-LitheditPath $root
    $null = Resolve-LitheditPath $Path @($root, $realRoot)
}
