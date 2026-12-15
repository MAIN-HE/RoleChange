"""Offline session checks. No SDK, network, Windows credentials or real images."""
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from tests import test_application as fixtures
from server import rtc_worker, xmax_session as session
from server.tasks import Tasks


UID = 'private_Example-0123'
KEY = 'uk-synthetic-test-value-123'


def payload(status='CLOSED', uid=UID):
    return {'success': True, 'code': 200, 'data': {
        'status': status, 'sessionUid': uid, 'joinState': {'state': 'CLOSED'}}}


class Query(unittest.TestCase):
    def setUp(self):
        factory = self.enterContext(patch.object(session.requests, 'Session'))
        self.http = factory.return_value.__enter__.return_value
        self.response = self.http.get.return_value.__enter__.return_value
        self.response.status_code = 200
        self.response.iter_content.return_value = [json.dumps(payload()).encode()]
        self.credentials = {'api_key': KEY, 'region': 'cn'}
        self.check = session.SessionCheck(UID, 'cn', session.key_tag(KEY))

    def test_region_auth_redirect_proxy_and_timeout(self):
        for region, host in [('cn', 'cloud.xmax.22duck.cn'), ('global', 'api.xmax.ai')]:
            self.http.get.reset_mock()
            self.http.trust_env = True
            check = session.SessionCheck(UID, region, session.key_tag(KEY))
            self.assertEqual(check.query(dict(self.credentials, region=region)), 'closed')
            self.assertIs(self.http.trust_env, False)
            self.http.get.assert_called_once_with(
                f'https://{host}/open/api/v1/session/{UID}',
                headers={'X-Api-Key': KEY, 'Accept': 'application/json', 'Cache-Control': 'no-cache'},
                timeout=(2, 3), stream=True, allow_redirects=False)
            self.response.iter_content.assert_called_with(8192)
            self.assertNotIn(UID, repr(check))
            self.assertNotIn(KEY, repr(check))

    def test_refuse_missing_rotated_keys_wrong_region_or_bad_id_before_get(self):
        for credentials in [None, {}, dict(self.credentials, region='global'),
                            dict(self.credentials, api_key='uk-rotated')]:
            self.assertEqual(self.check.query(credentials), 'unknown')
        for uid in [None, '', 'a/../b', 'foo?x=1', 'bad\n', '-x', '中', 'a' * 128]:
            check = session.SessionCheck(uid, 'cn', session.key_tag(KEY))
            self.assertEqual(check.query(self.credentials), 'unknown')
        self.http.get.assert_not_called()

    def test_request_timeout_is_not_a_timed_out_session(self):
        self.http.get.side_effect = session.requests.Timeout()
        result = self.check.query(self.credentials)
        self.assertEqual(result, 'query_timeout')
        self.assertNotIn(result, session.ENDED)

    def test_http_rejection_never_consumes_body(self):
        for code in (204, 301, 307, 401, 404, 429, 500):
            self.response.status_code = code
            self.assertEqual(self.check.query(self.credentials), 'unknown')
        self.response.iter_content.assert_not_called()

    def test_response_byte_limit_and_broken_json(self):
        data = json.dumps(payload()).encode().ljust(65536, b' ')
        chunks = [data[i:i+8192] for i in range(0, len(data), 8192)]
        self.response.iter_content.return_value = chunks
        self.assertEqual(self.check.query(self.credentials), 'closed')
        for broken in [chunks + [b' '], [b'{}{}'], [b'\xff'], [b'{']]:
            self.response.iter_content.return_value = broken
            self.assertEqual(self.check.query(self.credentials), 'unknown')

    def test_business_rejection_wrong_uid_and_nonterminal_values(self):
        for value in [None, [], {}, dict(payload(), success=1), dict(payload(), success=False),
                      dict(payload(), code=401), dict(payload(), code='200'), dict(payload(), code=200.0),
                      dict(payload(), data=[]), payload(uid=UID.lower()), payload('CLOSING'),
                      payload('closed'), payload(None), payload(['CLOSED'])]:
            self.response.iter_content.return_value = [json.dumps(value).encode()]
            self.assertEqual(self.check.query(self.credentials), 'unknown')
        for status in ['CLOSED', 'TIMEOUT', 'ACTIVE']:
            self.response.iter_content.return_value = [json.dumps(payload(status)).encode()]
            self.assertEqual(self.check.query(self.credentials), status.lower())


