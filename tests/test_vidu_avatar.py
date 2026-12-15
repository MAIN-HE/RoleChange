"""Offline S3-Avatar protocol fixtures. No network, RTC, user keys or devices."""
from base64 import b64encode
from collections import deque
from io import BytesIO
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from PIL import Image
import requests

from server import modes, vidu_api
from server.library import Settings
from server.vidu_avatar import ViduAvatarClient, ViduError


KEY = 'vda_synthetic_key'
LIVE = '100200300400500600'
RTC_TOKEN = 'private_test_rtc'
SECRET = 'private_test_client_secret'
PERSONA = '你是数字人测试助手，请用中文简短回答。'


class Socket:
    def __init__(self):
        self.sent = []
        self.incoming = deque()
        self.closed = False
        self.responses = deque([{'success': True}])

    def send(self, wire):
        frame = json.loads(wire)
        self.sent.append(frame)
        if frame['type'] == 1 and self.responses:
            self.incoming.append(dict(type=2, conn_id=frame['conn_id'], live_id=frame['live_id'],
                                      seq_id=frame['seq_id'] + 1,
                                      payload={'conn_init_ack': self.responses.popleft()}))

    def recv(self, timeout):
        if not self.incoming:
            raise TimeoutError
        return json.dumps(self.incoming.popleft())

    def close(self):
        self.closed = True


