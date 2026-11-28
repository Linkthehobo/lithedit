from hidden_process import powershell


def test_window_is_created_only_on_hidden_desktop(tmp_path):
    result = powershell(
        """
$ErrorActionPreference = 'Stop'
Add-Type -Path $env:HIDDEN_LAUNCHER
$before = [HiddenDesktopProcess]::GetForegroundWindow()
$fixture = @"
Add-Type -AssemblyName System.Windows.Forms
`$form = New-Object Windows.Forms.Form
`$form.Text = 'LithEdit hidden desktop self-check'
`$form.Show()
[Console]::Out.WriteLine('fixture stdout')
[Console]::Error.WriteLine('fixture stderr')
`$timer = New-Object Windows.Forms.Timer
`$timer.Interval = 3000
`$timer.Add_Tick({ `$form.Close() })
`$timer.Start()
[Windows.Forms.Application]::Run(`$form)
"@
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($fixture))
$stdout = Join-Path $env:HIDDEN_DIR 'stdout.log'
$stderr = Join-Path $env:HIDDEN_DIR 'stderr.log'
$child = [HiddenDesktopProcess]::Start((Join-Path $PSHOME 'powershell.exe'),
    "-NoProfile -NonInteractive -STA -EncodedCommand $encoded", $env:HIDDEN_DIR, $stdout, $stderr)
try {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (!$child.HasHiddenWindow()) {
        if ($child.Process.HasExited -or $clock.Elapsed.TotalSeconds -gt 10) {
            throw "Fixture failed to create a window on LithEditProbe. $(Get-Content $stderr)"
        }
        Start-Sleep -Milliseconds 25
    }
    if ($child.HasDefaultWindow()) { throw 'Fixture window found on Default' }
    if ($child.Process.PriorityClass -ne 'BelowNormal') { throw 'Wrong fixture priority' }
    if (!$child.Process.WaitForExit(10000) -or $child.Process.ExitCode -ne 0) {
        throw 'Fixture failed to exit cleanly'
    }
    $after = [HiddenDesktopProcess]::GetForegroundWindow()
    Write-Output ('foreground before=0x{0:X} after=0x{1:X}' -f $before.ToInt64(), $after.ToInt64())
    if ($before -ne $after) { throw 'Foreground changed during the fixture run' }
    if ((Get-Content $stdout -Raw).Trim() -ne 'fixture stdout') { throw 'Missing fixture stdout' }
    if ((Get-Content $stderr -Raw) -notmatch 'fixture stderr') { throw 'Missing fixture stderr' }
} finally {
    if (!$child.Process.HasExited) { $child.Process.Kill(); $child.Process.WaitForExit() }
    $child.Dispose()
}
""",
        HIDDEN_DIR=str(tmp_path),
    )
    print(result.stdout.strip())
    assert result.returncode == 0, result.stderr
