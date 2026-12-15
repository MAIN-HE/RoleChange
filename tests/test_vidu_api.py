"""Isolated credential/config and Vidu protocol checks. No cloud calls."""

from collections import deque
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI
from fastapi.testclient import TestClient
import requests

from server import rtc_worker, vidu_api
from server.vidu_api import ViduClient, ViduError
from server.vidu_config import ViduConfigService, create_router


KEY = "vda_mock_saved_secret"
TOKEN = "test_private_rtc_token"
LIVE_ID = "live_s3_test"


class MemoryStore:
    def __init__(self):
        self.values = {}

    def read(self, target):
        return self.values.get(target)

    def write(self, target, value):
        self.values[target] = value

    def delete(self, target):
        self.values.pop(target, None)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = MemoryStore()
        self.data_dir = Path(directory.name)
        self.service = ViduConfigService(data_dir=self.data_dir, store=self.store)
        app = FastAPI()
        app.include_router(create_router(self.service))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_write_only_credentials_and_blank_preserves(self):
        self.assertEqual(self.client.get("/api/vidu/config").json(),
                         {"configured": False, "storage_available": True, "region": "cn"})
        saved = self.client.put("/api/vidu/config", json={"api_key": KEY, "region": "cn"})
        changed = self.client.put("/api/vidu/config", json={"api_key": "", "region": "global"})
        for response in (saved, changed, self.client.get("/api/vidu/config")):
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertNotIn(KEY, response.text)
            self.assertNotIn("key_hint", response.json())
        self.assertEqual(self.service.resolve_credentials(), {"api_key": KEY, "region": "global"})

    def test_rejects_bad_input_without_echo(self):
        for payload in ({"api_key": KEY, "region": "https://other.example"},
                        {"api_key": KEY + "\r\nX-Secret: test"},
                        {"api_key": KEY, "url": "https://other.example"},
                        {"api_key": KEY, "region": "x" * 9000}):
            with self.subTest(case=list(payload)):
                response = self.client.put("/api/vidu/config", json=payload)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(KEY, response.text)
        self.assertEqual(self.store.values, {})

    def test_instance_scoping_and_remove(self):
        self.client.put("/api/vidu/config", json={"api_key": KEY})
        other = ViduConfigService(data_dir=self.data_dir / "second", store=self.store)
        self.assertIsNone(other.resolve_credentials())
        self.assertNotEqual(self.service.target, other.target)
        self.assertFalse(self.client.delete("/api/vidu/config").json()["configured"])
        self.assertIsNone(self.service.resolve_credentials())


