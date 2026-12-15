"""Exercise the actual batch entry points with an isolated single-instance profile."""
import os
from pathlib import Path
import subprocess
import tempfile
import time

root = Path(__file__).resolve().parents[1]
flags = subprocess.CREATE_NO_WINDOW
with tempfile.TemporaryDirectory(dir=root / "build/tests", prefix="entry-") as d:
    work = Path(d)
    env = dict(os.environ, LOCALAPPDATA=d, APPDATA=d, TEMP=d, TMP=d)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    log = work / "RoleChange/logs/app.log"

    def command(name):
        subprocess.run([env["COMSPEC"], "/d", "/c", name], env=env, cwd=root,
                       creationflags=flags, check=True, timeout=70)

    def wait_log(event):
        until = time.monotonic() + 30
        while time.monotonic() < until:
            if log.is_file() and event in log.read_text(encoding="utf-8"):
                return
            time.sleep(0.2)
        raise RuntimeError("Missing lifecycle event " + event)

    try:
        command("start.bat")
        wait_log(" ready")
        time.sleep(2.5)
    finally:
        command("stop.bat")
    wait_log("server closed pending=False")
    assert log.read_text(encoding="utf-8").count(" ready") == 1
    time.sleep(2)
    print("PASS: start.bat -> one owned service -> stop.bat -> clean shutdown")
