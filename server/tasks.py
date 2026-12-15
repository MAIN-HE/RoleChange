"""Single-task state machine. All SDK activity is downstream of explicit consent."""
import logging
import threading
import time

from . import devices, rtc_worker, vidu_session, xmax_media, xmax_session
from .library import Settings, PublicError
from .modes import uses_camera, valid_mode
from .role_provider_config import ConfigError

log = logging.getLogger("rolechange")
ACTIVE = frozenset({"starting", "waiting", "running", "stopping"})
LABELS = {"vidu": "Vidu S3", "xmax": xmax_media.LABEL}
_NO_VIDU_ID = "没有可用的会话编号，无法自动核实。"


def pending_message(provider, cloud_state="unknown", *, can_recheck=False):
    name = "Xmax" if provider == "xmax" else LABELS[provider]
    if cloud_state == "active":
        return f"上次查询时 {name} 会话仍在运行，请先在服务商控制台结束这次会话，再重新查询。"
    if provider == "vidu":
        action = "可重新查询，或到服务商控制台核实。" if can_recheck else _NO_VIDU_ID + "请到服务商控制台核实。"
        return f"{name} 云端会话结束待确认。{action}"
    return f"{name} 云端会话是否已结束仍待确认。请到服务商控制台核实，避免重复计费。"


def empty_status(settings):
    return dict(state="idle", error="", uncertain=False, provider=settings.provider, mode=settings.mode,
                xmax_model=settings.xmax_model, can_recheck=False, cloud_state="",
                camera=settings.camera_name if uses_camera(settings.mode) else "",
                output=settings.output,
                stage="", stage_elapsed=0, progress=-1,
                frames=0, fps=0.0, elapsed=0, width=0, height=0)


class StartupClock:
    """Keep upload and RTC preparation outside the first output frame budget."""

    def __init__(self, provider, first_frame_timeout):
        self.provider = provider
        self.first_frame_timeout = first_frame_timeout
        self.phase = self.percent = -1
        self.entered = self.changed = 0.0

    def observe(self, now, phase, percent):
        if phase != self.phase:
            self.phase = phase
            self.entered = self.changed = now
            self.percent = -1
        if percent > self.percent:
            self.changed = now
            self.percent = percent
        elapsed = now - self.entered
        if phase == xmax_media.READY:
            if elapsed >= self.first_frame_timeout:
                log.warning("first frame timeout provider=%s", self.provider)
                raise PublicError(f"{LABELS[self.provider]} 等待云端视频首帧超时。")
            return dict(state="waiting", stage="", progress=-1, stage_elapsed=int(elapsed))
        if (elapsed >= xmax_media.STAGE_LIMITS[phase] or
                (phase == 4 and now - self.changed >= xmax_media.UPLOAD_STALL)):
            log.warning("xmax startup timeout stage=%d percent=%d seconds=%d", phase, self.percent, elapsed)
            raise PublicError(xmax_media.TIMEOUTS[phase])
        return dict(state="starting", stage=xmax_media.STAGES[phase], progress=self.percent,
                    stage_elapsed=int(elapsed))


