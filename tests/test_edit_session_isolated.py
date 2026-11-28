import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_edit_session_starts_in_isolated_mode():
    # The launcher runs `python -I tools/edit_session.py`; pytest's own sys.path hid an import failure.
    result = subprocess.run([sys.executable, "-I", str(ROOT / "tools/edit_session.py"), "--help"],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
