"""One isolated x64 RTC SDK per task. No cloud traffic in probe mode."""

import base64
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time

from . import vidu_media, vidu_session, vidu_web, xmax_media, xmax_session
from .modes import DEFAULT_AVATAR_VOICE, compose_prompt, uses_camera, valid_avatar_voice, valid_mode
from .role_media_output import FrameError, Preview, RoleMediaOutput


_ROOT = Path(__file__).resolve().parents[1]
_PYTHON = _ROOT / "runtime" / "python.exe"
_PROVIDERS = {"vidu": vidu_media, "xmax": xmax_media}
_LABELS = {"vidu": "Vidu S3", "xmax": xmax_media.LABEL}
_SIZES = {"720p": (1280, 720), "1080p": (1920, 1080)}
_MAX_IMAGE = 10 * 1024 * 1024
_MAX_CONFIG = 65536
_STALL = 8.0
log = logging.getLogger("rolechange")


class SessionError(RuntimeError):
    """All messages are fixed locally. No raw provider errors are propagated."""

    def __init__(self, message, *, unconfirmed=False, check=None, creation_unconfirmed=False):
        super().__init__(message)
        self.unconfirmed = unconfirmed
        self.check = check
        self.creation_unconfirmed = creation_unconfirmed


def _path(provider):
    if provider not in _PROVIDERS:
        raise SessionError("不支持所选角色替换引擎。")
    return _ROOT / "modules" / (provider + "-rtc") / "runtime"


def _work():
    default = Path(os.getenv("LOCALAPPDATA") or _ROOT / "build") / "RoleChange"
    work = Path(os.getenv("ROLECHANGE_DATA_DIR") or default) / "rtc"
    work.mkdir(exist_ok=True, parents=True)
    return tempfile.TemporaryDirectory(dir=work, prefix="job-", ignore_cleanup_errors=True)


