"""Desktop-owned server. No public CLI secrets, persistent bearer tokens or fixed service ports."""
import ctypes as c
from ctypes import wintypes as w
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading

import uvicorn
from .app import create_app


def own_process_tree():
    # This unnamed Windows job owns only this interpreter and descendants. When the
    # interpreter exits (including forced exits), the last handle closes with it.
    class Limits(c.Structure):
        _fields_ = [("time", c.c_int64 * 2), ("flags", w.DWORD),
                    ("min", c.c_size_t), ("max", c.c_size_t), ("count", w.DWORD),
                    ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD),
                    ("io", c.c_uint64 * 6), ("memory", c.c_size_t * 4)]
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    job = kernel.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (not job or not kernel.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess())):
        raise OSError("Cannot establish process ownership")
    return job


def send(**values):
    try:
        print(json.dumps(values), flush=True)
    except OSError:
        pass


def serve():
    job = own_process_tree()
    handshake = json.loads(sys.stdin.buffer.readline(8192))
    directory = Path(handshake["directory"]).resolve()
    scratch = directory / "tmp"
    scratch.mkdir(exist_ok=True, parents=True)
    tempfile.tempdir = str(scratch)
    os.environ.update(TMP=str(scratch), TEMP=str(scratch))
    logs = directory / "logs"
    logs.mkdir(exist_ok=True)
    log = logging.getLogger("rolechange")
    log.setLevel(logging.INFO)
    handler = RotatingFileHandler(logs / "app.log", maxBytes=262144, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    log.propagate = False
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app = create_app(directory, handshake.pop("token"), f"127.0.0.1:{port}")
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False,
                                lifespan="off", ws="none", proxy_headers=False, server_header=False,
                                timeout_keep_alive=2, timeout_graceful_shutdown=5))
        closing = threading.Event()

        def supervise():
            # A broken parent pipe has the same meaning as a normal desktop close.
            try:
                sys.stdin.buffer.read(1)
            finally:
                closing.set()
                app.state.tasks.stop()
                server.should_exit = True

        def announce():
            while not server.started:
                if closing.wait(0.025):
                    return
            log.info("ready")
            send(ready=port)

        threading.Thread(target=supervise, daemon=True).start()
        threading.Thread(target=announce, daemon=True).start()
        try:
            server.run(sockets=[sock])
        finally:
            closing.set()
            uncertain = app.state.tasks.shutdown()
            log.info("server closed pending=%s", uncertain)
            send(closed=True, uncertain=uncertain)
            app.state.library.close()


if __name__ == "__main__":
    try:
        serve()
    except Exception:
        send(failed=True)
        sys.exit(1)
