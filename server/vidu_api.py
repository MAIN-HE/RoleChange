"""Vidu S3 Editing control plane. The RTC worker handles all video frames."""

from contextlib import suppress
from dataclasses import dataclass, field
import json
import logging
import re
import time
from urllib.parse import urlencode
from uuid import uuid4

import requests
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect as connect_websocket

from .vidu_config import REGIONS


_MODEL = "vidu-s3"
_RESOLUTIONS = {"720p", "1080p"}
_LIVE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}\Z", re.ASCII)
_REFERENCE_PREFIXES = ("data:image/png;base64,", "data:image/jpeg;base64,", "data:image/webp;base64,")
_MAX_BASE64_IMAGE = 4 * ((10 * 1024 * 1024 + 2) // 3)
_MAX_REPLY_BYTES = 65536
_INIT_TIMEOUT = 25.0
_WS_LOG = logging.Logger("rolechange.vidu.control")
_WS_LOG.disabled = True  # The WebSocket library otherwise logs handshake headers at DEBUG.
_RENDER_FAILURE = "Vidu 云端渲染服务发生内部错误，本次角色替换已结束。请稍后再试。"
_CLOSE_REASONS = {
    "user_end": "",
    "timeout": "Vidu 角色替换会话超时，已结束。",
    "audit_violation": "Vidu 已因内容审核结束角色替换。",
    "credit_insufficient": "Vidu 积分不足，已结束角色替换。请在 Vidu 控制台确认余额。",
    "client_reconnect_timeout": "Vidu 客户端重连超时，已结束角色替换。请检查网络。",
    "client_disconnect_before_ready": "Vidu 会话就绪前客户端已断开连接，请检查网络。",
    "render_ready_timeout": "等待 Vidu 云端渲染服务就绪超时，请稍后再试。",
    "render_reconnect_timeout": "Vidu 云端渲染服务重连超时，请稍后再试。",
    "render_internal_error": _RENDER_FAILURE,
    "internal_render_error": _RENDER_FAILURE,
}


def editing_end_message(usage):
    """Only a matching terminal receipt may supply the reason, never a raw WebSocket payload."""
    if not isinstance(usage, dict) or usage.get("status") != "ended":
        return ""
    reason = usage.get("close_reason")
    if not isinstance(reason, str) or reason not in _CLOSE_REASONS:
        reason = "unknown"
    seconds = usage.get("billed_seconds")
    if type(seconds) is not int or not 0 <= seconds < 10**11:
        seconds = "-"
    logging.getLogger("rolechange").info("vidu ended close_reason=%s billed_seconds=%s", reason, seconds)
    return _CLOSE_REASONS.get(reason, "")


class ViduError(Exception):
    """Public message and fixed error code. Provider payloads are never attached."""

    def __init__(self, code, message, *, request_id="", live_id=""):
        super().__init__(message)
        self.code = code
        self.request_id = request_id
        self.live_id = live_id


@dataclass(frozen=True)
class ViduSession:
    live_id: str
    rtc: dict = field(repr=False)
    render_uid: str
    resolution: str
    request_id: str
    trace_id: str = ""


def _dict(value):
    return value if isinstance(value, dict) else {}


def _bounded_string(value, limit=512):
    return isinstance(value, str) and 0 < len(value) <= limit and not any(ord(c) < 33 for c in value)


def _live_id(value):
    return value if isinstance(value, str) and _LIVE_ID.fullmatch(value) else ""


def _requests(method, url, *, headers, body, timeout):
    with requests.Session() as session:
        session.trust_env = False
        with session.request(method, url, headers=headers, json=body, timeout=timeout,
                             stream=True, verify=True, allow_redirects=False) as response:
            data = bytearray()
            for chunk in response.iter_content(8192):
                if len(data) + len(chunk) > _MAX_REPLY_BYTES:
                    return response.status_code, None
                data.extend(chunk)
            try:
                return response.status_code, json.loads(data)
            except (ValueError, UnicodeError):
                return response.status_code, None


class ViduClient:
    def __init__(self, credentials, *, http=None, websocket=None):
        self._host = REGIONS[credentials["region"]]
        self._key = credentials["api_key"]
        self._http = http or _requests
        self._websocket = websocket or connect_websocket

    def _request(self, method, path, request_id, body=None, timeout=(3, 12)):
        return self._http(method, f"https://{self._host}{path}", body=body, timeout=timeout,
                          headers={"Authorization": self._key, "Accept": "application/json",
                                   "X-Request-ID": request_id})

    def create(self, prompt, images=(), resolution="720p"):
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.strip().encode("utf-8")) > 8192:
            raise ViduError("invalid_prompt", "请填写角色替换要求，最多 8192 字节。")
        if resolution not in _RESOLUTIONS:
            raise ViduError("invalid_resolution", "Vidu S3 角色替换仅支持 720p 和 1080p。")
        if not isinstance(images, (list, tuple)) or len(images) > 2 or any(
            not isinstance(image, str) or not image.startswith(_REFERENCE_PREFIXES)
            or not 0 < len(image.partition(",")[2]) <= _MAX_BASE64_IMAGE for image in images
        ):
            raise ViduError("invalid_reference", "请选择有效的 PNG、JPEG 或 WebP 角色参考图。")
        request_id = str(uuid4())
        body = {"model": _MODEL, "prompt": prompt.strip(), "images": list(images), "enhance": True,
                "resolution": resolution, "managed_rtc": {"provider": "artc"}, "moderation": "strict"}
        try:
            status, payload = self._request("POST", "/live/v1/streams", request_id, body)
        except requests.RequestException:
            raise ViduError("create_unconfirmed", "Vidu 创建结果未确认，请核对控制台中的会话后再重试。",
                            request_id=request_id) from None
        payload = _dict(payload)
        if not 200 <= status < 300:
            if payload.get("reason") == "CreditInsufficient" or status == 402:
                code, message = "credits", "Vidu 积分不足，请在 Vidu 控制台确认余额。"
            elif status in (401, 403):
                code, message = "auth", "Vidu 拒绝鉴权，请检查引擎配置中的 API Key 和服务区域。"
            elif status == 429:
                code, message = "limit", "Vidu 请求过于频繁或已达到直播并发上限。"
            elif status in (400, 422):
                code, message = "invalid_request", "Vidu 未接受角色替换要求，请检查提示词、参考图和分辨率。"
            elif status == 503:
                code, message = "rtc_unavailable", "Vidu 实时编辑或阿里云 RTC 当前不可用。"
            else:
                code, message = "create_unconfirmed", "Vidu 创建结果未确认，请核对控制台中的会话后再重试。"
            raise ViduError(code, message, request_id=request_id)

        live = _dict(payload.get("live"))
        live_id = _live_id(live.get("id"))
        rtc = _dict(payload.get("rtc"))
        render_uid = payload.get("render_uid")
        if (not live_id or live.get("model") != _MODEL or live.get("resolution") not in _RESOLUTIONS
                or rtc.get("provider") != "artc" or not _bounded_string(render_uid)
                or render_uid == rtc.get("user_id") or not _bounded_string(payload.get("client_secret"), 8192)
                or any(not _bounded_string(rtc.get(name), limit) for name, limit in (
                    ("app_id", 512), ("channel_id", 512), ("user_id", 512), ("token", 8192)))):
            raise ViduError("create_unconfirmed", "Vidu 返回的会话凭证不完整，请核对本次会话后再重试。",
                            request_id=request_id, live_id=live_id)
        media = {name: rtc[name] for name in ("provider", "app_id", "channel_id", "user_id", "token")}
        try:
            expiry = int(rtc["token_expire_at"])
            if expiry <= time.time():
                raise ValueError("Expired credentials")
            media["token_expire_at"] = str(expiry)
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ViduError("create_unconfirmed", "Vidu 返回了无效或已过期的 RTC 凭证。",
                            request_id=request_id, live_id=live_id) from None
        return ViduSession(live_id, media, render_uid, live["resolution"], request_id,
                           _live_id(live.get("trace_id")))

    def connect(self, session, *, should_stop=None, timeout=_INIT_TIMEOUT):
        conn_id = str(uuid4())
        query = urlencode({"conn_id": conn_id})
        control = None
        try:
            # A create request may finish after Stop. The provider requires
            # an initialized control channel to accept a hangup.
            socket = self._websocket(
                f"wss://{self._host}/live/s_editing/realtime/{session.live_id}/stream?{query}",
                additional_headers={"Authorization": self._key}, logger=_WS_LOG,
                compression=None, proxy=None, open_timeout=min(5, timeout), close_timeout=1,
                max_size=_MAX_REPLY_BYTES,
            )
            control = ViduControl(socket, session.live_id, conn_id)
            control.initialize(should_stop=should_stop, timeout=timeout)
            return control
        except ViduError:
            if control is not None:
                with suppress(Exception):
                    control.hangup()
                control.close()
            raise
        except Exception:
            if control is not None:
                with suppress(Exception):
                    control.hangup()
                control.close()
            raise ViduError("connection", "Vidu 控制连接未建立，请检查网络和会话状态。",
                            live_id=session.live_id) from None

    def wait_ended(self, session, timeout=8.0):
        """Read terminal usage, or return None if the remote end remains uncertain."""
        live_id = _live_id(session if isinstance(session, str) else session.live_id)
        if not live_id:
            return None
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                budget = min(2.0, remaining / 2)
                status, payload = self._request("GET", f"/live/v1/lives/{live_id}", str(uuid4()),
                                                timeout=(budget, budget))
                live = _dict(_dict(payload).get("live"))
                if status == 200 and live.get("id") == live_id and live.get("status") == "ended":
                    result = {"status": "ended"}
                    reason = live.get("close_reason")
                    if isinstance(reason, str) and reason in _CLOSE_REASONS:
                        result["close_reason"] = reason
                    for field_name in ("billed_seconds", "credits_cost"):
                        value = live.get(field_name)
                        if type(value) is int and value >= 0:
                            result[field_name] = value
                        elif isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) < 12:
                            result[field_name] = int(value)
                    return result
                if status in (401, 403, 404):
                    break
            except requests.RequestException:
                pass
            time.sleep(max(0, min(0.5, deadline - time.monotonic())))
        return None


