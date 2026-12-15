"""Exercise the desktop API through real control logic and an isolated, simulated RTC worker."""
import time
import unittest
from unittest.mock import patch

from server import rtc_worker, vidu_api
from tests import test_application, test_vidu_avatar


class AvatarRoundTrip(unittest.TestCase):
    def test_confirm_receive_and_hangup_one_avatar(self):
        # No HTTP or WS transport is present during the entire fixture lifetime.
        mock_socket = test_vidu_avatar.Socket()
        ws = self.enterContext(patch.object(vidu_api, "connect_websocket", return_value=mock_socket))
        http = self.enterContext(patch.object(vidu_api, "_requests"))
        real_command = rtc_worker._command
        real_session = rtc_worker.VideoSession

        def synthetic(provider, action, directory):
            self.assertEqual((provider, action), ("vidu", "--worker"))
            cmd = real_command(provider, action, directory)
            cmd["args"][4:] = ["tests.test_rtc_worker", "--fixture", provider]
            return cmd

        self.enterContext(patch.object(rtc_worker, "_command", synthetic))
        fixture = test_application.LocalAPI()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.factory.side_effect = real_session
        key = fixture.put_key()
        options = dict(fixture.options(), mode="avatar", camera="", camera_name="", prompt="导览员",
                       avatar_greeting="欢迎来到展馆", avatar_voice="Liora Mira", microphone_consent=True)
        live = dict(id="demo_live_only", model="vidu-s3", resolution="720p", status="waiting", call_mode="video")
        rtc = dict(provider="artc", channel_id="channel", user_id="user", token="token-test",
                   token_expire_at=int(time.time())+100, app_id="app-test")
        http.side_effect = [(200, dict(live=live, rtc=rtc, client_secret="test-only-secret")),
                            (200, {"live": {"id": live["id"], "status":"ended"}})]
        with self.assertLogs("rolechange", level="INFO") as logs:
            self.assertEqual(fixture.client.post("/api/start", json=options).status_code, 200)
            started = fixture.wait_for("running")
        self.assertGreater(started["frames"], 0)
        self.assertEqual(started["mode"], "avatar")
        self.assertEqual((started["width"],started["height"]), (720, 1280))
        fixture.client.post("/api/stop")
        ended = fixture.wait_for("stopped")
        self.assertFalse(ended["uncertain"])
        self.assertIsNone(fixture.library.get("pending"))
        self.assertEqual([call.args[0] for call in http.call_args_list], ["POST","GET"])
        create, query = http.call_args_list
        self.assertTrue(create.args[1].endswith("/live/s_avatar/realtime"))
        self.assertEqual(create.kwargs["body"]["avatar"]["persona"], "导览员")
        self.assertEqual(create.kwargs["body"]["avatar"]["greeting_instruction"], "欢迎来到展馆")
        self.assertEqual(create.kwargs["body"]["avatar"]["voice"], "Liora Mira")
        self.assertEqual(fixture.library.settings().avatar_voice, "Liora Mira")
        self.assertTrue(query.args[1].endswith("/live/v1/lives/demo_live_only"))
        self.assertEqual(ws.call_count, 1)
        self.assertTrue(mock_socket.closed)
        self.assertEqual([item["type"] for item in mock_socket.sent], [1, 5])
        self.assertEqual(mock_socket.sent[-1]["payload"], {})
        self.assertNotIn(key, str(started)+str(ended))
        self.assertNotIn("token-test", str(started)+str(ended))
        self.assertNotIn("Liora Mira", str(started) + str(ended) + str(logs.output) + str(mock_socket.sent))
        fixture.camera.assert_not_called()
        fixture.check_camera.assert_not_called()
