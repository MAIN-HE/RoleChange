"""Xmax X2.2 official SDK binding. Do not load DLLs in the controller process."""

import ctypes as c

from .role_media_output import FrameError


MODEL = "x2.2"
MODELS = (MODEL, "x2.2-flash")
LABEL = "Xmax X2.2"
SDK_VERSION = "2.2.1"
ADAPTIVE_QUALITY = True
DLLS = (
    "rolechange_xmax_rtc.dll", "XmaxSDK.dll", "agora_rtc_sdk.dll", "libaosl.dll",
    "libagora-fdkaac.dll", "libagora-ffmpeg.dll", "libagora-soundtouch.dll",
    "video_dec.dll", "video_enc.dll", "libagora_video_encoder_extension.dll",
    "libagora_video_av1_encoder_extension.dll", "libagora_video_quality_analyzer_extension.dll",
    "glfw3.dll", "libagora_clear_vision_extension.dll", "libagora_content_inspect_extension.dll",
)
_REGIONS = {"cn": 0, "global": 1}
_CANCEL = c.CFUNCTYPE(c.c_int, c.c_void_p)
_STAGE = c.CFUNCTYPE(None, c.c_int, c.c_int)
# Numeric-only stage reports. Stage 7 is emitted only after the
# SDK has returned a nonzero result track, never on starting an upload or join.
READY = 7
STAGES = (
    "正在加载 Xmax 视频组件",
    "正在初始化 Xmax",
    "正在用 Xmax 打开所选摄像头",
    "正在连接 Xmax 上传服务",
    "正在上传参考图",
    "正在等待上传确认与安全校验",
    "正在连接 Xmax 生成服务",
    "正在等待 Xmax 返回首帧",
)
# The vendor uses a 60 s timeout per COS transfer operation, independent of
# its API timeout. Generation also spans separate RTC join and track waits.
STAGE_LIMITS = (25, 20, 35, 80, 180, 90, 90)
UPLOAD_STALL = 70
TIMEOUTS = (
    "Xmax 视频组件加载超时，请检查安装文件和运行库。",
    "Xmax 初始化超时，请检查本地视频组件。",
    "Xmax 打开摄像头超时，请关闭占用设备的应用并检查相机权限。",
    "Xmax 建立参考图上传连接超时，请检查网络和服务区域。",
    "Xmax 参考图上传超时，请检查上行网络。",
    "Xmax 等待上传确认与安全校验超时，请检查网络及服务状态。",
    "Xmax 创建生成会话或连接 RTC 超时。请在控制台核对会话状态。",
)
ROLE_PROMPT = "将画面中的主要人物替换成参考图中的角色，保留原人物的动作、表情、取景和背景。"
_ERRORS = {
    -1: "无法初始化 Xmax 视频组件。",
    -2: "Xmax 找不到唯一匹配的摄像头，请重新选择设备。",
    -3: "Xmax 无法打开所选摄像头，请检查设备权限及占用情况。",
    -4: "Xmax 未能上传参考图，请检查网络和图片。",
    -5: "Xmax 未能开始角色替换，请检查网络、账号积分和服务状态。",
    -6: "Xmax 实时视频连接已中断。",
    -7: "Xmax 返回了无法输出的画面格式。",
    -8: "无法写入所选虚拟摄像头，请检查安装及占用情况。",
    -9: "Xmax 返回的角色替换画面已中断。",
    -10: "Xmax 视频组件启动失败，请检查安装资源及角色替换配置。",
    -11: "Xmax 模型或画质参数无效，请检查输出设置。",
    -12: "Xmax 未能应用上传画质，请检查档位或开启自适应。",
    -13: "Xmax 未能应用下载画质，请检查档位或开启自适应。",
    -14: "Xmax 无法确认所选画质已生效，请检查输出设置。",
}


def message(code, sdk_code, *, stage=0, http=0):
    if sdk_code == -14 or http == 401:
        return "Xmax 鉴权失败，请检查引擎配置中的 API Key 和区域。"
    if code == -4 and sdk_code == -13:
        return "Xmax 未通过这张参考图的内容安全检查，请更换图片。"
    if http == 429:
        return "Xmax 请求受限，请检查服务商额度和并发限制。"
    if code == -4 and stage in (3, 4, 5):
        where = {3: "建立上传连接", 4: "上传参考图", 5: "等待上传确认或安全校验"}[stage]
        reason = {-3: "网络连接失败", -6: "连接超时", -4: "接口返回异常"}.get(sdk_code, "请求失败")
        status = f"（HTTP {http}）" if http else ""
        return f"Xmax 在{where}时{reason}{status}，请检查网络和服务区域。"
    detail = _ERRORS.get(code, "Xmax 视频任务意外结束。")
    return detail + (f" SDK 错误码 {sdk_code}。" if sdk_code else "")


def valid_options(model, adaptive, uplink, downlink):
    return (model in MODELS and type(adaptive) is bool and
            all(type(level) is int and 1 <= level <= 5 for level in (uplink, downlink)))


