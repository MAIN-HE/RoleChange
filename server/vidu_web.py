"""Isolated, single-session ARTC Web transport for Vidu Editing and Avatar."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import struct
import subprocess
import time

from .role_media_output import FrameError
from .vidu_media import _credentials

ROOT = Path(__file__).resolve().parents[1]
_HEADER = struct.Struct('<iII')
_SHA256 = '8100338351ce622a1d25e26997247e55b09135f458b90e748995b357ce26e376'


def command():
    if ROOT.name == 'core' and ROOT.parent.name == 'resources':
        args = [str(ROOT.parent.parent / 'RoleChange.exe')]
    else:
        desktop = ROOT / 'desktop'
        args = [str(desktop / 'node_modules/electron/dist/electron.exe'), str(desktop)]
    return [*args, '--vidu-media-worker']


def check_files(path):
    sdk = path / 'aliyun-rtc-sdk.js'
    try:
        return (sdk.stat().st_size == 968769 and hashlib.sha256(sdk.read_bytes()).hexdigest() == _SHA256
                and Path(command()[0]).is_file())
    except OSError:
        return False


def _read_frame(pipe):
    raw = pipe.read(_HEADER.size)
    if len(raw) != _HEADER.size:
        raise FrameError(-10)
    size, w, h = _HEADER.unpack(raw)
    if size in (-2, -3, -4, -5, -6, -7, -9, -10, -11, -12, -13, -14, -15) and not (w or h):
        raise FrameError(size)
    if not (0 < w <= 2560 and 0 < h <= 2560 and not (w % 2 or h % 2)
            and w * h <= 2560 * 1440 and size == w * h * 3 // 2):
        raise FrameError(-4)
    data = pipe.read(size)
    if len(data) != size:
        raise FrameError(-9)
    return data, w, h


class _Channel:
    def __init__(self):
        import _winapi
        self.name = secrets.token_hex(16)
        # First instance, local clients only, byte mode, non-blocking connect.
        self.handle = _winapi.CreateNamedPipe(
            r'\\.\pipe\RoleChange-' + self.name, _winapi.PIPE_ACCESS_DUPLEX | 0x80000,
            0x8 | 0x1, 1, 65536, 1024 * 1024, 0, 0)

    def connect(self, proc, stop, payload):
        import _winapi
        deadline = time.monotonic() + 8
        while not stop.is_set():
            if time.monotonic() >= deadline or proc.poll() is not None:
                raise FrameError(-10)
            try:
                _winapi.ConnectNamedPipe(self.handle)
            except OSError as exc:
                if exc.winerror == 536:  # ERROR_PIPE_LISTENING
                    stop.wait(.015)
                    continue
                if exc.winerror != 535:  # ERROR_PIPE_CONNECTED
                    raise
            pid = ctypes.c_ulong()
            client = ctypes.windll.kernel32.GetNamedPipeClientProcessId
            if not client(ctypes.c_void_p(self.handle), ctypes.byref(pid)) or pid.value != proc.pid:
                raise FrameError(-10)
            _winapi.SetNamedPipeHandleState(self.handle, _winapi.PIPE_WAIT, None, None)
            if _winapi.WriteFile(self.handle, payload) != (len(payload), 0):
                raise FrameError(-10)
            return

    def available(self):
        import _winapi
        return _winapi.PeekNamedPipe(self.handle, 0)[0]

    def read(self, count):
        import _winapi
        data, error = _winapi.ReadFile(self.handle, count)
        if error or not data:
            raise FrameError(-9)
        if len(data) == count:
            return data
        result = bytearray(data)
        while len(result) < count:
            part, error = _winapi.ReadFile(self.handle, count - len(result))
            if error or not part:
                raise FrameError(-9)
            result.extend(part)
        return result

    def close(self):
        import _winapi
        _winapi.CloseHandle(self.handle)


def _media_config(config):
    # Checks the mode, RTC identity and expiry. In Avatar it requires
    # this session's affirmative mic consent and rejects all camera fields.
    _credentials(config)
    rtc = {k: config['rtc'][k] for k in ('provider', 'token', 'user_id')}
    if config.get('mode') == 'avatar':
        return dict(mode='avatar', rtc=rtc, bounds=config['bounds'], microphone_consent=True)
    return dict(mode='edit', rtc=rtc, camera=config['camera'], render_uid=config['render_uid'], bounds=config['bounds'])


def run(config, stop, send):
    import cv2
    import numpy as np
    # Never pass a provider key, reference or prompt to the media renderer.
    msg = _media_config(config)
    payload = json.dumps(msg, ensure_ascii=False).encode('utf-8') + b'\n'
    if len(payload) > 65536:
        raise FrameError(-10)
    if stop.is_set():
        return
    work = Path.cwd()
    windir = Path(os.environ['SystemRoot'])
    env = {k: os.environ[k] for k in ('SystemRoot', 'WINDIR', 'USERPROFILE', 'ProgramData',
                                     'COMSPEC', 'SystemDrive', 'ProgramFiles') if k in os.environ}
    env.update(LOCALAPPDATA=str(work), APPDATA=str(work), TMP=str(work), TEMP=str(work),
               PATH=os.pathsep.join(map(str, (windir / 'System32', windir))))
    channel = _Channel()
    proc = None
    try:
        proc = subprocess.Popen([*command(), '--media-pipe=' + channel.name], cwd=work, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        channel.connect(proc, stop, payload)
        while not stop.is_set():
            if not channel.available():
                if proc.poll() is not None:
                    raise FrameError(-10)
                send(None)
                continue
            data, w, h = _read_frame(channel)
            planar = np.frombuffer(data, dtype=np.uint8).reshape(h * 3 // 2, w)
            send(cv2.cvtColor(planar, cv2.COLOR_YUV2RGB_I420))
    except OSError:
        raise FrameError(-10) from None
    finally:
        channel.close()
        if proc:
            try:
                proc.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1)