class Tasks:
    def __init__(self, library, configs, *, timeout=45.0):
        self.library, self.configs = library, configs
        self._lock = threading.RLock()
        self._shutdown = False
        self._thread = None
        self._cancel = threading.Event()
        self._video = None
        self._check = None
        self._checking = False
        self._since = None
        self._timeout = timeout
        self._state = empty_status(library.settings())
        provider = library.get("pending")
        if provider:
            if not valid_mode(self._state["mode"], provider):
                self._state["mode"] = "edit"
            self._state.update(state="error", provider=provider, uncertain=True, cloud_state="unknown",
                               error=pending_message(provider))

    def status(self):
        with self._lock:
            state = self._state.copy()
            if self._since is not None:
                state["elapsed"] = int(time.monotonic() - self._since)
            return state

    def preview(self):
        with self._lock:
            video = self._video if self._state["state"] == "running" else None
            if video is not None:
                return video.preview()

    def ready(self):
        if self._shutdown:
            raise PublicError("程序正在退出。")
        if self._state["state"] in ACTIVE:
            raise PublicError("当前任务尚未结束。")

    def save(self, options):
        with self._lock:
            current = self.library.settings()
            if isinstance(options, bool):
                options = current.model_copy(update={"preview": options})
            if options.model_dump(exclude={"preview"}) != current.model_dump(exclude={"preview"}):
                self.ready()
            self.library.put("settings", options.model_dump())
            if self._state["state"] == "idle":
                self._state = empty_status(options)
            return options

    def remove(self, digest):
        with self._lock:
            if self._state["state"] in ACTIVE and self.library.settings().image_id == digest:
                raise PublicError("当前任务正在使用这张参考图。")
            self.library.remove(digest)

    def start(self, options: Settings, *, microphone_consent=False):
        with self._lock:
            self.ready()
            if self._state["uncertain"] or self.library.get("pending"):
                raise PublicError("请先在服务商控制台确认上次会话已结束。")
            if not valid_mode(options.mode, options.provider):
                raise PublicError("请检查工作模式与引擎。")
            if microphone_consent is not (options.mode == "avatar"):
                raise PublicError("请确认本次数字人通话的麦克风权限。")
            if uses_camera(options.mode) and (not options.camera or not options.camera_name):
                raise PublicError("请选择物理摄像头。")
            if not options.output:
                raise PublicError("请安装并选择虚拟摄像头。")
            if not options.image_id:
                raise PublicError("请选择角色参考图。")
            options = self.save(options)
            self._cancel.clear()
            self._state = empty_status(options)
            self._state.update(state="starting", stage="正在检查视频组件与所选设备")
            self._thread = threading.Thread(target=self._run, args=(options, microphone_consent), daemon=True,
                                            name="rolechange-task")
            self._thread.start()
            return self.status()

    def stop(self):
        with self._lock:
            if self._state["state"] in ACTIVE:
                self._cancel.set()
                self._state.update(state="stopping", stage="")
            return self.status()

    def acknowledge(self):
        with self._lock:
            self.ready()
            if self._checking:
                raise PublicError("正在查询云端会话，请稍候。")
            if self._state["uncertain"]:
                self.library.put("pending", None)
                self._check = None
                self._state.update(state="stopped", uncertain=False, error="", can_recheck=False, cloud_state="")
                log.info("closure acknowledged by user")
            return self.status()

    def _query_session(self, provider, check):
        try:
            result = check.query(self.configs[provider].resolve_credentials())
        except Exception:
            result = "unknown"
        log.info("%s session check state=%s", provider, result)
        return result

    def recheck(self):
        with self._lock:
            self.ready()
            provider = self._state["provider"]
            check = self._check
            matches = ((provider == "xmax" and isinstance(check, xmax_session.SessionCheck)) or
                       (provider == "vidu" and isinstance(check, vidu_session.SessionCheck)
                        and check.mode == self._state["mode"] and check.valid()))
            if (not self._state["uncertain"] or not matches or
                    self.library.get("pending") != provider or self._checking):
                raise PublicError("没有可重新查询的会话，或查询正在进行中。")
            self._checking = True
        try:
            result = self._query_session(provider, check)
            with self._lock:
                if self._check is not check or self.library.get("pending") != provider:
                    raise PublicError("待核对的会话已变更。")
                if result == "closed" or (provider == "xmax" and result in xmax_session.ENDED):
                    self.library.put("pending", None)
                    self._check = None
                    self._state.update(state="stopped", uncertain=False, can_recheck=False, error="")
                else:
                    self._state["error"] = pending_message(provider, result, can_recheck=True)
                self._state["cloud_state"] = result
                return self.status()
        finally:
            with self._lock:
                self._checking = False

    def shutdown(self):
        with self._lock:
            self._shutdown = True
            self.stop()
            thread = self._thread
            # Avatar creation can still return a live ID after Stop. Allow the
            # same task to hang up and verify it before the desktop exits.
            avatar = self._state["provider"] == "vidu" and self._state["mode"] == "avatar"
        if thread:
            thread.join(90 if avatar else 50)
        return self.status()["uncertain"] or bool(thread and thread.is_alive())

    def _monitor(self, video, camera, name):
        clock = StartupClock(self._state["provider"], self._timeout)
        last = changed = time.monotonic()
        count = previous = 0
        next_check = last + 2
        while not self._cancel.wait(0.08):
            frames = video.check()
            now = time.monotonic()
            if camera and now >= next_check:
                if devices.require_camera(camera) != name:
                    raise PublicError("所选摄像头已断开，请重新选择。")
                next_check = now + 2
            if frames == 0:
                # Xmax start() only writes the private pipe. The SDK still has
                # to prepare a source, upload, pass moderation, then join RTC.
                update = clock.observe(now, *video.startup())
                with self._lock:
                    if self._cancel.is_set():
                        return
                    self._state.update(update)
                continue
            if count != frames:
                changed, count = now, frames
            with self._lock:
                if self._cancel.is_set():
                    return
                if now - changed > 8:
                    raise PublicError("视频输出中断，请检查设备和网络。")
                if self._since is None:
                    self._since = last = now
                    previous = frames
                    log.info("first output frame")
                w, h = video.size
                self._state.update(state="running", frames=frames, width=w, height=h,
                                   stage="", stage_elapsed=0, progress=-1)
                if now - last >= 1:
                    self._state["fps"] = round((frames - previous) / (now - last), 1)
                    last, previous = now, frames

    def _avatar_created(self):
        with self._lock:
            if not self._cancel.is_set() and self._state["state"] == "starting":
                self._state["stage"] = "正在连接数字人"

    def _run(self, options, microphone_consent):
        provider = options.provider
        avatar = options.mode == "avatar"
        needs_camera = uses_camera(options.mode)
        camera = options.camera if needs_camera else ""
        name = options.camera_name if needs_camera else ""
        video = None
        guarded = uncertain = creation_unconfirmed = False
        error = ""
        try:
            log.info("preflight %s mode=%s", provider, options.mode)
            if provider == "xmax":
                log.info("xmax model=%s sdk=%s adaptive=%s local=%s", options.xmax_model,
                         xmax_media.SDK_VERSION, options.xmax_adaptive, options.resolution)
            credentials = self.configs[provider].resolve_credentials()
            if not credentials:
                raise PublicError(f"请先配置 {LABELS[provider]} API Key。")
            reference = self.library.reference(options.image_id, provider)
            output = devices.require_output(options.output)
            if output != options.output or (needs_camera and devices.require_camera(camera) != name):
                raise PublicError("所选设备已变更，请刷新后重新选择。")
            if self._cancel.is_set():
                return
            if avatar:
                rtc_worker.probe(provider, audio=True)
            else:
                rtc_worker.probe(provider)
            if self._cancel.is_set():
                return
            if needs_camera and devices.preflight_camera(camera) != name:
                raise PublicError("所选摄像头已变更。")
            if self._cancel.is_set():
                return
            video = rtc_worker.VideoSession(provider, camera_id=camera, camera_name=name, output_name=output,
                        credentials=credentials, prompt=options.prompt, prompt_mode=options.prompt_mode,
                        mode=options.mode, microphone_consent=microphone_consent,
                        on_avatar_created=self._avatar_created if avatar else None,
                        greeting=options.avatar_greeting.strip() if avatar else "",
                        reference=reference, resolution=options.resolution,
                        xmax_model=options.xmax_model, xmax_adaptive=options.xmax_adaptive,
                        xmax_uplink=options.xmax_uplink, xmax_downlink=options.xmax_downlink,
                        **({"voice": options.avatar_voice} if avatar else {}))
            del credentials, reference
            with self._lock:
                if self._cancel.is_set():
                    return
                # Commit BEFORE any call that might create a billable session.
                self.library.put("pending", provider)
                guarded = True
                self._video = video
                self._state["stage"] = ("正在创建数字人会话" if avatar else
                                        "正在启动 Xmax 视频进程" if provider == "xmax" else "正在连接 Vidu S3")
            video.start(self._cancel)
            self._monitor(video, camera, name)
        except (PublicError, ConfigError, devices.DeviceError, rtc_worker.SessionError) as exc:
            if not self._cancel.is_set():
                error = str(exc)
                creation_unconfirmed = isinstance(exc, rtc_worker.SessionError) and exc.creation_unconfirmed
            uncertain = bool(getattr(exc, "unconfirmed", False))
        except Exception:
            uncertain = guarded
            error = "本次会话失败，请检查网络、设备和本地视频组件。"
        finally:
            with self._lock:
                self._state.update(state="stopping", stage="", stage_elapsed=0, progress=-1)
                self._video = None
            check = None
            cloud_state = ""
            if video is not None:
                try:
                    terminal_message = video.close()
                    if error and isinstance(terminal_message, str) and terminal_message:
                        error = terminal_message
                except rtc_worker.SessionError as exc:
                    if provider == "xmax" and exc.unconfirmed and isinstance(exc.check, xmax_session.SessionCheck):
                        check = exc.check
                        with self._lock:
                            self._state.update(stage="正在核对 Xmax 云端会话")
                        cloud_state = self._query_session(provider, check)
                        uncertain = cloud_state not in xmax_session.ENDED
                    elif exc.unconfirmed:
                        uncertain = True
                        # Vidu already waited for this exact ID during close.
                        # Keep only an in-memory handle for an explicit recheck.
                        if (provider == "vidu" and isinstance(exc.check, vidu_session.SessionCheck)
                                and exc.check.mode == options.mode and exc.check.valid()):
                            check = exc.check
                    elif not uncertain:
                        error = str(exc)
                except Exception:
                    uncertain = guarded
            with self._lock:
                if guarded and not uncertain:
                    try:
                        self.library.put("pending", None)
                    except Exception:
                        uncertain = True
                if uncertain:
                    cloud_state = cloud_state or "unknown"
                    if provider == "vidu" and creation_unconfirmed and error:
                        if check is None:
                            error += " " + _NO_VIDU_ID
                    else:
                        error = (error + " " + pending_message(provider, cloud_state, can_recheck=check is not None)).strip()
                self._check = check if uncertain else None
                elapsed = self.status()["elapsed"]
                self._since = None
                self._state.update(state="error" if error else "stopped", fps=0, elapsed=elapsed,
                                   uncertain=uncertain, error=error, stage="", cloud_state=cloud_state,
                                   can_recheck=self._check is not None)
                log.info("task finished provider=%s state=%s pending=%s", provider, self._state["state"], uncertain)