class Lifecycle(unittest.TestCase):
    # Reuse only the fixture, without inheriting or rediscovering unrelated tests.
    def setUp(self):
        # Keep this stub in place through task shutdown even on assertion failures.
        self.request = self.enterContext(patch.object(session, '_request', return_value=payload('ACTIVE')))
        self.api = fixtures.LocalAPI()
        self.addCleanup(self.api.doCleanups)
        self.api.setUp()
        self.client = self.api.client
        self.key = self.api.put_key('xmax')
        self.options = self.api.options('xmax')
        self.check = session.SessionCheck(UID, 'cn', session.key_tag(self.key))

    def stop(self, *, identified=True):
        self.api.video.close.side_effect = rtc_worker.SessionError(
            '模拟本地已释放', unconfirmed=True, check=self.check if identified else None)
        self.assertEqual(self.client.post('/api/start', json=self.options).status_code, 200)
        self.api.wait_for('waiting')
        self.request.assert_not_called()
        self.client.post('/api/stop')

    def test_automatic_terminal_confirmation(self):
        self.request.return_value = payload('TIMEOUT')
        self.stop()
        status = self.api.wait_for('stopped')
        self.assertFalse(status['uncertain'] or status['can_recheck'])
        self.assertEqual(status['cloud_state'], 'timeout')
        self.assertIsNone(self.api.library.get('pending'))
        self.assertEqual(self.client.post('/api/recheck').status_code, 409)
        self.request.assert_called_once()

    def test_active_locks_start_then_closed_unlocks(self):
        self.stop()
        status = self.api.wait_for('error')
        self.assertTrue(status['uncertain'] and status['can_recheck'])
        self.assertEqual(status['cloud_state'], 'active')
        self.assertEqual(self.client.post('/api/start', json=self.options).status_code, 409)
        self.assertEqual(self.client.post('/api/recheck', headers={'x-rolechange': ''}).status_code, 403)
        self.request.return_value = payload()
        state = self.client.post('/api/recheck').json()
        self.assertEqual((state['state'], state['cloud_state']), ('stopped', 'closed'))
        self.assertFalse(state['uncertain'] or state['can_recheck'])
        self.assertIsNone(self.api.library.get('pending'))
        self.assertEqual(self.request.call_count, 2)
        self.api.factory.assert_called_once()

    def test_missing_identity_keeps_guard_until_explicit_acknowledgement(self):
        self.stop(identified=False)
        status = self.api.wait_for('error')
        self.assertTrue(status['uncertain'])
        self.assertFalse(status['can_recheck'])
        self.assertEqual(self.client.post('/api/recheck').status_code, 409)
        self.assertEqual(self.client.post('/api/acknowledge', json={'confirmed': False}).status_code, 422)
        self.assertEqual(self.api.library.get('pending'), 'xmax')
        self.assertEqual(self.client.post('/api/start', json=self.options).status_code, 409)
        self.assertFalse(self.client.post('/api/acknowledge', json={'confirmed': True}).json()['uncertain'])
        self.request.assert_not_called()

    def test_network_failure_redacts_and_restart_preserves_only_guard(self):
        self.request.side_effect = TimeoutError(UID + self.key)
        with self.assertLogs('rolechange', level='INFO') as logs:
            self.stop()
            self.api.wait_for('error')
            response = self.client.post('/api/recheck')
            self.assertEqual(response.json()['cloud_state'], 'unknown')
        self.assertEqual(self.api.library.get('pending'), 'xmax')
        reopened = Tasks(self.api.library, {})
        self.assertTrue(reopened.status()['uncertain'])
        self.assertFalse(reopened.status()['can_recheck'])
        surfaces = [response.content, self.client.get('/api/status').content,
                    str(logs.output).encode(), (self.api.directory / 'rolechange.sqlite3').read_bytes()]
        for value in surfaces:
            self.assertNotIn(self.key.encode(), value)
            self.assertNotIn(UID.encode(), value)

    def test_concurrent_recheck_blocks_second_query_acknowledgement_and_start(self):
        self.stop()
        self.api.wait_for('error')
        entered, release = threading.Event(), threading.Event()

        def held_request(*args):
            entered.set()
            return payload('CLOSED' if release.wait(5) else 'ACTIVE')

        self.request.side_effect = held_request
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.client.post, '/api/recheck')
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.client.post('/api/recheck').status_code, 409)
                self.assertEqual(self.client.post('/api/acknowledge', json={'confirmed': True}).status_code, 409)
                self.assertEqual(self.client.post('/api/start', json=self.options).status_code, 409)
                self.assertEqual(self.api.library.get('pending'), 'xmax')
            finally:
                release.set()
            self.assertEqual(future.result(timeout=3).json()['cloud_state'], 'closed')
        self.assertEqual(self.request.call_count, 2)
        self.assertIsNone(self.api.library.get('pending'))
