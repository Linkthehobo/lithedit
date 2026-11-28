from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
POWERSHELL = ["powershell", "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File"]
