"""Isolated Vidu S3 ARTC media plane for silent Editing or voice Avatar."""

import ctypes as c
import time

from .role_media_output import FrameError


DLLS = ("rolechange_vidu_artc.dll", "AliRTCSdk.dll", "alivcffmpeg.dll", "alivcx265.dll", "PluginAAC.dll", "x264.dll")
ROLE_PROMPT = "将画面中的主要人物替换成 <Image1> 中的角色，尽量保留原人物的动作、表情、取景和背景。"
_ERRORS = {
    -1: "无法初始化 Vidu 的阿里云 RTC 组件。",
    -2: "Vidu 找不到唯一匹配的物理摄像头，请重新选择设备。",
    -3: "Vidu 无法使用所选物理摄像头，请检查设备连接、权限及占用情况。",
    -4: "无法配置 Vidu 的实时视频收发。",
    -5: "Vidu 实时会话入会失败。",
    -6: "无法订阅 Vidu 远端媒体。",
    -7: "Vidu 实时连接已中断。",
    -8: "无法写入所选虚拟摄像头，请检查安装及占用情况。",
    -9: "Vidu 返回的画面已中断。",
    -10: "Vidu 视频组件启动失败，或返回了不完整的 RTC 凭证。",
    -11: "默认麦克风不可用或已变更，请检查设备连接、占用和 Windows 麦克风权限。",
    -12: "默认播放设备不可用或已变更，请检查扬声器或耳机。",
    -13: "无法确认默认录音和播放设备，请检查 Windows 声音设置。",
    -14: "数字人语音对话需要单独授权麦克风，且不能同时启用摄像头。",
    -15: "数字人会话中存在多个同类媒体源，已停止接收。",
}


def message(code, sdk_code):
    detail = _ERRORS.get(code, "Vidu 视频任务意外结束。")
    return detail + (f" RTC 错误码 {sdk_code}。" if sdk_code else "")


def load(path):
    dll = c.CDLL(str(path / DLLS[0]))
    ptr = c.POINTER(c.c_int)
    dll.rcvidu_rtc_version.restype = c.c_char_p
    dll.rcvidu_rtc_start.argtypes = [c.c_char_p] * 5 + [c.c_int, c.c_int, ptr]
    dll.rcvidu_audio_probe.argtypes = []
    dll.rcvidu_audio_probe.restype = c.c_int
    dll.rcvidu_avatar_start.argtypes = [c.c_char_p] * 3 + [c.c_int, ptr]
    dll.rcvidu_avatar_start.restype = c.c_int
    dll.rcvidu_rtc_poll.argtypes = [ptr]
    dll.rcvidu_rtc_frame.argtypes = [c.c_void_p, c.c_int, ptr, ptr, ptr]
    dll.rcvidu_rtc_close.restype = None
    if not dll.rcvidu_rtc_version():
        raise FrameError(-1)
    return dll


def probe_audio(sdk):
    """Read-only Windows endpoint check. Never open capture or playback here."""
    result = sdk.rcvidu_audio_probe()
    if result:
        raise FrameError(result if result in (-11, -12) else -13)


def _credentials(config):
    mode = config.get("mode", "edit")
    if mode not in ("edit", "avatar"):
        raise FrameError(-10)
    avatar = mode == "avatar"
    if config.get("microphone_consent", False) is not avatar:
        raise FrameError(-14)
    if avatar and any(config.get(k) not in ("", None) for k in ("camera", "camera_id", "render_uid")):
        raise FrameError(-14)
    rtc = config.get("rtc")
    if not isinstance(rtc, dict) or rtc.get("provider") != "artc":
        raise FrameError(-10)
    try:
        expires = int(rtc.get("token_expire_at"))
    except (TypeError, ValueError, OverflowError):
        raise FrameError(-10) from None
    channel, user, token = (rtc.get(k) for k in ("channel_id", "user_id", "token"))
    parts = (channel, user, token)
    if not avatar:
        if user == config.get("render_uid"):
            raise FrameError(-10)
        parts = (config.get("camera"), *parts, config.get("render_uid"))
    if (expires <= time.time() or any(not isinstance(v, str) or not v.strip() or "\0" in v
                                      for v in (rtc.get("app_id"), *parts))):
        raise FrameError(-10)
    try:
        return tuple(part.encode("utf-8") for part in parts)
    except UnicodeError:
        raise FrameError(-10) from None



def run(sdk, config, image, stop, send, report):
    import cv2
    import numpy as np

    credentials = _credentials(config)
    code, width, height, rotation = (c.c_int() for _ in range(4))
    buffer = np.empty(1920 * 1080 * 3 // 2, dtype=np.uint8)
    try:
        if stop.is_set():
            return
        if config.get("mode") == "avatar":
            # Only this explicit ABI can publish microphone audio. It has no
            # camera argument and validates both current audio endpoints again.
            result = sdk.rcvidu_avatar_start(*credentials, int(config["microphone_consent"]), c.byref(code))
        else:
            result = sdk.rcvidu_rtc_start(*credentials, *config["bounds"], c.byref(code))
        if result:
            raise FrameError(result, code.value)
        while not stop.is_set():
            result = sdk.rcvidu_rtc_poll(c.byref(code))
            if result:
                raise FrameError(result, code.value)
            if not sdk.rcvidu_rtc_frame(buffer.ctypes.data, buffer.size, c.byref(width),
                                       c.byref(height), c.byref(rotation)):
                send(None)
                continue
            w, h = width.value, height.value
            yuv = buffer[:w * h * 3 // 2].reshape(h * 3 // 2, w)
            rgb = cv2.cvtColor(yuv, cv2.COLOR_YUV2RGB_I420)
            if rotation.value in (90, 180, 270):
                rgb = np.ascontiguousarray(np.rot90(rgb, k=-rotation.value // 90))
            send(rgb)
    finally:
        sdk.rcvidu_rtc_close()