def load(path):
    dll = c.CDLL(str(path / DLLS[0]))
    ptr = c.POINTER(c.c_int)
    dll.rcxmax_start_v2.argtypes = [c.c_char_p, c.c_char_p, c.c_int, c.c_char_p,
                                     c.c_char_p, c.c_size_t, _CANCEL, ptr, _STAGE]
    dll.rcxmax_start_v2.restype = c.c_int
    dll.rcxmax_start_v3.argtypes = [*dll.rcxmax_start_v2.argtypes, c.c_int, c.c_int, c.c_int, c.c_int]
    dll.rcxmax_start_v3.restype = c.c_int
    dll.rcxmax_closed_session_id.argtypes = []
    dll.rcxmax_closed_session_id.restype = c.c_char_p
    dll.rcxmax_http_status.argtypes = []
    dll.rcxmax_http_status.restype = c.c_int
    dll.rcxmax_frame.argtypes = [c.c_void_p, c.c_size_t, ptr, ptr, ptr, ptr]
    dll.rcxmax_close.restype = c.c_int
    dll.rcxmax_probe.argtypes = []
    dll.rcxmax_probe.restype = c.c_int
    dll.rcxmax_probe_options.argtypes = [c.c_int, c.c_int]
    dll.rcxmax_probe_options.restype = c.c_int
    dll.rcxmax_sdk_version.argtypes = []
    dll.rcxmax_sdk_version.restype = c.c_char_p
    dll.rcxmax_model.argtypes = []
    dll.rcxmax_model.restype = c.c_char_p
    dll.rcxmax_adaptive_quality.argtypes = []
    dll.rcxmax_adaptive_quality.restype = c.c_int
    # Validate both selectable models and both policies offline. A stale DLL
    # must not silently use its own default when a user selects Flash/manual.
    if dll.rcxmax_sdk_version() != SDK_VERSION.encode("ascii"):
        raise FrameError(-1)
    for model in reversed(MODELS):
        for adaptive in (0, 1):
            if (dll.rcxmax_probe_options(MODELS.index(model), adaptive) != 1 or
                    dll.rcxmax_model() != model.encode("ascii") or
                    dll.rcxmax_adaptive_quality() != adaptive):
                raise FrameError(-1)
    return dll


def run(sdk, config, image, stop, send, report):
    import cv2
    import numpy as np

    cancelled = _CANCEL(lambda _: int(stop.is_set()))

    @_STAGE
    def notify(stage, percent):
        try:
            report("stage", stage=stage, percent=percent)
        except (OSError, ValueError):
            stop.set()

    code, width, height, pixel_format = (c.c_int() for _ in range(4))
    buffer = np.empty(1920 * 1080 * 4, dtype=np.uint8)
    try:
        if stop.is_set():
            return
        # Only a verified capture device can supply video for Xmax editing.
        if config.get("mode", "edit") != "edit" or config.get("microphone_consent", False) is not False:
            raise FrameError(-10)
        for field in ("camera_id", "camera"):
            value = config.get(field)
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise FrameError(-2)
        camera, key, prompt = (config[k].encode("utf-8") for k in ("camera", "api_key", "prompt"))
        region = _REGIONS[config["region"]]
        adaptive = config["xmax_adaptive"]
        flash = MODELS.index(config["xmax_model"])
        if stop.is_set():
            return
        result = sdk.rcxmax_start_v3(
            camera, key, region, prompt, image, len(image), cancelled, c.byref(code), notify,
            flash, int(adaptive), 1 if adaptive else config["xmax_uplink"],
            1 if adaptive else config["xmax_downlink"],
        )
        if stop.is_set():
            return
        if result:
            # Report failure before potentially slow SDK teardown. Never forward
            # native strings, HTTP response bodies, API keys or upload URLs.
            report("error", code=result, sdk_code=code.value, http=sdk.rcxmax_http_status())
            return
        while not stop.is_set():
            result = sdk.rcxmax_frame(buffer.ctypes.data, buffer.nbytes, c.byref(width), c.byref(height),
                                      c.byref(pixel_format), c.byref(code))
            if result < 0:
                raise FrameError(result, code.value)
            if result == 0:
                send(None)
                continue
            w, h = width.value, height.value
            if pixel_format.value == 1:
                frame = buffer[:w * h * 4].reshape(h, w, 4)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGRA2RGB)
            else:
                frame = buffer[:w * h * 3 // 2].reshape(h * 3 // 2, w)
                rgb = cv2.cvtColor(frame, cv2.COLOR_YUV2RGB_NV12 if pixel_format.value == 2 else cv2.COLOR_YUV2RGB_I420)
            send(rgb)
    finally:
        result = sdk.rcxmax_close()
        # Only the private parent pipe sees the opaque ID. Never put it in
        # logs, the UI, the database or the command line.
        uid = sdk.rcxmax_closed_session_id() if result else b""
        report("release", code=result, uid=uid.decode("ascii") if uid and uid.isascii() else "")
