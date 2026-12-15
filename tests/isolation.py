"""Audit the portable archive in a fresh Unicode path, with no PATH to a host Python or old services."""
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


def guarded_start():
    # The package's isolated _pth resolves this interpreter's modules. No imports
    # from the source checkout. Reject old roots and service addresses at audit time.
    executable = Path(sys.executable).resolve()
    core = executable.parents[1]
    for entry in sys.path:
        assert Path(entry).resolve().is_relative_to(core), entry
    denied = []

    def guard(event, args):
        if event in ("open", "os.listdir", "os.scandir", "subprocess.Popen", "ctypes.dlopen"):
            path = str(args[0] if args else "").replace("/", "\\").casefold()
            if "dhlive" in path:
                denied.append(event)
                raise PermissionError("Old product paths are unavailable")
        if event == "socket.connect":
            address = args[1]
            if address[0] != "127.0.0.1" or address[1] in {7890, 18099, 18500}:
                denied.append(event)
                raise PermissionError("Only the test application's loopback port is available")
    sys.addaudithook(guard)
    from server.main import serve
    serve()
    assert not denied, denied


def environment(work):
    keys = ("SystemRoot", "WINDIR", "SystemDrive", "ProgramFiles", "COMSPEC", "ProgramData", "USERPROFILE", "PATHEXT")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    windir = Path(env["SystemRoot"])
    env["PATH"] = os.pathsep.join(map(str, [windir, windir / "System32"]))
    env.update(LOCALAPPDATA=str(work), APPDATA=str(work), TEMP=str(work), TMP=str(work),
               ROLECHANGE_DATA_DIR=str(work / "RoleChange"))
    return env


def check_backend(core, work, env, expect_ready):
    import http.client
    auth = secrets.token_hex(32)
    proc = subprocess.Popen([core / "runtime/python.exe", "-B", "-X", "utf8", "-u", __file__, "--guarded"],
                            cwd=work, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        proc.stdin.write(json.dumps({"token": auth, "directory": str(work / "RoleChange")}).encode() + b"\n")
        proc.stdin.flush()
        ready = json.loads(proc.stdout.readline())
        port = ready["ready"]
        assert port not in (7890, 18099, 18500)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)

        def get(path, code=200, headers=None):
            conn.request("GET", path, headers={"X-RoleChange": auth} if headers is None else headers)
            response = conn.getresponse()
            assert response.status == code, (path, response.status)
            return response.read()
        get("/api/status", 403, {})
        assert b"RoleChange" in get("/")
        assert json.loads(get("/api/status"))["state"] == "idle"
        assert not json.loads(get("/api/assets"))
        assert not json.loads(get("/api/devices"))["error"]
        for engine in ("vidu", "xmax"):
            result = json.loads(get("/api/" + engine + "/config"))
            assert result["media_ready"] is expect_ready and not result["configured"], result
            if engine == "xmax":
                assert result["model"] == "x2.2" and result["sdk_version"] == "2.2.1"
                assert result["adaptive_quality"] is True
        conn.close()
        proc.stdin.close()
        result = json.loads(proc.stdout.readline())
        assert result == {"closed": True, "uncertain": False}, result
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def check_worker_startup(core, work, env):
    # Exercise the real entrypoint while the parent's input pipe stays OPEN.
    # A device id can only be a SHA-256 hex string. This one cannot resolve,
    # so both engines must return -2 before opening a camera or calling a service.
    for engine in ("xmax", "vidu"):
        image = b"test" * 16384 if engine == "xmax" else b""
        config = dict(mode="edit", camera_id="invalid-test-id", camera="fixture", output="fixture-output",
                      preview="Local\\RoleChangeTest-" + secrets.token_hex(32), bounds=[1280, 720],
                      image_length=len(image))
        if engine == "xmax":
            config.update(xmax_model="x2.2-flash", xmax_adaptive=False, xmax_uplink=2, xmax_downlink=4,
                          api_key="uk-fake-test-only", prompt="test", region="cn")
        start = time.monotonic()
        args = [core / "runtime/python.exe", "-B", "-u", "-m", "server.rtc_worker", "--worker", engine]
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              cwd=work, env=env, creationflags=subprocess.CREATE_NO_WINDOW) as child:
            try:
                child.stdin.write(json.dumps(config).encode("ascii") + b"\n" + image)
                child.stdin.flush()
                assert child.wait(timeout=12) == 1
                events = [json.loads(line) for line in child.stdout]
            finally:
                if child.poll() is None:
                    child.kill()
        expected = [{"event": "error", "code": -2, "sdk_code": 0}]
        if engine == "xmax":
            expected.append({"event": "release", "code": 0})
        assert events == expected, events
        print(f"{engine} worker reached invalid-device check in {time.monotonic() - start:.3f}s with stdin open")


def main():
    from server.components import COMPONENTS, VIDU_WEB, verify

    base = ROOT / "build"
    archive = base / "RoleChange-win-x64.zip"
    # The native archiver and unarchiver can share an implicit local code page.
    # Also verify a reader with no knowledge of the build machine's locale.
    with ZipFile(archive) as bundle:
        notice = bundle.read("RoleChange-Setup/使用说明.txt").decode("utf-8-sig")
        assert "安装 RoleChange Camera" in notice and "Windows 管理员" in notice
        for filename in ("UnityCaptureFilter32.dll", "UnityCaptureFilter64.dll", "Elevate.ps1",
                         "Manage-Camera.ps1", "Install.bat", "Uninstall.bat", "WinDevices.exe",
                         "THIRD_PARTY_NOTICES.txt"):
            path = Path("modules/virtual-camera") / filename
            assert bundle.read("RoleChange-Setup/resources/core/" + path.as_posix()) == (ROOT / path).read_bytes()
    # Fail before launching the real installer if an offline fixture is stale.
    for item in COMPONENTS:
        with (base / "cache" / item.cache).open("rb") as src:
            assert verify(src, item), item.cache
    with tempfile.TemporaryDirectory(dir=base / "tests", prefix="独立部署 带空格-") as d:
        work = Path(d)
        env = environment(work)
        subprocess.run(["tar.exe", "-xf", archive, "-C", d], env=env, check=True, timeout=150)
        app = work / "RoleChange-Setup"
        assert (app / "RoleChange.exe").is_file()
        assert (app / "使用说明.txt").is_file()
        core = app / "resources/core"
        assert not any(p.is_symlink() or p.is_junction() for p in app.rglob("*"))
        assert not list(core.rglob("pyvirtualcam")) and not list(core.rglob("XmaxSDK.dll"))
        assert not list(core.rglob("AliRTCSdk.dll"))
        assert not list(app.rglob("aliyun-rtc-sdk*.js"))
        assert not list(core.rglob("IAgoraRtcEngine.h"))
        check_backend(core, work, env, False)
        print("External package before installation: clean idle state, both components correctly missing.")
        shell = Path(env["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "RemoteSigned", "-File", core / "components.ps1",
                        "-Cache", base / "cache"], cwd=work, env=env, check=True, timeout=180)
        with (core / VIDU_WEB.members).open("rb") as sdk:
            assert verify(sdk, VIDU_WEB), "Missing or corrupt Vidu Web SDK"
        assert (core / "components.ready").read_text().strip() == (core / "portable.txt").read_text().strip()
        check_backend(core, work, env, True)
        check_worker_startup(core, work, env)
        print("External package after checksum-pinned offline installation: both probes ready, exit confirmed.")
    print("PASS: clean PATH, private data, restricted Python paths and ports, no links or original services.")


if __name__ == "__main__":
    if "--guarded" in sys.argv:
        guarded_start()
    else:
        main()
