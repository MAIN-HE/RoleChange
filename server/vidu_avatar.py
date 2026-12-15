"""Vidu S3-Avatar realtime control. The isolated ARTC worker handles all media."""
from base64 import b64decode
from contextlib import suppress
import logging
import time
from urllib.parse import urlencode
from uuid import uuid4

import requests

from .modes import DEFAULT_AVATAR_VOICE, valid_avatar_voice
from .vidu_api import (
    ViduClient, ViduControl, ViduError, ViduSession,
    _INIT_TIMEOUT, _MAX_REPLY_BYTES, _WS_LOG, _bounded_string, _dict, _live_id,
)
from .vidu_config import REGIONS


_MODEL = 'vidu-s3'
# Preparing a new avatar from an image can take longer than a status read.
# Limit this larger budget to the one, non-retried creation request.
_CREATE_TIMEOUT = (5, 60)
log = logging.getLogger('rolechange')
_LIMIT = 10 * 1024 * 1024  # The local library applies a stricter limit than the provider.
_PREFIX = 'data:image/png;base64,'
_ERRORS = {
    400: ('invalid_request', 'Vidu 未接受数字人形象或人设，请检查单人参考图和人设内容。'),
    401: ('auth', 'Vidu 鉴权失败，请检查 API Key 和服务区域。'),
    402: ('credits', 'Vidu 积分不足，请在服务商控制台确认余额。'),
    403: ('auth', '请确认 API Key、服务区域及 Vidu 实时数字人权限。'),
    422: ('invalid_request', 'Vidu 未接受数字人配置，请检查参考图和人设。'),
    429: ('limit', 'Vidu 数字人请求过于频繁或已达到并发上限。'),
    503: ('rtc_unavailable', 'Vidu 实时数字人服务暂不可用，请核实本次会话状态。'),
}


