"""Check whether safety tests catch deliberate mutations. Run on a clean tree only."""
import subprocess
from pathlib import Path
REPO = Path(__file__).resolve().parents[2]
PY = str(REPO / ".venv/Scripts/python.exe")
M = [
 ("guard_path off", "tools/guard.py", "    reject(requested)\n", "    return\n", "tests/test_path_guard.py tests/test_dedit_write_guard.py"),
 ("project_path outside-root check off", "tools/guard.py", "    if not path.is_relative_to(root) or any", "    if False and any", "tests/test_path_guard.py tests/test_project_path.py"),
 ("pipe accepts remote clients", "tools/agent_link.py", "| _winapi.PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,", "| _winapi.PIPE_WAIT,", "tests/test_agent_link.py tests/test_agent_link_security.py"),
 ("pipe default DACL", "tools/agent_link.py", "PIPE_REJECT_REMOTE_CLIENTS, 1, 65536, 65536, 1000, security)", "PIPE_REJECT_REMOTE_CLIENTS, 1, 65536, 65536, 1000, None)", "tests/test_agent_link.py tests/test_agent_link_security.py"),
 ("pipe HMAC skipped", "tools/agent_link.py", "                    deliver_challenge(conn, key)\n                    answer_challenge(conn, key)\n", "", "tests/test_agent_link.py tests/test_agent_link_security.py"),
 ("pipe tool allowlist off", "tools/agent_link.py", "if not isinstance(tool, str) or tool not in TOOL_NAMES:", "if not isinstance(tool, str):", "tests/test_agent_link.py tests/test_agent_link_security.py"),
 ("project_path reparse check off", "tools/guard.py", "        if S_ISLNK(info.st_mode) or", "        if False and", "tests/test_path_guard.py tests/test_project_path.py"),
 ("lock steals live owner", "tools/edit_lock.py", "if _alive(owner[\"pid\"], owner.get(\"created\")):", "if False:", "tests/test_edit_lock.py"),
 ("stale-writer check off", "tools/edit_save.py", "if previous is None or previous_hash != self._disk_hash", "if False", "tests/test_edit_save.py tests/test_edit_session_main.py"),
 ("staged-save target-hash check off", "tools/edit_save.py", "if current_hash != previous_hash", "if False", "tests/test_edit_save.py"),
 ("agent may undo user steps", "tools/edit_document.py", "if stack and self._author(stack[-1]) != \"agent\"", "if False", "tests/test_undo_authorship.py tests/test_agent_tools.py"),
 ("handover brush geometry row off", "tools/handover_source.py", "            if a.faces != b.faces:\n", "            if False:\n", "tests/test_handover.py"),
]
if subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO).strip():
    raise SystemExit("Run on a clean tree only.")
for name, rel, old, new, tests in M:
    f = REPO / rel
    text = f.read_text(encoding="utf-8")
    if text.count(old) != 1:
        print(f"SKIP  {name}: pattern count {text.count(old)}"); continue
    try:
      try:
        f.write_text(text.replace(old, new), encoding="utf-8")
        r = subprocess.run([PY, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--basetemp", str(REPO/"build/pyt-mut"), *tests.split()],
                           cwd=REPO, capture_output=True, text=True, timeout=120)
        tail = (r.stdout.strip().splitlines() or ["?"])[-1]
        print(("KILLED  " if r.returncode else "SURVIVED") + f" {name}: {tail}", flush=True)
      except subprocess.TimeoutExpired:
        print(f"HANG    {name}: tests hung (counts as caught, but slowly)", flush=True)
    finally:
        subprocess.run(["git", "checkout", "--", rel], cwd=REPO)