class AvatarProtocol(unittest.TestCase):
    def setUp(self):
        image = BytesIO()
        Image.new('RGB', (128, 128), (80, 24, 140)).save(image, 'PNG')
        self.uri = 'data:image/png;base64,' + b64encode(image.getvalue()).decode('ascii')
        self.payload = {
            'live': {'id': LIVE, 'status': 'waiting', 'model': 'vidu-s3', 'resolution': '720p',
                     'call_mode': 'video'},
            'rtc': {'provider': 'artc', 'token': RTC_TOKEN, 'channel_id': 'room', 'user_id': 'speaker',
                    'app_id': 'app', 'token_expire_at': str(int(time.time()) + 600), 'extra': SECRET},
            'client_secret': SECRET, 'recording': {'enabled': False},
        }
        self.http = Mock(return_value=(200, self.payload))
        self.socket = Socket()
        self.ws = Mock(return_value=self.socket)
        self.client = self.make_client('cn')

    def make_client(self, region):
        return ViduAvatarClient({'api_key': KEY, 'region': region}, http=self.http, websocket=self.ws)

    def create(self, **kwargs):
        return self.client.create(PERSONA, images=[self.uri], **kwargs)

    def test_create_dedicated_endpoint_payload_and_media_identity(self):
        session = self.create()
        self.http.assert_called_once()
        args, kwargs = self.http.call_args
        self.assertEqual(args, ('POST', 'https://api.vidu.cn/live/s_avatar/realtime'))
        self.assertEqual(kwargs['headers']['Authorization'], 'Token ' + KEY)
        self.assertEqual(kwargs['body'], {
            'avatar': {'image_uri': self.uri, 'persona': PERSONA, 'voice': 'Serena'},
            'model': 'vidu-s3', 'resolution': '720p', 'call_mode': 'video',
            'rtc': {'provider': 'artc'}, 'enable_recording': False, 'audio': {'enable_transcription': False},
        })
        self.assertEqual((session.live_id, session.render_uid, session.resolution), (LIVE, '', '720p'))
        self.assertNotIn('extra', session.rtc)
        self.assertEqual(session.rtc['token'], RTC_TOKEN)
        for private in (KEY, SECRET, RTC_TOKEN, PERSONA, self.uri):
            self.assertNotIn(private, repr(session))
        self.ws.assert_not_called()

    def test_all_preset_voice_ids_are_submitted_exactly_as_stored(self):
        self.assertEqual(len(modes.AVATAR_VOICES), 56)
        self.assertTrue({'Serena', 'Tina', 'Maia', 'Liora Mira', 'Eliška'} <= modes.AVATAR_VOICES)
        for voice in modes.AVATAR_VOICES:
            with self.subTest(voice=voice):
                chosen = Settings(avatar_voice=voice).avatar_voice
                self.create(voice=chosen)
                self.assertEqual(self.http.call_args.kwargs['body']['avatar']['voice'], voice)
        self.assertEqual(self.http.call_count, len(modes.AVATAR_VOICES))
        self.ws.assert_not_called()

    def test_arbitrary_voice_ids_cannot_reach_provider(self):
        for value in ('', 'serena', ' Serena', 'Serena\n', 'Liora  Mira', '苏瑶', 'Eliska',
                      'private-value', None, 0, True, {}, []):
            with self.subTest(value=value), self.assertRaises(ViduError) as rejected:
                self.create(voice=value)
            self.assertEqual(rejected.exception.code, 'invalid_voice')
            self.assertNotIn('private-value', str(rejected.exception))
        self.http.assert_not_called()
        self.ws.assert_not_called()

    def test_global_control_and_usage_share_token_auth_not_editing_protocol(self):
        self.client = self.make_client('global')
        self.payload['live']['resolution'] = '1080p'
        session = self.create(resolution='1080p', voice='Tina', greeting='欢迎。')
        avatar = self.http.call_args.kwargs['body']['avatar']
        self.assertEqual((avatar['voice'], avatar['greeting_instruction']), ('Tina', '欢迎。'))
        self.assertEqual(self.http.call_args.args[1], 'https://api.vidu.com/live/s_avatar/realtime')
        control = self.client.connect(session)
        url = urlsplit(self.ws.call_args.args[0])
        self.assertEqual((url.scheme, url.netloc, url.path), ('wss', 'api.vidu.com', '/live/ws/live/connect'))
        query = parse_qs(url.query)
        self.assertEqual(query, {'live_id': [LIVE], 'conn_id': [self.socket.sent[0]['conn_id']]})
        opts = self.ws.call_args.kwargs
        self.assertEqual(opts['additional_headers'], {'Authorization': 'Token ' + KEY})
        self.assertIsNone(opts['proxy'])
        self.assertTrue(opts['logger'].disabled)
        self.assertIsNone(control.poll(timeout=0))
        control.hangup()
        control.hangup()
        control.close()
        self.assertTrue(self.socket.closed)
        self.assertEqual([frame['type'] for frame in self.socket.sent], [1, 5])
        self.assertEqual(self.socket.sent[0]['payload'], {'conn_init': {'version': 1}})
        self.assertEqual(self.socket.sent[-1]['payload'], {})
        self.assertEqual(self.socket.sent[0]['conn_id'], self.socket.sent[-1]['conn_id'])
        for value in (KEY, SECRET, RTC_TOKEN, self.uri, PERSONA):
            self.assertNotIn(value, str(self.socket.sent) + self.ws.call_args.args[0])
        self.http.return_value = 200, {'live': {'id': LIVE, 'status': 'ended',
                                             'billed_seconds': '9', 'credits_cost': 4, 'secret': SECRET}}
        self.assertEqual(self.client.wait_ended(session),
                         {'status': 'ended', 'billed_seconds': 9, 'credits_cost': 4})
        self.assertEqual(self.http.call_args.args, ('GET', 'https://api.vidu.com/live/v1/lives/' + LIVE))
        self.assertEqual(self.http.call_args.kwargs['headers']['Authorization'], 'Token ' + KEY)

    def test_preflight_invalid_values_create_no_billable_request(self):
        for prompt, images, kwargs in [
            (' ', [self.uri], {}), ('x' * 50001, [self.uri], {}), (PERSONA, [], {}),
            (PERSONA, [self.uri] * 2, {}), (PERSONA, ['https://invalid.test/image.png'], {}),
            (PERSONA, ['data:image/png;base64,bm90YW5pbWFnZQ=='], {}),
            (PERSONA, [self.uri], {'greeting': '中' * 201}), (PERSONA, [self.uri], {'resolution': '2k'}),
        ]:
            with self.assertRaises(ViduError):
                self.client.create(prompt, images, **kwargs)
        self.http.assert_not_called()
        self.ws.assert_not_called()

    def test_invalid_or_expired_create_retains_id_for_final_check(self):
        for source, name, value in [
            ('live', 'model', 'vidu-s2'), ('live', 'status', 'ended'), ('live', 'call_mode', 'audio'),
            ('live', 'resolution', '1080p'), ('rtc', 'provider', 'agora'), ('rtc', 'app_id', ''),
            ('rtc', 'token_expire_at', '1'), ('rtc', 'token', ''), ('recording', 'enabled', True),
            (None, 'client_secret', ''),
        ]:
            with self.subTest(field=name), patch.dict(self.payload[source] if source else self.payload, {name: value}):
                with self.assertRaises(ViduError) as caught:
                    self.create()
                self.assertEqual((caught.exception.code, caught.exception.live_id), ('create_unconfirmed', LIVE))
                self.assertNotIn(SECRET, str(caught.exception))
        self.ws.assert_not_called()

    def test_creation_timeout_is_never_retried(self):
        self.http.side_effect = requests.Timeout(KEY + PERSONA)
        with self.assertRaises(ViduError) as caught:
            self.create()
        self.assertEqual(caught.exception.code, 'create_unconfirmed')
        self.assertNotIn(KEY, str(caught.exception))
        self.http.assert_called_once()

    def test_slow_avatar_creation_has_its_own_read_timeout(self):
        def delayed(method, url, **opts):
            if method == 'POST':
                if opts['timeout'][1] <= 22.05:
                    raise requests.ReadTimeout(SECRET)
                self.assertEqual(opts['timeout'], (5, 60))
                return 200, self.payload
            self.assertLessEqual(max(opts['timeout']), 2)
            return 200, {'live': {'id': LIVE, 'status': 'ended'}}
        self.http.side_effect = delayed
        with self.assertLogs('rolechange', level='INFO') as captured:
            self.assertTrue(self.client.wait_ended(self.create()))
        self.assertEqual([c.args[0] for c in self.http.call_args_list], ['POST', 'GET'])
        self.assertIn('http=200', str(captured.output))
        for value in (KEY, LIVE, PERSONA, SECRET, self.uri, RTC_TOKEN):
            self.assertNotIn(value, str(captured.output))

    def test_timeout_before_connect_is_distinct_from_unknown_response(self):
        for exc, code in [(requests.ConnectTimeout, 'connection'), (requests.ReadTimeout, 'create_unconfirmed')]:
            self.http.reset_mock()
            self.http.side_effect = exc(SECRET)
            with self.assertLogs('rolechange', level='INFO') as logs, self.assertRaises(ViduError) as caught:
                self.create()
            self.assertEqual(caught.exception.code, code)
            self.assertIn('超时', str(caught.exception))
            self.assertNotIn(SECRET, str(caught.exception) + str(logs.output))
            self.http.assert_called_once()

    def test_different_provider_auth_and_injected_headers_are_rejected(self):
        for key, region in [('uk_another_provider', 'cn'), ('vda_invalid\r\nHeader', 'cn'),
                            (KEY, 'unknown')]:
            with self.assertRaises(ViduError) as caught:
                ViduAvatarClient({'region': region, 'api_key': key}, http=self.http, websocket=self.ws)
            self.assertNotIn(key, str(caught.exception))
        self.http.assert_not_called()

    def test_http_errors_expose_no_upstream_body(self):
        for status, code in [(400, 'invalid_request'), (401, 'auth'), (402, 'credits'),
                             (429, 'limit'), (503, 'rtc_unavailable'), (500, 'create_unconfirmed')]:
            self.http.return_value = status, {'message': KEY + SECRET}
            with self.assertRaises(ViduError) as caught:
                self.create()
            self.assertEqual(caught.exception.code, code)
            self.assertNotIn(KEY, str(caught.exception))
        self.ws.assert_not_called()

    def test_ambiguous_transport_errors_are_sanitized(self):
        session = self.create()
        self.ws.side_effect = OSError(SECRET)
        with self.assertRaises(ViduError) as caught:
            self.client.connect(session)
        self.assertEqual(caught.exception.live_id, LIVE)
        self.assertNotIn(SECRET, str(caught.exception))
        self.ws.side_effect = None
        control = self.client.connect(session)
        self.socket.send = Mock(side_effect=RuntimeError(SECRET))
        with self.assertRaises(ViduError) as failed:
            control.hangup()
        self.assertNotIn(SECRET, str(failed.exception))
        self.http.side_effect = RuntimeError(SECRET)
        self.assertIsNone(self.client.wait_ended(session))

    def test_not_ready_retries_same_connection_then_one_hangup(self):
        self.socket.responses.appendleft({'success': False, 'error_code': 'NOT_READY'})
        session = self.create()
        now = iter(range(1000))
        with patch.object(vidu_api, 'time', SimpleNamespace(monotonic=lambda: next(now))):
            control = self.client.connect(session)
        control.hangup()
        self.assertEqual([f['type'] for f in self.socket.sent], [1, 1, 5])
        self.ws.assert_called_once()
        self.http.assert_called_once()

    def test_cancel_during_init_hangs_up_only_on_accepted_control(self):
        with self.assertRaises(ViduError) as caught:
            self.client.connect(self.create(), should_stop=lambda: True)
        self.assertEqual(caught.exception.code, 'cancelled')
        self.assertEqual([f['type'] for f in self.socket.sent], [1, 5])
        self.assertTrue(self.socket.closed)

    def test_mismatched_or_rejected_handshake_never_enables_control(self):
        for bad in [{'live_id': 'another'}, {'conn_id': 'another'}, {'seq_id': 9}]:
            self.socket.incoming.append({'type': 2, 'seq_id': 2, 'live_id': LIVE, **bad,
                                         'payload': {'conn_init_ack': {'success': True}}})
        self.socket.responses = deque([{'success': 'true', 'error_msg': SECRET}])
        with self.assertRaises(ViduError) as caught:
            self.client.connect(self.create())
        self.assertEqual(caught.exception.code, 'init_rejected')
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual([frame['type'] for frame in self.socket.sent], [1])
        self.assertTrue(self.socket.closed)

    def test_error_and_server_termination_never_expose_transcripts(self):
        control = self.client.connect(self.create())
        self.socket.incoming.append({'type': 103, 'payload': {'error': SECRET}})
        with self.assertRaises(ViduError) as caught:
            control.poll()
        self.assertNotIn(SECRET, str(caught.exception))
        self.socket.incoming.append({'type': 6, 'payload': {'hangup': {'hangup_reason': 'audit_violation'}}})
        with self.assertRaises(ViduError) as ended:
            control.poll()
        self.assertEqual(ended.exception.code, 'audit')
        control.hangup()
        self.assertEqual([frame['type'] for frame in self.socket.sent], [1])

    def test_terminal_state_requires_matching_id_and_ended(self):
        for live, status in [(LIVE, 'ending'), ('another', 'ended')]:
            self.http.return_value = 200, {'live': {'id': live, 'status': status}}
            self.assertIsNone(self.client.wait_ended(LIVE, timeout=0.01))


if __name__ == '__main__':
    unittest.main()