def _image(images):
    # Accept only the metadata-free PNG data URI produced by the local pipeline.
    if isinstance(images, (list, tuple)) and len(images) == 1:
        image = images[0]
        if isinstance(image, str) and image.startswith(_PREFIX) and len(image) <= len(_PREFIX) + 4 * ((_LIMIT + 2) // 3):
            try:
                data = b64decode(image[len(_PREFIX):], validate=True)
                if len(data) <= _LIMIT and data.startswith(b'\x89PNG\r\n\x1a\n'):
                    return image
            except ValueError:
                pass
    raise ViduError('invalid_reference', '请选择一张有效的数字人形象图，处理后不能超过 10 MB。')


class ViduAvatarClient(ViduClient):
    """One creation attempt, one control connection and the shared terminal usage query."""

    def __init__(self, credentials, *, http=None, websocket=None):
        key = credentials.get('api_key') if isinstance(credentials, dict) else None
        if (not _bounded_string(key) or not key.isascii() or not key.isprintable()
                or not key.startswith('vda_') or len(key) < 9
                or not isinstance(credentials.get('region'), str) or credentials.get('region') not in REGIONS):
            raise ViduError('auth', '请配置 Vidu API Key 和服务区域。')
        super().__init__(credentials, http=http, websocket=websocket)

    def _request(self, method, path, request_id, body=None, timeout=(3, 12)):
        return self._http(method, f'https://{self._host}{path}', body=body, timeout=timeout,
                          headers={'Authorization': 'Token ' + self._key, 'Accept': 'application/json',
                                   'X-Request-ID': request_id})

    def wait_ended(self, session, timeout=8.0):
        try:
            return super().wait_ended(session, timeout=timeout)
        except Exception:
            # A malformed or unavailable usage response is never an end receipt.
            return None

    def create(self, prompt, images=(), resolution='720p', *, voice=DEFAULT_AVATAR_VOICE, greeting=''):
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 50000 or '\0' in prompt:
            raise ViduError('invalid_prompt', '请填写数字人人设，最多 50000 个字符。')
        if resolution not in ('720p', '1080p'):
            raise ViduError('invalid_resolution', '当前数字人输出支持 720p 和 1080p。')
        if not isinstance(greeting, str) or len(greeting) > 200 or '\0' in greeting:
            raise ViduError('invalid_prompt', '数字人开场问候要求最多 200 个字符。')
        if not valid_avatar_voice(voice):
            raise ViduError('invalid_voice', '请检查 Vidu 音色标识。')
        avatar = {'image_uri': _image(images), 'persona': prompt.strip(), 'voice': voice}
        if greeting.strip():
            avatar['greeting_instruction'] = greeting.strip()
        body = {'model': _MODEL, 'call_mode': 'video', 'resolution': resolution, 'avatar': avatar,
                'rtc': {'provider': 'artc'}, 'enable_recording': False,
                'audio': {'enable_transcription': False}}
        request_id = str(uuid4())
        unknown = '未收到有效的 Vidu 数字人创建结果。'
        start = time.monotonic()
        try:
            status, payload = self._request('POST', '/live/s_avatar/realtime', request_id, body,
                                            timeout=_CREATE_TIMEOUT)
        except requests.ConnectTimeout:
            log.info('vidu avatar create connect_timeout')
            raise ViduError('connection', '连接 Vidu 数字人服务超时，请检查网络。', request_id=request_id) from None
        except requests.Timeout:
            log.info('vidu avatar create response_timeout elapsed_ms=%d', int((time.monotonic()-start)*1000))
            raise ViduError('create_unconfirmed', '等待 Vidu 数字人创建结果超时，已停止等待，未重复提交。',
                            request_id=request_id) from None
        except Exception:
            # A request may have reached the service. Never retry creation automatically.
            log.info('vidu avatar create transport_error')
            raise ViduError('create_unconfirmed', unknown, request_id=request_id) from None
        http = status if type(status) is int and 100 <= status <= 599 else 0
        log.info('vidu avatar create http=%d elapsed_ms=%d', http, int((time.monotonic()-start)*1000))
        payload = _dict(payload)
        live = _dict(payload.get('live'))
        live_id = _live_id(live.get('id'))
        if status != 200:
            message = f'Vidu 数字人创建请求返回 HTTP {http}，未确认创建结果。' if http else unknown
            code, message = _ERRORS.get(http, ('create_unconfirmed', message))
            if payload.get('reason') == 'CreditInsufficient':
                code, message = _ERRORS[402]
            raise ViduError(code, message, request_id=request_id, live_id=live_id)

        rtc = _dict(payload.get('rtc'))
        expiry = str(rtc.get('token_expire_at', ''))
        if (not live_id or live.get('model') != _MODEL or live.get('status') != 'waiting'
                or live.get('call_mode', 'video') != 'video' or live.get('resolution') != resolution
                or _dict(payload.get('recording')).get('enabled', False) is not False
                or not _bounded_string(payload.get('client_secret'), 8192) or rtc.get('provider') != 'artc'
                or any(not _bounded_string(rtc.get(name), 8192 if name == 'token' else 512)
                       for name in ('app_id', 'channel_id', 'user_id', 'token'))
                or not (expiry.isascii() and expiry.isdecimal() and len(expiry) <= 12 and int(expiry) > time.time())):
            raise ViduError('create_unconfirmed', 'Vidu 返回的数字人会话或 RTC 凭证无效，请核实会话状态。',
                            request_id=request_id, live_id=live_id)
        media = {name: rtc[name] for name in ('provider', 'app_id', 'channel_id', 'user_id', 'token')}
        media['token_expire_at'] = expiry
        # Avatar has no editing render_uid. Discover the remote tracks through ARTC events.
        return ViduSession(live_id, media, '', resolution, request_id, _live_id(live.get('trace_id')))

    def connect(self, session, *, should_stop=None, timeout=_INIT_TIMEOUT):
        live_id = _live_id(session.live_id)
        if not live_id:
            raise ViduError('connection', '数字人会话标识无效。')
        conn_id = str(uuid4())
        query = urlencode({'live_id': live_id, 'conn_id': conn_id})
        control = None
        try:
            socket = self._websocket(
                f'wss://{self._host}/live/ws/live/connect?{query}',
                additional_headers={'Authorization': 'Token ' + self._key}, logger=_WS_LOG,
                compression=None, proxy=None, open_timeout=min(5, timeout), close_timeout=1,
                max_size=_MAX_REPLY_BYTES,
            )
            control = _AvatarControl(socket, live_id, conn_id)
            control.initialize(should_stop=should_stop, timeout=min(60, timeout))
            return control
        except Exception as exc:
            if control is not None:
                with suppress(Exception):
                    control.hangup()
                control.close()
            if isinstance(exc, ViduError):
                message = {
                    'init_rejected': 'Vidu 拒绝初始化数字人对话，请核实会话状态。',
                    'init_timeout': '等待 Vidu 数字人会话就绪超时。',
                    'cancelled': '已停止数字人对话。',
                }.get(exc.code)
                if message:
                    raise ViduError(exc.code, message, live_id=live_id) from None
                raise
            raise ViduError('connection', 'Vidu 数字人控制连接未建立，请核实网络和会话状态。',
                            live_id=live_id) from None


class _AvatarControl(ViduControl):
    def __init__(self, socket, live_id, conn_id):
        super().__init__(socket, live_id, conn_id)
        self._ready = False

    def poll(self, timeout=0.0):
        try:
            data = super().poll(timeout=timeout)
        except ViduError as exc:
            self._ready = False
            if exc.code in ('audit', 'remote_ended'):
                message = 'Vidu 因内容审核结束数字人对话。' if exc.code == 'audit' else 'Vidu 已结束数字人对话。'
                raise ViduError(exc.code, message, live_id=self._live_id) from None
            raise
        except Exception:
            raise ViduError('control_lost', 'Vidu 数字人控制连接异常。', live_id=self._live_id) from None
        if not data:
            return None
        if data.get('type') == 103:
            raise ViduError('control_error', 'Vidu 数字人会话不可用或不支持当前操作。', live_id=self._live_id)
        if (data.get('type') != 2 or type(data.get('seq_id')) is not int or data.get('live_id') != self._live_id
                or data.get('conn_id') != self._conn_id or data.get('seq_id') != self._seq_id + 1):
            return None
        ack = _dict(_dict(data.get('payload')).get('conn_init_ack'))
        if ack.get('success') is True:
            self._ready = True
        return {'type': 2, 'seq_id': data['seq_id'], 'payload': {'conn_init_ack': {
            'success': self._ready, 'error_code': 'NOT_READY' if ack.get('error_code') == 'NOT_READY' else '',
        }}}

    def hangup(self):
        # Before initialization there is no cancellation endpoint. Disconnect
        # the socket and check terminal usage instead of sending an ignored command.
        if self._ready and not self._hangup_sent:
            try:
                self._send(5, {})
            except Exception:
                raise ViduError('control_lost', 'Vidu 数字人挂断信令未送达。', live_id=self._live_id) from None
            self._hangup_sent = True


AvatarClient = ViduAvatarClient