class ViduControl:
    def __init__(self, socket, live_id, conn_id):
        self._socket = socket
        self._live_id = live_id
        self._conn_id = conn_id
        self._seq_id = 0
        self._hangup_sent = False

    def _send(self, kind, payload):
        self._seq_id += 1
        data = {"type": kind, "live_id": self._live_id, "conn_id": self._conn_id,
                "seq_id": self._seq_id, "payload": payload}
        try:
            self._socket.send(json.dumps(data, separators=(",", ":")))
        except (ConnectionClosed, OSError):
            raise ViduError("control_lost", "Vidu 控制连接已断开。", live_id=self._live_id) from None
        return self._seq_id

    def poll(self, timeout=0.0):
        try:
            message = self._socket.recv(timeout=timeout)
        except TimeoutError:
            return None
        except ConnectionClosed as exc:
            replaced = exc.rcvd is not None and exc.rcvd.code == 4001
            code = "control_replaced" if replaced else "control_lost"
            raise ViduError(code, "Vidu 控制连接已断开。", live_id=self._live_id) from None
        except OSError:
            raise ViduError("control_lost", "Vidu 控制连接已断开。", live_id=self._live_id) from None
        try:
            data = _dict(json.loads(message))
        except (ValueError, UnicodeError, TypeError):
            return None
        if data.get("live_id", self._live_id) != self._live_id or data.get("conn_id", self._conn_id) != self._conn_id:
            return None
        if data.get("type") == 6:
            cause = _dict(_dict(data.get("payload")).get("hangup")).get("hangup_reason")
            if cause == "audit_violation":
                raise ViduError("audit", _CLOSE_REASONS[cause], live_id=self._live_id)
            raise ViduError("remote_ended", "Vidu 已结束角色替换会话。", live_id=self._live_id)
        return data

    def initialize(self, *, should_stop=None, timeout=_INIT_TIMEOUT):
        deadline = time.monotonic() + timeout
        next_init = 0.0
        ack_seq = 0
        cancelled = False
        while (remaining := deadline - time.monotonic()) > 0:
            now = time.monotonic()
            if should_stop and should_stop():
                # Allow a final init/ack in this same session for hangup.
                # No camera or media worker is started after cancellation.
                cancelled = True
                deadline = min(deadline, now + 1.5)
            if now >= next_init:
                ack_seq = self._send(1, {"conn_init": {"version": 1}}) + 1
                next_init = float("inf")
            data = self.poll(min(0.25, remaining))
            if not data or data.get("type") != 2 or data.get("seq_id") != ack_seq:
                continue
            ack = _dict(_dict(data.get("payload")).get("conn_init_ack"))
            if ack.get("success") is True:
                if cancelled:
                    break
                return
            if cancelled:
                break
            if ack.get("error_code") == "NOT_READY":
                next_init = time.monotonic() + 2
                continue
            raise ViduError("init_rejected", "Vidu 未能初始化角色替换会话，请核对会话状态。",
                            live_id=self._live_id)
        if cancelled:
            raise ViduError("cancelled", "已停止角色替换。", live_id=self._live_id)
        raise ViduError("init_timeout", "等待 Vidu 角色替换会话就绪超时。", live_id=self._live_id)

    def hangup(self):
        if not self._hangup_sent:
            self._send(5, {"hangup": {"hangup_reason": "user_hangup"}})
            self._hangup_sent = True

    def close(self):
        with suppress(Exception):
            self._socket.close()
