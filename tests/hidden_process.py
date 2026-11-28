"""Run test fixtures using the same desktop launcher as the offline engine."""
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def powershell(script, **env):
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "HIDDEN_LAUNCHER": str(ROOT / "tools/HiddenDesktopProcess.cs"), **env},
        capture_output=True, text=True, timeout=45,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )


def run_hidden(exe, args, directory):
    stdout = directory / "hidden.stdout.log"
    stderr = directory / "hidden.stderr.log"
    result = powershell(
        """
$ErrorActionPreference = 'Stop'
Add-Type -Path $env:HIDDEN_LAUNCHER
$child = [HiddenDesktopProcess]::Start($env:HIDDEN_EXE, $env:HIDDEN_ARGS,
    $env:HIDDEN_DIR, $env:HIDDEN_STDOUT, $env:HIDDEN_STDERR)
try {
    if (!$child.Process.WaitForExit(15000)) { throw 'Hidden probe timed out' }
    $code = $child.Process.ExitCode
} finally {
    if (!$child.Process.HasExited) { $child.Process.Kill(); $child.Process.WaitForExit() }
    $child.Dispose()
}
exit $code
""",
        HIDDEN_EXE=str(exe), HIDDEN_ARGS=subprocess.list2cmdline(map(str, args)),
        HIDDEN_DIR=str(directory), HIDDEN_STDOUT=str(stdout), HIDDEN_STDERR=str(stderr),
    )
    if result.stderr:
        raise RuntimeError(result.stderr)
    return result.returncode
