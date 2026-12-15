"""Vidu session checks through fake HTTP and a disposable local API."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import threading
import unittest
from unittest.mock import Mock, patch

import requests

from server import rtc_worker, vidu_api, vidu_avatar, vidu_session
from server.tasks import Tasks
from tests import test_application as fixtures


KEY = "vda_private_test_fixture"
LIVE = "private_Vidu-test.0123"


def receipt(status="ended", live_id=LIVE):
    return {"live": {"status": status, "id": live_id, "private": KEY}}


class Query(unittest.TestCase):
    def setUp(self):
        factory = self.enterContext(patch.object(requests, "Session"))
        self.http = factory.return_value.__enter__.return_value
        self.reply = self.http.request.return_value.__enter__.return_value
        self.reply.status_code = 200
        self.reply.iter_content.return_value = [json.dumps(receipt()).encode()]
        self.check = vidu_session.SessionCheck(LIVE, "cn", "avatar", vidu_session.key_tag(KEY))
        self.credentials = dict(api_key=KEY, region="cn")

    def test_only_one_get_uses_the_original_region_and_mode(self):
        for mode in ("edit", "avatar"):
            for region, host in (("cn", "api.vidu.cn"), ("global", "api.vidu.com")):
                with self.subTest(mode=mode, region=region):
                    self.http.request.reset_mock()
                    check = replace(self.check, mode=mode, region=region)
                    self.assertEqual(check.query(dict(self.credentials, region=region)), "closed")
                    self.http.request.assert_called_once()
                    args, kwargs = self.http.request.call_args
                    self.assertEqual(args, ("GET", f"https://{host}/live/v1/lives/{LIVE}"))
                    self.assertEqual(kwargs["headers"]["Authorization"], ("Token " if mode == "avatar" else "") + KEY)
                    self.assertIsNone(kwargs["json"])
                    self.assertIs(self.http.trust_env, False)
                    self.assertIs(kwargs["allow_redirects"], False)
                    self.assertIs(kwargs["verify"], True)
                    self.assertEqual(kwargs["timeout"], (2, 3))
                    self.assertNotIn(KEY, repr(check))
                    self.assertNotIn(LIVE, repr(check))

    def test_no_lookup_for_wrong_scope_or_untrusted_id(self):
        for fields in ({}, None, dict(self.credentials, api_key="vda_changed"), dict(self.credentials, region="global")):
            self.assertEqual(self.check.query(fields), "unknown")
        for bad in ("", None, "../other", "a?x", "a\n", "中文", "a"*161):
            self.assertEqual(replace(self.check, live_id=bad).query(self.credentials), "unknown")
        for change in (dict(region="custom"), dict(mode="interact"), dict(fingerprint=b"")):
            self.assertEqual(replace(self.check, **change).query(self.credentials), "unknown")
        self.http.request.assert_not_called()

    def test_only_matching_ended_unlocks(self):
        for status in (201, 301, 401, 403, 404, 429, 500):
            self.reply.status_code = status
            self.assertEqual(self.check.query(self.credentials), "unknown")
        self.reply.status_code = 200
        for data in (None, {}, {"live": []}, receipt("ended", LIVE.lower()), receipt("ending"),
                     receipt("prepared"), receipt("waiting"), receipt("active"), receipt("ENDED"),
                     receipt("timeout"), receipt(["ended"])):
            self.reply.iter_content.return_value = [json.dumps(data).encode()]
            self.assertEqual(self.check.query(self.credentials), "unknown")
        self.reply.iter_content.return_value = [json.dumps(receipt()).encode(), b" " * 65536]
        self.assertEqual(self.check.query(self.credentials), "unknown")
        self.http.request.side_effect = requests.ReadTimeout(KEY)
        self.assertEqual(self.check.query(self.credentials), "query_timeout")


class Lifecycle(unittest.TestCase):
    def setUp(self):
        real_session = rtc_worker.VideoSession
        self.http = self.enterContext(patch.object(vidu_api, "_requests"))
        self.ws = self.enterContext(patch.object(vidu_api, "connect_websocket"))
        self.enterContext(patch.object(rtc_worker, "_require_files"))
        self.proc = self.enterContext(patch.object(rtc_worker.subprocess, "Popen", side_effect=AssertionError))
        self.api = fixtures.LocalAPI()
        self.addCleanup(self.api.doCleanups)
        self.api.setUp()
        self.api.factory.side_effect = real_session
        self.client = self.api.client
        self.key = self.api.put_key()
        self.options = dict(self.api.options(), mode="avatar", microphone_consent=True,
                            camera="", camera_name="")

    def tearDown(self):
        self.proc.assert_not_called()
        self.ws.assert_not_called()

    def unconfirmed(self, mode="avatar"):
        # A response with a live ID but incomplete RTC metadata must still be
        # checked. The initial close query cannot confirm it yet.
        self.http.side_effect = [(200, {"live": {"id": LIVE}}), (404, {})]
        options = self.options if mode == "avatar" else self.api.options()
        self.assertEqual(self.client.post("/api/start", json=options).status_code, 200)
        state = self.api.wait_for("error")
        self.assertTrue(state["uncertain"] and state["can_recheck"])
        self.assertEqual(self.api.library.get("pending"), "vidu")
        self.assertEqual([c.args[0] for c in self.http.call_args_list], ["POST", "GET"])
        self.assertEqual(self.client.post("/api/start", json=self.options).status_code, 409)
        self.http.side_effect = None

    def test_recheck_pins_account_active_and_timeout_until_same_live_ended(self):
        self.unconfirmed()
        for fields in ({"api_key": KEY}, {"api_key": self.key, "region": "global"}):
            self.assertEqual(self.client.put("/api/vidu/config", json=fields).status_code, 200)
            self.assertTrue(self.client.post("/api/recheck").json()["uncertain"])
        self.assertEqual(self.http.call_count, 2)
        self.client.put("/api/vidu/config", json=dict(api_key=self.key, region="cn"))
        self.http.side_effect = [(200, receipt("waiting")), (200, receipt("prepared")), (200, receipt("on_live")),
                                 (200, receipt("ending")), requests.Timeout(LIVE + self.key),
                                 (200, receipt("ended", "another")), (200, receipt())]
        for transition in ("unknown", "unknown", "active", "unknown", "query_timeout", "unknown", "closed"):
            state = self.client.post("/api/recheck").json()
            self.assertEqual(state["cloud_state"], transition)
            self.assertEqual("仍在运行" in state["error"], transition == "active")
            pending = transition != "closed"
            self.assertEqual((state["uncertain"], state["can_recheck"]), (pending, pending))
            self.assertEqual(self.api.library.get("pending"), "vidu" if pending else None)
            self.assertEqual(self.http.call_args.kwargs["headers"]["Authorization"], "Token " + self.key)
        self.assertEqual(state["state"], "stopped")
        self.assertEqual(self.client.post("/api/recheck").status_code, 409)
        self.assertEqual([c.args[0] for c in self.http.call_args_list], ["POST"] + ["GET"]*8)
        self.api.factory.assert_called_once()

    def test_missing_id_never_retries_or_auto_unlocks(self):
        self.http.side_effect = requests.ReadTimeout(self.key)
        self.assertEqual(self.client.post("/api/start", json=self.options).status_code, 200)
        state = self.api.wait_for("error")
        self.assertTrue(state["uncertain"])
        self.assertFalse(state["can_recheck"])
        self.assertIn("无法自动核实", state["error"])
        self.assertEqual(self.client.post("/api/recheck").status_code, 409)
        self.assertEqual(self.client.post("/api/start", json=self.options).status_code, 409)
        self.assertEqual(self.client.post("/api/acknowledge", json={"confirmed": False}).status_code, 422)
        self.assertEqual(self.api.library.get("pending"), "vidu")
        self.assertFalse(self.client.post("/api/acknowledge", json={"confirmed": True}).json()["uncertain"])
        self.http.assert_called_once()

    def test_editing_recheck_cannot_leak_or_survive_restart(self):
        with self.assertLogs("rolechange", level="INFO") as logs:
            self.unconfirmed("edit")
            self.http.side_effect = requests.Timeout(self.key + LIVE)
            state = self.client.post("/api/recheck").json()
        self.assertEqual(self.http.call_args.kwargs["headers"]["Authorization"], self.key)
        reopened = Tasks(self.api.library, {})
        self.assertTrue(reopened.status()["uncertain"])
        self.assertFalse(reopened.status()["can_recheck"])
        for secret in (self.key, LIVE, vidu_session.key_tag(self.key).hex()):
            self.assertNotIn(secret, str(state) + str(logs.output) + repr(self.api.tasks._check))
            self.assertNotIn(secret.encode(), (self.api.directory / "rolechange.sqlite3").read_bytes())
        self.client.post("/api/acknowledge", json={"confirmed": True})
        self.assertIsNone(self.api.tasks._check)
        self.assertEqual(self.client.post("/api/recheck").status_code, 409)

    def test_recheck_and_manual_confirmation_are_exclusive(self):
        self.unconfirmed()
        waiting, resume = threading.Event(), threading.Event()

        def slow_get(*args, **kwargs):
            waiting.set()
            return 200, receipt("ended" if resume.wait(5) else "waiting")

        self.http.side_effect = slow_get
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.client.post, "/api/recheck")
            try:
                self.assertTrue(waiting.wait(2))
                self.assertEqual(self.client.post("/api/recheck").status_code, 409)
                self.assertEqual(self.client.post("/api/acknowledge", json={"confirmed": True}).status_code, 409)
                self.assertEqual(self.client.post("/api/start", json=self.options).status_code, 409)
            finally:
                resume.set()
            self.assertEqual(future.result(timeout=3).json()["cloud_state"], "closed")
        self.assertEqual(self.http.call_count, 3)

    def test_avatar_stages_and_cancellation_during_creation(self):
        for cancel in (False, True):
            stages = []

            def create(*args, **kwargs):
                stages.append(self.api.tasks.status()["stage"])
                if cancel:
                    self.api.tasks.stop()
                return Mock(live_id=LIVE)

            def connect(*args, **kwargs):
                stages.append(self.api.tasks.status()["stage"])
                if not cancel:
                    self.api.tasks.stop()
                raise vidu_api.ViduError("cancelled", "已停止。", live_id=LIVE)

            self.http.return_value = 200, receipt()
            with patch.object(vidu_avatar.ViduAvatarClient, "create", side_effect=create), \
                    patch.object(vidu_avatar.ViduAvatarClient, "connect", side_effect=connect):
                self.assertEqual(self.client.post("/api/start", json=self.options).status_code, 200)
                state = self.api.wait_for("stopped")
            self.assertEqual(stages, ["正在创建数字人会话", "" if cancel else "正在连接数字人"])
            self.assertFalse(state["uncertain"] or state["can_recheck"])
            self.assertIsNone(self.api.library.get("pending"))
            self.assertEqual(self.http.call_args.args[0], "GET")

    def test_cancelled_creation_with_late_id_and_close_timeout_can_still_be_checked(self):
        def late_receipt(*args, **kwargs):
            self.api.tasks.stop()
            return Mock(live_id=LIVE)

        with patch.object(vidu_avatar.ViduAvatarClient, "create", side_effect=late_receipt) as create, \
                patch.object(vidu_avatar.ViduAvatarClient, "connect",
                             side_effect=vidu_api.ViduError("cancelled", "已停止。", live_id=LIVE)), \
                patch.object(vidu_avatar.ViduAvatarClient, "wait_ended", side_effect=requests.Timeout) as wait:
            self.assertEqual(self.client.post("/api/start", json=self.options).status_code, 200)
            state = self.api.wait_for("error")
            self.assertTrue(state["uncertain"] and state["can_recheck"])
            wait.assert_called_once_with(LIVE, timeout=6)
            self.http.assert_not_called()
            self.http.return_value = 200, receipt()
            self.assertEqual(self.client.post("/api/recheck").json()["cloud_state"], "closed")
            self.assertIsNone(self.api.library.get("pending"))
            create.assert_called_once()
            self.http.assert_called_once()
            self.assertEqual(self.http.call_args.args[0], "GET")

    def test_shutdown_budget_is_longer_only_for_avatar(self):
        for provider, mode, seconds in (("vidu", "edit", 50), ("vidu", "avatar", 90), ("xmax", "edit", 50)):
            tasks = Tasks(self.api.library, {})
            tasks._state.update(provider=provider, mode=mode)
            tasks._thread = Mock()
            tasks.shutdown()
            tasks._thread.join.assert_called_once_with(seconds)