def _command(provider, mode, work):
    # No inherited PATH, user Python, proxy, service secrets, or arbitrary SDK switches.
    windir = Path(os.environ["SystemRoot"])
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "USERPROFILE", "ProgramData",
                                    "APPDATA", "LOCALAPPDATA", "COMSPEC", "SystemDrive") if k in os.environ}
    env["PATH"] = os.pathsep.join(map(str, (_path(provider), _PYTHON.parent, windir / "System32", windir)))
    env["TMP"] = env["TEMP"] = work
    return dict(args=[str(_PYTHON), "-B", "-u", "-m", "server.rtc_worker", mode, provider],
                env=env, cwd=work, creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _require_files(provider):
    path = _path(provider)
    name = _LABELS[provider]
    if os.name != "nt" or not _PYTHON.is_file() or not all((path / f).is_file() for f in _PROVIDERS[provider].DLLS):
        raise SessionError(f"本机缺少 {name} 视频组件，请安装对应 SDK。")
    if provider == "vidu" and not vidu_web.check_files(path):
        raise SessionError("Vidu 编辑组件缺失或校验失败，请重新准备视频组件。")


def probe(provider, *, audio=False):
    """Isolated ABI check. Only confirmed Avatar starts request a read-only endpoint check."""
    if audio and provider != "vidu":
        raise SessionError("该引擎不支持数字人通话。")
    _require_files(provider)
    try:
        with _work() as work:
            mode = "--probe-audio" if audio else "--probe"
            result = subprocess.run(**_command(provider, mode, work), stdin=subprocess.DEVNULL, timeout=12)
            if result.returncode == 0 and result.stdout.strip() == b"ready":
                return
            if audio and result.returncode == 1:
                with suppress(ValueError, AttributeError):
                    code = json.loads(result.stdout).get("code")
                    if type(code) is int and code in (-11, -12, -13):
                        raise SessionError(vidu_media.message(code, 0))
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise SessionError(f"{_LABELS[provider]} 视频组件无法加载，请检查 SDK 与运行环境。")


class VideoSession:
    """The task thread owns start/check/close. Readers only access preview and size."""

    def __init__(self, provider, *, camera_id, camera_name, output_name, credentials, prompt, reference, resolution,
                 xmax_model=xmax_media.MODEL, xmax_adaptive=True, xmax_uplink=1, xmax_downlink=1,
                 mode="edit", microphone_consent=False, greeting="", prompt_mode="supplement",
                 on_avatar_created=None, voice=None):
        _path(provider)
        self._provider = provider
        self._mode = mode
        avatar = mode == "avatar"
        camera = uses_camera(mode)
        if not valid_mode(mode, provider) or microphone_consent is not avatar:
            raise SessionError("模式、服务商或麦克风授权不匹配。")
        if avatar and voice is None:
            voice = DEFAULT_AVATAR_VOICE
        if voice is not None and (not avatar or not valid_avatar_voice(voice)):
            raise SessionError("请检查 Vidu 实时互动音色。")
        self._adapter = _PROVIDERS[provider]
        if resolution not in _SIZES:
            raise SessionError("所选引擎不支持此输出分辨率。")
        if provider == "xmax" and not xmax_media.valid_options(xmax_model, xmax_adaptive, xmax_uplink, xmax_downlink):
            raise SessionError("请检查 Xmax 模型与画质设置。")
        if not isinstance(reference, bytes) or not 0 < len(reference) <= _MAX_IMAGE:
            raise SessionError("处理后的角色参考图必须在 10 MB 以内。")
        key = credentials["api_key"]
        if (credentials["region"] not in ("cn", "global") or
                not key.startswith("vda_" if provider == "vidu" else "uk-")):
            raise SessionError("引擎配置与所选服务商不匹配。")
        if ((not camera and (camera_id or camera_name)) or (camera and (not camera_id or not camera_name))
                or not output_name or camera_name == output_name or len(prompt) > 1800
                or prompt_mode not in ("supplement", "full")
                or len(greeting) > 200 or (not avatar and greeting)
                or "\0" in camera_id + camera_name + output_name + key + prompt + greeting):
            raise SessionError("请检查所选设备及输入内容。")
        self._credentials = dict(credentials)
        self._reference = reference
        self._resolution = resolution
        self._prompt = compose_prompt(mode, prompt, self._adapter.ROLE_PROMPT,
                                      provider=provider, prompt_mode=prompt_mode)
        self._avatar_options = {"greeting": greeting, "voice": voice} if avatar else {}
        self._on_avatar_created = on_avatar_created
        self._devices = dict(mode=mode, microphone_consent=microphone_consent,
                             camera_id=camera_id, camera=camera_name, output=output_name)
        self._check = None
        self._region = credentials["region"]
        if provider == "xmax":
            self._devices.update(xmax_model=xmax_model, xmax_adaptive=xmax_adaptive,
                                 xmax_uplink=xmax_uplink, xmax_downlink=xmax_downlink)
            self._key_tag = xmax_session.key_tag(key)
        else:
            self._key_tag = vidu_session.key_tag(key)
        self._proc = self._reader = self._work = self._preview = None
        self._lock = threading.Lock()
        self._client = self._control = None
        self._live_id = None
        self._vidu_remote_end = False
        self._uncertain = self._closed = self._started = False
        self._failure = None
        self._frames = 0
        self._stage = 0 if provider == "xmax" else xmax_media.READY
        self._progress = -1
        self._last_progress = 0.0
        self.size = (0, 0)

    def start(self, stop):
        if self._started or self._closed:
            raise SessionError("当前任务不能重复启动。")
        self._started = True
        try:
            if stop.is_set():
                return
            # Tasks performs the isolated ABI probe before camera preflight.
            _require_files(self._provider)
            self._work = _work()
            self._preview = Preview()
            info = dict(**self._devices, preview=self._preview.name)
            if self._provider == "vidu":
                session = self._open_vidu(stop)
                if not session or stop.is_set():
                    return
                info.update(rtc=session.rtc, render_uid=session.render_uid, bounds=_SIZES[session.resolution])
                image = b""
            else:
                info.update(**self._credentials, prompt=self._prompt, bounds=_SIZES[self._resolution])
                image = self._reference
            metadata = json.dumps(dict(**info, image_length=len(image)), ensure_ascii=False).encode("utf-8")
            if stop.is_set():
                return
            if len(metadata) + 1 >= _MAX_CONFIG:
                raise SessionError("视频任务参数过长。")
            self._proc = subprocess.Popen(**_command(self._provider, "--worker", self._work.name),
                                          stdin=subprocess.PIPE)
            self._reader = threading.Thread(target=self._read_status, name="rtc-status", daemon=True)
            self._reader.start()
            if self._provider == "xmax":
                self._uncertain = True
            self._proc.stdin.write(metadata + b"\n")
            self._proc.stdin.write(image)
            self._proc.stdin.flush()
        except SessionError:
            raise
        except Exception:
            raise SessionError("无法启动视频任务，请检查组件和网络。",
                               unconfirmed=self._uncertain and not self._live_id) from None
        finally:
            self._credentials = self._reference = self._prompt = self._avatar_options = None

    def _open_vidu(self, stop):
        from .vidu_api import ViduClient, ViduError

        if self._mode == "avatar":
            from .vidu_avatar import ViduAvatarClient
            self._client = ViduAvatarClient(self._credentials)
        else:
            self._client = ViduClient(self._credentials)
        reference = "data:image/png;base64," + base64.b64encode(self._reference).decode("ascii")
        if stop.is_set():
            return None
        self._uncertain = True
        try:
            session = self._client.create(self._prompt, images=[reference], resolution=self._resolution,
                                          **self._avatar_options)
            self._live_id = session.live_id
            if self._mode == "avatar" and self._on_avatar_created and not stop.is_set():
                self._on_avatar_created()
            self._control = self._client.connect(session, should_stop=stop.is_set)
            return session
        except ViduError as exc:
            self._live_id = self._live_id or exc.live_id
            if exc.code == "cancelled":
                return None
            if not self._live_id and exc.code not in ("create_unconfirmed", "rtc_unavailable"):
                self._uncertain = False
            raise self._vidu_error(exc) from None

    def _vidu_error(self, exc):
        # Both the initial handshake and later polling can see a remote hangup.
        # Never replace a specific audit error or an Avatar message.
        self._vidu_remote_end = self._mode == "edit" and exc.code in ("remote_ended", "control_lost")
        return SessionError(str(exc), unconfirmed=self._uncertain and not self._live_id,
                            creation_unconfirmed=exc.code == "create_unconfirmed")

    def startup(self):
        with self._lock:
            return self._stage, self._progress

    def _on_stage(self, stage, progress):
        # Called under _lock. Late / repeated reports cannot restart a deadline.
        if type(stage) is not int or not self._stage <= stage <= xmax_media.READY or not stage:
            return
        if stage != self._stage:
            self._stage, self._progress = stage, -1
            log.info("xmax stage=%d", stage)
        if stage == 4 and type(progress) is int and self._progress < progress <= 100:
            if progress // 25 > self._progress // 25:
                log.info("xmax upload progress=%d", progress)
            self._progress = progress
        elif stage == 5:
            self._progress = 100

    def _read_status(self):
        for raw in iter(lambda: self._proc.stdout.readline(1024), b""):
            try:
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    continue
                event = msg.get("event")
                code = msg.get("code")
                with self._lock:
                    if event == "stage" and self._provider == "xmax":
                        self._on_stage(msg.get("stage"), msg.get("percent"))
                    elif event == "frames":
                        count = msg["count"]
                        size = tuple(msg["size"])
                        if (type(count) is int and count > self._frames and
                                (size in _SIZES.values() or size[::-1] in _SIZES.values())):
                            self._frames, self.size = count, size
                            self._last_progress = time.monotonic()
                    elif event == "error" and type(code) is int:
                        sdk_code = msg.get("sdk_code")
                        if type(sdk_code) is not int or not -65535 <= sdk_code <= 65535:
                            sdk_code = 0
                        if self._provider == "xmax":
                            http = msg.get("http")
                            if type(http) is not int or not 400 <= http <= 599:
                                http = 0
                            code = code if -14 <= code <= -1 else -10
                            log.warning("xmax failure stage=%d bridge=%d sdk=%d http=%d",
                                        self._stage, code, sdk_code, http)
                            self._failure = self._adapter.message(code, sdk_code, stage=self._stage, http=http)
                        else:
                            self._failure = self._adapter.message(code, sdk_code)
                    elif event == "release" and self._provider == "xmax" and type(code) is int:
                        uid = msg.get("uid")
                        self._uncertain = code != 0 or self._stage >= xmax_media.READY
                        if self._uncertain and xmax_session.valid_id(uid):
                            self._check = xmax_session.SessionCheck(uid, self._region, self._key_tag)
                        log.info("xmax released stage=%d needs_check=%s", self._stage, self._uncertain)
            except (ValueError, TypeError, KeyError):
                continue

    def check(self):
        if self._control:
            from .vidu_api import ViduError
            try:
                self._control.poll(timeout=0.0)
            except ViduError as exc:
                raise self._vidu_error(exc) from None
        ended = self._proc is None or self._proc.poll() is not None
        if ended and self._reader:
            self._reader.join(timeout=0.2)
        with self._lock:
            if self._failure:
                raise SessionError(self._failure)
            if ended:
                raise SessionError("视频进程意外结束，请检查视频组件。")
            if self._frames and time.monotonic() - self._last_progress > _STALL + 1:
                raise SessionError("视频输出超时，请检查设备和网络。")
            return self._frames

    def preview(self):
        with self._lock:
            if self._frames and self._preview is not None and not self._closed:
                return self._preview.read()
        return None

    def close(self):
        terminal_message = ""
        if not self._closed:
            self._closed = True
            self._credentials = self._reference = self._prompt = self._avatar_options = None
            # Begin microphone teardown immediately, even if the control
            # server takes time to accept the hangup or acknowledge closure.
            if self._mode == "avatar" and self._proc is not None:
                with suppress(OSError):
                    self._proc.stdin.close()
            if self._control is not None:
                with suppress(Exception):
                    self._control.hangup()
            try:
                self._close_worker()
            finally:
                if self._control is not None:
                    with suppress(Exception):
                        self._control.close()
                if self._live_id:
                    with suppress(Exception):
                        usage = self._client.wait_ended(self._live_id, timeout=6)
                        self._uncertain = not usage or usage.get("status") != "ended"
                        if not self._uncertain and self._mode == "edit":
                            from .vidu_api import editing_end_message
                            terminal_message = editing_end_message(usage)
                    if self._uncertain:
                        check = vidu_session.SessionCheck(self._live_id, self._region, self._mode, self._key_tag)
                        if check.valid():
                            self._check = check
                self._client = self._control = self._live_id = None
                with self._lock:
                    if self._preview:
                        self._preview.close()
                        self._preview = None
                if self._work:
                    with suppress(OSError):
                        self._work.cleanup()
        if self._uncertain:
            name = _LABELS[self._provider]
            raise SessionError(f"{name} 云端会话结束待确认，请在服务商控制台核对。",
                               unconfirmed=True, check=self._check)
        if self._vidu_remote_end and terminal_message:
            return terminal_message

    def _close_worker(self):
        proc = self._proc
        if proc is None:
            return
        with suppress(OSError):
            proc.stdin.close()
        try:
            proc.wait(timeout=18 if self._provider == "xmax" else 5)
        except subprocess.TimeoutExpired:
            # This exact handle belongs to this session, never look up by name or pid.
            proc.kill()
            proc.wait(timeout=3)
        if self._reader is not None:
            self._reader.join(timeout=2)
        proc.stdout.close()
        self._proc = None


def _read_input(source, provider):
    raw = source.readline(_MAX_CONFIG)
    if not raw.endswith(b"\n"):
        raise ValueError()
    cfg = json.loads(raw)
    n = cfg["image_length"]
    if type(n) is not int or not (0 < n <= _MAX_IMAGE if provider == "xmax" else n == 0):
        raise ValueError()
    image = source.read(n)
    if len(image) != n or tuple(cfg["bounds"]) not in _SIZES.values():
        raise ValueError()
    mode = cfg.get("mode", "edit")
    avatar = mode == "avatar"
    if not valid_mode(mode, provider) or cfg.get("microphone_consent", False) is not avatar:
        raise ValueError()
    allowed = {"mode", "microphone_consent", "camera", "camera_id", "output", "preview", "bounds", "image_length"}
    fields = ["output", "preview"]
    if avatar:
        if any(cfg.get(k) not in ("", None) for k in ("camera_id", "camera", "render_uid")):
            raise ValueError()
    else:
        fields.extend(("camera_id", "camera"))
    if provider == "xmax":
        options = ("xmax_model", "xmax_adaptive", "xmax_uplink", "xmax_downlink")
        allowed.update(("api_key", "region", "prompt", *options))
        fields.extend(("api_key", "prompt"))
        if not xmax_media.valid_options(*(cfg.get(k) for k in options)):
            raise ValueError()
    else:
        allowed.update(("rtc", "render_uid"))
    if cfg.keys() - allowed or any(not isinstance(cfg.get(k), str) or not cfg[k].strip() or "\0" in cfg[k]
                                  for k in fields):
        raise ValueError()
    return cfg, image


class _WorkerStop(threading.Event):
    """Observe the parent's private pipe without a pending Windows stdin read."""

    def __init__(self, source):
        import msvcrt
        super().__init__()
        self._handle = msvcrt.get_osfhandle(source.fileno())

    def is_set(self):
        # A blocking read on another thread can stall NumPy's native import
        # until the parent closes stdin. Only poll at cancellation checkpoints.
        import _winapi
        if not super().is_set():
            try:
                available, _ = _winapi.PeekNamedPipe(self._handle, 0)
                if not available:
                    return False
            except OSError:
                pass  # Broken pipe or parent exit is a stop request.
            self.set()
        return True


def _send_frames(output, stop, report):
    count, last_frame, last_report = 0, 0.0, 0.0

    def send(rgb):
        nonlocal count, last_frame, last_report
        if rgb is None:
            if count and time.monotonic() - last_frame > _STALL:
                raise FrameError(-9)
            stop.wait(0.01)
            return
        if stop.is_set():
            return
        output.send(rgb)
        count += 1
        last_frame = time.monotonic()
        if count == 1 or last_frame - last_report >= 0.25:
            report("frames", count=count, size=output.size)
            last_report = last_frame

    return send


def _child(provider, mode, pipe):
    write_lock = threading.Lock()

    def report(event, **values):
        with write_lock:
            pipe.write(json.dumps(dict(event=event, **values)).encode("ascii") + b"\n")
            pipe.flush()

    generation_possible = False
    try:
        adapter = _PROVIDERS[provider]
        path = _path(provider)
        if mode == "--worker":
            config, image = _read_input(sys.stdin.buffer, provider)
            stop = _WorkerStop(sys.stdin.buffer)
        with os.add_dll_directory(str(path)):
            import cv2
            import numpy
            import pyvirtualcam
            if "unitycapture" not in pyvirtualcam.camera.BACKENDS:
                raise FrameError(-8)
            web_media = mode == "--worker" and provider == "vidu"
            native = None if web_media else adapter.load(path)
            if mode in ("--probe", "--probe-audio"):
                if mode == "--probe-audio":
                    if provider != "vidu":
                        raise FrameError(-10)
                    vidu_media.probe_audio(native)
                pipe.write(b"ready\n")
                return 0
            preview = Preview(config["preview"])
            output = RoleMediaOutput(tuple(config["bounds"]), config["output"], preview)
            try:
                # The cloud handshake can take several seconds. Fail if an
                # identically named replacement was connected in the meantime.
                from .devices import require_camera, DeviceError
                if uses_camera(config.get("mode", "edit")) and not stop.is_set():
                    try:
                        if require_camera(config["camera_id"]) != config["camera"]:
                            raise FrameError(-2)
                    except DeviceError:
                        raise FrameError(-2) from None
                if not stop.is_set():
                    generation_possible = True
                    send = _send_frames(output, stop, report)
                    if web_media:
                        vidu_web.run(config, stop, send)
                    else:
                        adapter.run(native, config, image, stop, send, report)
            finally:
                try:
                    output.close()
                finally:
                    preview.close()
            return 0
    except FrameError as exc:
        report("error", code=exc.code, sdk_code=exc.sdk_code)
    except Exception:
        report("error", code=-10)
    finally:
        if provider == "xmax" and mode == "--worker" and not generation_possible:
            report("release", code=0)
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("--worker", "--probe", "--probe-audio") or sys.argv[2] not in _PROVIDERS:
        raise SystemExit(2)
    # Isolate any native stdout writes from the status channel.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as status_pipe, open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
        raise SystemExit(_child(sys.argv[2], sys.argv[1], status_pipe))
