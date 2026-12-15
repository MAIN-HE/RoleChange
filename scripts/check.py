"""Run isolated tests under the same interpreter as the desktop application."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
os.chdir(root)
sys.path.append(str(root / "build" / "tools"))
tmp = root / "build" / "tests"
tmp.mkdir(parents=True, exist_ok=True)
os.environ.update(ROLECHANGE_DATA_DIR=str(tmp), TEMP=str(tmp), TMP=str(tmp))
tempfile.tempdir = str(tmp)
suite = unittest.defaultTestLoader.discover(str(root / "tests"), pattern="test_*.py")
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
