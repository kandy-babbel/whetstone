import sys
from pathlib import Path

# The tests sit outside the extension, so they cannot find its scripts beside themselves.
REPO = Path(__file__).resolve().parents[2]
EXTENSION = REPO / "extensions" / "whetstone-core"
SCRIPTS = EXTENSION / "scripts"
PY = (sys.executable, "-I", "-B")
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True