class FakeVideoControl:
    def __init__(self, url, options, initial_not_ready=False):
        self.url = url
        self.conn_id = parse_qs(urlsplit(url).query)["conn_id"][0]
        self.options = options
        self.initial_not_ready = initial_not_ready
        self.sent = []
        self.incoming = deque()
        self.closed = False

    def send(self, wire):
        frame = json.loads(wire)
        self.sent.append(frame)
        if frame["type"] == 1:
            ack = {"success": not self.initial_not_ready}
            if self.initial_not_ready:
                ack["error_code"] = "NOT_READY"
                self.initial_not_ready = False
            self.incoming.append({"type": 2, "live_id": LIVE_ID, "conn_id": self.conn_id,
                                  "seq_id": frame["seq_id"] + 1,
                                  "payload": {"conn_init_ack": ack}})

    def recv(self, timeout):
        if self.incoming:
            return json.dumps(self.incoming.popleft())
        time.sleep(timeout)
        raise TimeoutError

    def close(self):
        self.closed = True


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.sockets = []
        self.response = {"live": {"id": LIVE_ID, "model": "vidu-s3", "resolution": "720p"},
                         "client_secret": "PRIVATE_WS_SECRET", "render_uid": "render_s3",
                         "rtc": {"provider": "artc", "app_id": "app_s3", "channel_id": "room_s3",
                                 "user_id": "capture_s3", "token": TOKEN,
                                 "token_expire_at": str(int(time.time()) + 1000)}}
        self.status = 200
        self.transport_failure = None
        self.initial_not_ready = False
        self.client = ViduClient({"api_key": KEY, "region": "cn"}, http=self.http, websocket=self.websocket)

    def http(self, method, url, **options):
        self.requests.append((method, url, options))
        if self.transport_failure is not None:
            raise self.transport_failure
        return self.status, self.response

    def websocket(self, url, **options):
        socket = FakeVideoControl(url, options, self.initial_not_ready)
        self.sockets.append(socket)
        return socket

    def test_create_uses_s3_once_without_forwarding_secrets_to_messages(self):
        session = self.client.create("将人物替换为 <Image1> 中的角色", ["data:image/png;base64,aW1n"])
        self.assertEqual((session.live_id, session.render_uid, session.rtc["token"]), (LIVE_ID, "render_s3", TOKEN))
        self.assertNotIn(TOKEN, repr(session))
        self.assertEqual(len(self.requests), 1)
        method, address, options = self.requests[0]
        self.assertEqual((method, address), ("POST", "https://api.vidu.cn/live/v1/streams"))
        self.assertEqual(options["headers"]["Authorization"], KEY)
        self.assertEqual(options["body"]["model"], "vidu-s3")
        self.assertEqual(options["body"]["managed_rtc"], {"provider": "artc"})
        self.assertNotIn("editing_type", options["body"])
        self.assertNotIn("rtmp_urls", options["body"])

    def test_connection_only_retries_initialization_on_the_same_session(self):
        self.initial_not_ready = True
        session = self.client.create("使用角色参考图")
        control = self.client.connect(session, timeout=4)
        socket = self.sockets[0]
        self.assertNotIn("client_secret", socket.url)
        self.assertNotIn(KEY, socket.url)
        self.assertEqual(socket.options["additional_headers"], {"Authorization": KEY})
        self.assertTrue(socket.options["logger"].disabled)
        control.hangup()
        control.hangup()
        control.close()
        self.assertTrue(socket.closed)
        self.assertEqual([frame["type"] for frame in socket.sent], [1, 1, 5])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(socket.sent[-1]["payload"], {"hangup": {"hangup_reason": "user_hangup"}})

    def test_remote_audit_and_mismatched_events(self):
        control = self.client.connect(self.client.create("换角色"))
        socket = self.sockets[0]
        socket.incoming.append({"type": 6, "live_id": "old_live"})
        self.assertIsNone(control.poll())
        socket.incoming.append({"type": 6, "payload": {"hangup": {"hangup_reason": "audit_violation"}}})
        with self.assertRaises(ViduError) as ended:
            control.poll()
        self.assertEqual(ended.exception.code, "audit")

    def test_unknown_create_returns_traceable_error_without_retry(self):
        self.transport_failure = requests.Timeout(KEY)
        with self.assertRaises(ViduError) as error:
            self.client.create("换角色")
        self.assertEqual(error.exception.code, "create_unconfirmed")
        self.assertTrue(error.exception.request_id)
        self.assertNotIn(KEY, str(error.exception))
        self.assertEqual(len(self.requests), 1)

    def test_mismatched_rtc_identity_cannot_proceed(self):
        self.response["render_uid"] = self.response["rtc"]["user_id"]
        with self.assertRaises(ViduError) as error:
            self.client.create("换角色")
        self.assertEqual(error.exception.live_id, LIVE_ID)
        self.assertEqual(error.exception.code, "create_unconfirmed")
        self.assertFalse(self.sockets)

    def test_reported_charge_requires_a_terminal_matching_response(self):
        self.response = {"live": {"id": LIVE_ID, "status": "ended", "close_reason": "user_end",
                                  "billed_seconds": "7", "credits_cost": 7, "unused": TOKEN}}
        result = self.client.wait_ended(LIVE_ID)
        self.assertEqual(result, {"status": "ended", "close_reason": "user_end",
                                  "billed_seconds": 7, "credits_cost": 7})
        self.assertEqual(self.requests[0][1], "https://api.vidu.cn/live/v1/lives/" + LIVE_ID)
        self.response["live"]["status"] = "ending"
        self.assertIsNone(self.client.wait_ended(LIVE_ID, timeout=0.02))

    def test_terminal_messages_use_only_confirmed_whitelisted_fields(self):
        for reason, expected in (("credit_insufficient", "积分不足"), ("audit_violation", "审核"),
                                 ("timeout", "超时"), ("client_reconnect_timeout", "客户端重连"),
                                 ("client_disconnect_before_ready", "就绪前"),
                                 ("render_ready_timeout", "渲染服务就绪"),
                                 ("render_reconnect_timeout", "渲染服务重连")):
            with self.subTest(reason=reason):
                self.response = {"live": {"id": LIVE_ID, "status": "ended", "close_reason": reason}}
                self.assertIn(expected, vidu_api.editing_end_message(self.client.wait_ended(LIVE_ID)))
        self.response["live"]["id"] = "another_live"
        self.assertIsNone(self.client.wait_ended(LIVE_ID, timeout=0.02))
        with self.assertNoLogs("rolechange"):
            self.assertFalse(vidu_api.editing_end_message({"status": "ending", "close_reason": "timeout"}))
        for reason, seconds in ((TOKEN, KEY), ({"secret": TOKEN}, True), (None, -1), ([], 10**20)):
            self.response = {"live": {"id": LIVE_ID, "status": "ended", "close_reason": reason,
                                      "billed_seconds": seconds, "credits_cost": 12345}}
            with self.assertLogs("rolechange", level="INFO") as logs:
                usage = self.client.wait_ended(LIVE_ID)
                self.assertNotIn("close_reason", usage)
                self.assertFalse(vidu_api.editing_end_message(usage))
            self.assertEqual([r.getMessage() for r in logs.records],
                             ["vidu ended close_reason=unknown billed_seconds=-"])

    def test_remote_hangup_uses_matching_receipt_and_preserves_stop_audit_and_pending(self):
        # Use the real start/monitor/close state machine. All transports, SDK
        # processes, credentials and devices are local test doubles.
        from tests.test_application import LocalAPI
        session = rtc_worker.VideoSession
        self.enterContext(patch.object(rtc_worker, "_require_files"))
        proc = self.enterContext(patch.object(rtc_worker.subprocess, "Popen")).return_value
        proc.poll.return_value = None
        proc.stdout.readline.return_value = b""
        http = self.enterContext(patch.object(vidu_api, "_requests"))
        ws = self.enterContext(patch.object(vidu_api, "connect_websocket"))
        api = LocalAPI()
        self.addCleanup(api.doCleanups)
        api.setUp()
        api.factory.side_effect = session
        key = api.put_key()
        options = api.options()
        for event, reason, expected in (
                ("init", "internal_render_error", "渲染服务发生内部错误"),
                ("hangup", "render_internal_error", "渲染服务发生内部错误"),
                ("lost", "internal_render_error", "渲染服务发生内部错误"),
                ("hangup", "audit_violation", "内容审核"),
                ("audit", "internal_render_error", "内容审核"),
                ("hangup", TOKEN, "Vidu 已结束角色替换会话"),
                ("stop", "internal_render_error", ""),
                ("unconfirmed", "internal_render_error", "待确认")):
            with self.subTest(event=event, reason=reason):
                cause = "audit_violation" if event == "audit" else KEY
                hangup = {"type": 6, "payload": {"hangup": {"hangup_reason": cause}}}

                def connect(url, **options):
                    socket = self.websocket(url, **options)
                    if event == "init":
                        socket.incoming.append(hangup)
                    return socket

                ws.side_effect = connect
                http.reset_mock()
                live = dict(id=LIVE_ID, status="ended", close_reason=reason, billed_seconds="0",
                            credits_cost=12345, secret=TOKEN)
                http.side_effect = [(200, self.response), (404 if event == "unconfirmed" else 200, {"live": live})]
                with self.assertLogs("rolechange", level="INFO") as logs:
                    self.assertEqual(api.client.post("/api/start", json=options).status_code, 200)
                    if event != "init":
                        api.wait_for("waiting")
                        if event == "stop":
                            api.client.post("/api/stop")
                        elif event == "lost":
                            self.sockets[-1].recv = Mock(side_effect=OSError(TOKEN))
                        else:
                            self.sockets[-1].incoming.append(hangup)
                    state = api.wait_for("error" if expected else "stopped")
                self.assertEqual([c.args[0] for c in http.call_args_list], ["POST", "GET"])
                self.assertTrue(self.sockets[-1].closed)
                if expected:
                    self.assertIn(expected, state["error"])
                else:
                    self.assertEqual(state["error"], "")
                self.assertEqual(state["uncertain"], event == "unconfirmed")
                self.assertEqual(api.library.get("pending"), "vidu" if state["uncertain"] else None)
                combined = str(logs.output) + str(state)
                for hidden in (key, KEY, TOKEN, LIVE_ID, "12345", "PRIVATE_WS_SECRET"):
                    self.assertNotIn(hidden, combined)
                if event == "unconfirmed":
                    self.assertNotIn("close_reason=", combined)
                    self.assertNotIn("渲染服务", state["error"])
                    self.assertEqual(api.client.post("/api/start", json=options).status_code, 409)
                elif reason != TOKEN:
                    self.assertIn(f"close_reason={reason} billed_seconds=0", combined)


if __name__ == "__main__":
    unittest.main()
