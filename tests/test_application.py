"""Offline tests: overwrite no real settings, never open a camera, never use a provider."""
import io
import secrets
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from server import devices, rtc_worker
from server.app import create_app
from server.library import Library, PublicError, Settings
from server.tasks import Tasks, StartupClock
from server import xmax_media
from server.vidu_config import ViduConfigService
from server.xmax_config import XmaxConfigService
from server.role_provider_config import ConfigInput
from tests.test_vidu_api import MemoryStore


def sample(fmt="PNG", size=(64, 64), rotate=False):
    data = io.BytesIO()
    image = Image.new("RGB", size, (80, 160, 100))
    opts = {}
    if rotate:
        exif = Image.Exif()
        exif[274] = 6
        opts["exif"] = exif
    image.save(data, fmt, **opts)
    return data.getvalue()


class StartupTests(unittest.TestCase):
    def test_full_wait_budget_begins_after_upload_review_and_join(self):
        clock = StartupClock("xmax", 45)
        # No sleeping or cloud I/O. A valid slow upload must outlive the old 45 s total.
        for now, stage, percent in [(0, 0, -1), (3, 1, -1), (5, 2, -1), (8, 3, -1),
                                    (17, 4, 0), (48, 4, 55), (66, 5, 100), (118, 5, 100),
                                    (135, 6, -1), (192, 6, -1)]:
            state = clock.observe(now, stage, percent)
            self.assertEqual(state["state"], "starting")
            self.assertEqual(state["progress"], percent)
        self.assertEqual(clock.observe(193, 7, -1)["stage_elapsed"], 0)
        self.assertEqual(clock.observe(237.99, 7, -1)["state"], "waiting")
        with self.assertRaisesRegex(PublicError, "首帧超时"):
            clock.observe(238, 7, -1)

    def test_specific_stage_deadlines_and_stalled_upload(self):
        for phase, duration in enumerate(xmax_media.STAGE_LIMITS):
            with self.subTest(stage=phase):
                clock = StartupClock("xmax", 45)
                clock.observe(0, phase, -1)
                with self.assertRaises(PublicError) as caught:
                    clock.observe(duration, phase, -1)
                self.assertNotIn("首帧", str(caught.exception))
        clock = StartupClock("xmax", 45)
        clock.observe(1, 4, 32)
        clock.observe(60, 4, 40)
        self.assertEqual(clock.observe(120, 4, 40)["stage_elapsed"], 119)
        with self.assertRaisesRegex(PublicError, "上传超时"):
            clock.observe(130, 4, 40)

    def test_diagnostics_distinguish_storage_and_auth(self):
        self.assertIn("403", xmax_media.message(-4, -18, stage=4, http=403))
        self.assertNotIn("API Key", xmax_media.message(-4, -18, stage=4, http=403))
        self.assertIn("鉴权", xmax_media.message(-4, -4, stage=3, http=401))
        self.assertIn("安全校验", xmax_media.message(-4, -6, stage=5))


class VaultTests(unittest.TestCase):
    def test_real_windows_vault_two_disposable_targets(self):
        with tempfile.TemporaryDirectory() as d:
            vidu = ViduConfigService(data_dir=d)
            xmax = XmaxConfigService(data_dir=d)
            self.assertNotEqual(vidu.target, xmax.target)
            self.assertTrue(vidu.target.startswith("RoleChange/Video/"))
            self.assertIsNone(vidu.resolve_credentials())
            self.assertIsNone(xmax.resolve_credentials())
            try:
                v = "vda_" + secrets.token_hex(15)
                x = "uk-" + secrets.token_hex(15)
                vidu.save(ConfigInput(api_key=v, region="global"))
                self.assertIsNone(xmax.resolve_credentials())
                xmax.save(ConfigInput(api_key=x))
                self.assertEqual(ViduConfigService(data_dir=d).resolve_credentials()["api_key"], v)
                self.assertEqual(xmax.resolve_credentials()["api_key"], x)
                self.assertFalse(list(Path(d).rglob("*")))
                vidu.delete()
                self.assertTrue(xmax.status()["configured"])
            finally:
                vidu.delete()
                xmax.delete()
            self.assertIsNone(vidu.resolve_credentials())
            self.assertIsNone(xmax.resolve_credentials())


class LocalAPI(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.directory = Path(directory.name)
        self.addCleanup(directory.cleanup)
        self.token = secrets.token_hex(32)
        self.store = MemoryStore()
        self.app = create_app(self.directory, self.token, "testserver", store=self.store)
        self.library = self.app.state.library
        self.tasks = self.app.state.tasks
        self.addCleanup(self.library.close)
        self.client = TestClient(self.app, headers={"x-rolechange": self.token})
        self.addCleanup(self.client.close)
        self.probe = self.enterContext(patch.object(rtc_worker, "probe"))
        self.camera = self.enterContext(patch.object(devices, "preflight_camera", return_value="Mock input"))
        self.check_camera = self.enterContext(patch.object(devices, "require_camera", return_value="Mock input"))
        self.output = self.enterContext(patch.object(devices, "require_output", return_value="Mock output"))
        self.factory = self.enterContext(patch.object(rtc_worker, "VideoSession"))
        self.video = self.factory.return_value
        self.video.size = (1280, 720)
        self.video.check.return_value = 0
        self.video.startup.return_value = (7, -1)
        self.video.preview.return_value = b"preview"
        self.addCleanup(self.tasks.shutdown)

    def put_key(self, provider="vidu"):
        secret = ("vda_" if provider == "vidu" else "uk-") + secrets.token_hex(12)
        result = self.client.put(f"/api/{provider}/config", json={"region": "cn", "api_key": secret})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertNotIn(secret, result.text)
        return secret

    def upload(self, data=None):
        result = self.client.post("/api/assets", files={"file": ("测试.jpg", data or sample(), "image/jpeg")})
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()

    def options(self, provider="vidu"):
        return dict(provider=provider, camera="example-id", camera_name="Mock input",
                    image_id=self.upload()["id"], output="Mock output", prompt="保留背景", consent=True)

    def wait_for(self, state):
        until = time.monotonic() + 4
        while time.monotonic() < until:
            if (current := self.tasks.status())["state"] == state:
                return current
            time.sleep(0.02)
        self.fail(f"Expected {state}, got {self.tasks.status()}")

    def test_private_boundary_and_error_redaction(self):
        for headers in [{"x-rolechange": ""}, {"x-rolechange": "other"}, {"origin": "http://untrusted"},
                        {"host": "example.com"}]:
            self.assertEqual(self.client.get("/api/status", headers=headers).status_code, 403)
        self.assertEqual(self.client.get("/openapi.json").status_code, 404)
        secret = "vda_" + secrets.token_hex(20)
        for path in ("/api/xmax/config", "/api/settings"):
            result = self.client.put(path, json={"api_key": secret})
            self.assertGreaterEqual(result.status_code, 400)
            self.assertNotIn(secret, result.text)
        self.assertFalse(self.store.values)
        self.assertNotIn(secret.encode(), (self.directory / "rolechange.sqlite3").read_bytes())

    def test_xmax_capabilities_are_separate_from_credentials(self):
        endpoint = "/api/xmax/config"
        secret = "uk-" + secrets.token_hex(12)
        for method, data in [("GET", None), ("PUT", {"api_key": secret}), ("DELETE", None)]:
            response = self.client.request(method, endpoint, json=data)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(secret, response.text)
            config = response.json()
            self.assertEqual(config["model"], "x2.2")
            self.assertEqual(config["models"], ["x2.2", "x2.2-flash"])
            self.assertIs(config["manual_quality"], True)
            self.assertEqual(config["sdk_version"], "2.2.1")
            self.assertIs(config["adaptive_quality"], True)
            self.assertIs(config["media_ready"], True)
        for override in [{"model": "x2.1"}, {"adaptive_quality": False}]:
            result = self.client.put(endpoint, json={"api_key": secret, **override})
            self.assertEqual(result.status_code, 400)
            self.assertNotIn(secret, result.text)
        self.assertFalse(self.store.values)
        self.assertNotIn("adaptive_quality", self.client.get("/api/vidu/config").json())
        self.camera.assert_not_called()
        self.factory.assert_not_called()

    def test_configured_without_capture_or_network(self):
        key = self.put_key()
        self.put_key("xmax")
        self.assertEqual(len(self.store.values), 2)
        self.client.delete("/api/xmax/config")
        self.assertFalse(self.client.get("/api/xmax/config").json()["configured"])
        self.assertTrue(self.client.get("/api/vidu/config").json()["configured"])
        self.assertNotIn(key.encode(), (self.directory / "rolechange.sqlite3").read_bytes())
        self.assertEqual(self.client.get("/api/preview").status_code, 204)
        self.assertEqual(self.client.post("/api/start", json={"consent": False}).status_code, 422)
        self.assertEqual(self.client.post("/api/start", json={}).status_code, 422)
        self.camera.assert_not_called()
        self.factory.assert_not_called()

    def test_prompt_persistence_and_device_selection(self):
        settings = self.client.get("/api/settings").json()
        self.assertEqual(settings["camera"], "")
        settings.update(provider="xmax", camera="previous-id", camera_name="Unavailable",
                        resolution="1080p", prompt="🪐" * 1800)
        result = self.client.put("/api/settings", json=settings)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["resolution"], "1080p")
        self.client.put("/api/settings", json={"preview": False})
        self.assertEqual(self.library.settings().camera, "previous-id")
        self.assertEqual(self.library.settings().prompt, settings["prompt"])
        settings["prompt"] += "x"
        self.assertEqual(self.client.put("/api/settings", json=settings).status_code, 422)
        self.camera.assert_not_called()

    def test_xmax_legacy_settings_defaults_and_saved_manual_choices(self):
        self.library.put("settings", {"provider": "xmax", "resolution": "720p"})
        settings = self.client.get("/api/settings").json()
        self.assertEqual((settings["xmax_model"], settings["xmax_adaptive"]), ("x2.2", True))
        settings.update(xmax_model="x2.2-flash", xmax_adaptive=False, xmax_uplink=3,
                        xmax_downlink=5, resolution="1080p")
        self.assertEqual(self.client.put("/api/settings", json=settings).json(), settings)
        reopened = Library(self.directory)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.settings().model_dump(), settings)
        self.put_key("xmax")
        start = {**self.options("xmax"), **{k: v for k, v in settings.items()
                                           if k.startswith("xmax_") or k == "resolution"}}
        self.client.post("/api/start", json=start)
        state = self.wait_for("waiting")
        self.assertEqual(state["xmax_model"], "x2.2-flash")
        for k in ("resolution", "xmax_model", "xmax_adaptive", "xmax_uplink", "xmax_downlink"):
            self.assertEqual(self.factory.call_args.kwargs[k], settings[k])
        self.assertEqual(self.client.put("/api/settings", json={**settings, "xmax_adaptive": True}).status_code, 409)
        self.client.post("/api/stop")
        self.wait_for("stopped")

    def test_xmax_invalid_options_rejected_before_start(self):
        start = self.options("xmax")
        for key, value in [("xmax_model", "x2.1"), ("xmax_model", "unknown"), ("xmax_adaptive", 1),
                           ("xmax_uplink", 0), ("xmax_downlink", 6), ("xmax_downlink", False),
                           ("xmax_uplink", "3"), ("resolution", "4k")]:
            with self.subTest(key=key, value=value):
                self.assertEqual(self.client.put("/api/settings", json={key: value}).status_code, 422)
                self.assertEqual(self.client.post("/api/start", json={**start, key: value}).status_code, 422)
        self.camera.assert_not_called()
        self.factory.assert_not_called()

    def test_selected_assets_uses_only_saved_ids_and_no_image_io(self):
        endpoint = "/api/assets/selected"
        current = self.upload(sample(size=(48, 40)))
        draft = self.upload(sample(size=(52, 40)))
        history = self.upload(sample(size=(56, 40)))
        self.assertEqual(self.client.get(endpoint, headers={"x-rolechange": ""}).status_code, 403)
        self.assertEqual(self.client.get(endpoint).json(), [])
        prefs = dict(image_id=current["id"], drafts={"avatar": {"image_id": draft["id"]}})
        self.assertEqual(self.client.put("/api/settings", json=prefs).status_code, 200)
        queries = []
        self.library._db.set_trace_callback(queries.append)
        try:
            with patch.object(self.library, "assets", side_effect=AssertionError), \
                    patch.object(Path, "open", side_effect=AssertionError), \
                    patch.object(Image, "open", side_effect=AssertionError):
                response = self.client.get(endpoint, params={"image_id": history["id"]})
        finally:
            self.library._db.set_trace_callback(None)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [current, draft])
        self.assertEqual(response.headers["cache-control"], "no-store")
        lookups = [q for q in queries if "FROM images" in q]
        self.assertEqual(len(lookups), 2)
        for sql in lookups:
            plan = self.library._db.execute("EXPLAIN QUERY PLAN " + sql).fetchone()
            self.assertIn("SEARCH images USING INDEX", plan["detail"])
        self.assertCountEqual(self.client.get("/api/assets").json(), [history, draft, current])
        self.camera.assert_not_called()
        self.probe.assert_not_called()
        self.factory.assert_not_called()

    def test_selected_assets_deduplicates_and_ignores_missing_rows(self):
        image = self.upload()
        for active, saved, expected in ((image["id"], image["id"], [image]),
                                         ("", image["id"], [image]), ("a"*64, image["id"], [image]),
                                         (image["id"], "b"*64, [image]), ("", "b"*64, [])):
            settings = dict(mode="avatar", image_id=active, drafts={"edit": {"image_id": saved}})
            self.assertEqual(self.client.put("/api/settings", json=settings).status_code, 200)
            self.assertEqual(self.client.get("/api/assets/selected").json(), expected)

    def test_image_variants_rotation_padding_dedup_and_remove(self):
        for fmt in ("PNG", "JPEG", "WEBP"):
            data = sample(fmt, (2400, 240), rotate=fmt == "JPEG")
            record = self.upload(data)
            self.assertEqual(record["size"], len(data))
            self.assertEqual(self.upload(data)["id"], record["id"])
            thumb = self.client.get(record["url"])
            self.assertEqual(thumb.headers["content-type"], "image/png")
            for provider in ("vidu", "xmax"):
                with Image.open(io.BytesIO(self.library.reference(record["id"], provider))) as img:
                    self.assertEqual(img.size, (384, 1536) if fmt == "JPEG" else (1536, 384))
                    self.assertFalse(img.getexif())
        self.assertEqual(len(self.client.get("/api/assets").json()), 3)
        self.client.put("/api/settings", json={"image_id": record["id"]})
        self.assertEqual(self.client.delete(record["url"]).status_code, 204)
        self.assertFalse(self.library.settings().image_id)
        self.assertEqual(self.client.get(record["url"]).status_code, 404)

    def test_image_rejections_and_separate_submission_limit(self):
        for data in (b"not a jpeg", sample("GIF"), sample()[:20]):
            self.assertEqual(self.client.post("/api/assets", files={"file": ("photo.png", data)}).status_code, 422)
        for setting in ("MAX_PIXELS", "MAX_IMAGE_BYTES"):
            with patch("server.library." + setting, 10):
                self.assertEqual(self.client.post("/api/assets", files={"file": ("photo.png", sample())}).status_code, 422)
        digest = self.upload()["id"]
        with patch.dict("server.library.SUBMISSION_LIMITS", {"xmax": 5}):
            with self.assertRaises(PublicError):
                self.library.reference(digest, "xmax")
            self.assertTrue(self.library.reference(digest, "vidu"))
        path = self.library.folder / digest
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with self.assertRaisesRegex(PublicError, "校验"):
            self.library.reference(digest, "vidu")

    def test_no_provider_fallback(self):
        self.put_key("xmax")
        self.client.post("/api/start", json=self.options())
        self.assertIn("Vidu", self.wait_for("error")["error"])
        self.camera.assert_not_called()
        self.factory.assert_not_called()

    def test_mutex_first_frame_preview_and_clean_shutdown(self):
        self.put_key()
        key = self.put_key("xmax")
        options = self.options("xmax")
        result = self.client.post("/api/start", json=options)
        self.assertEqual(result.json()["state"], "starting")
        self.wait_for("waiting")
        self.assertEqual(self.client.post("/api/start", json=options).status_code, 409)
        self.assertEqual(self.client.delete("/api/assets/" + options["image_id"]).status_code, 409)
        self.assertEqual(self.client.get("/api/preview").status_code, 204)
        self.assertEqual(self.library.get("pending"), "xmax")
        self.assertEqual(self.factory.call_args.args, ("xmax",))
        self.assertEqual(self.factory.call_args.kwargs["credentials"]["api_key"], key)
        self.video.check.return_value = 9
        self.assertEqual(self.wait_for("running")["frames"], 9)
        self.assertEqual(self.client.get("/api/preview").content, b"preview")
        self.client.put("/api/settings", json={"preview": False})
        self.assertEqual(self.client.get("/api/preview").status_code, 204)
        self.assertFalse(self.tasks.shutdown())
        self.assertIsNone(self.library.get("pending"))
        self.factory.assert_called_once()
        self.video.close.assert_called_once()
        self.assertEqual(self.tasks.status()["state"], "stopped")
        self.assertEqual(self.client.post("/api/start", json=options).status_code, 409)

    def test_first_frame_timeout(self):
        self.put_key()
        self.tasks._timeout = 0.1
        self.client.post("/api/start", json=self.options())
        self.assertIn("首帧超时", self.wait_for("error")["error"])
        self.video.close.assert_called_once()

    def test_api_xmax_slow_preparation_is_cancellable_and_not_a_first_frame(self):
        self.put_key("xmax")
        self.tasks._timeout = 0.1
        self.video.startup.return_value = (4, 38)
        self.client.post("/api/start", json=self.options("xmax"))
        until = time.monotonic() + 3
        while self.tasks.status()["progress"] != 38 and time.monotonic() < until:
            time.sleep(0.02)
        time.sleep(0.25)
        state = self.client.get("/api/status").json()
        self.assertEqual((state["state"], state["progress"], state["frames"]), ("starting", 38, 0))
        self.assertIn("上传", state["stage"])
        self.assertEqual(self.client.get("/api/preview").status_code, 204)
        self.client.post("/api/stop")
        self.wait_for("stopped")
        self.video.close.assert_called_once()
        self.assertIsNone(self.library.get("pending"))

    def test_api_xmax_generation_ready_still_requires_returned_frames(self):
        self.put_key("xmax")
        self.tasks._timeout = 0.25
        self.video.startup.return_value = (5, 100)
        self.client.post("/api/start", json=self.options("xmax"))
        until = time.monotonic() + 3
        while self.tasks.status()["progress"] != 100 and time.monotonic() < until:
            time.sleep(0.02)
        self.assertIn("安全校验", self.tasks.status()["stage"])
        self.video.startup.return_value = (7, -1)
        self.wait_for("waiting")
        self.assertIn("首帧超时", self.wait_for("error")["error"])
        self.video.close.assert_called_once()

    def test_preflight_busy_and_no_charge(self):
        self.put_key()
        self.camera.side_effect = devices.DeviceError("模拟占用")
        self.client.post("/api/start", json=self.options())
        self.assertIn("占用", self.wait_for("error")["error"])
        self.factory.assert_not_called()
        self.assertIsNone(self.library.get("pending"))

    def test_network_loss_after_output(self):
        self.put_key()
        self.video.check.side_effect = [1, rtc_worker.SessionError("控制连接断开")]
        self.client.post("/api/start", json=self.options())
        self.wait_for("running")
        self.assertIn("断开", self.wait_for("error")["error"])
        self.video.close.assert_called_once()

    def test_unknown_start_locks_restart_even_across_app_instances(self):
        self.put_key()
        self.video.start.side_effect = rtc_worker.SessionError("模拟请求超时", unconfirmed=True)
        options = self.options()
        self.client.post("/api/start", json=options)
        self.assertTrue(self.wait_for("error")["uncertain"])
        self.video.close.assert_called_once()
        self.assertEqual(self.client.post("/api/start", json=options).status_code, 409)
        reopened = Library(self.directory)
        self.addCleanup(reopened.close)
        self.assertTrue(Tasks(reopened, {}).status()["uncertain"])
        self.assertEqual(self.client.post("/api/acknowledge", json={"confirmed": False}).status_code, 422)
        self.assertFalse(self.client.post("/api/acknowledge", json={"confirmed": True}).json()["uncertain"])
        self.assertIsNone(reopened.get("pending"))
        self.factory.assert_called_once()

    def test_stop_waits_for_close_confirmation(self):
        self.put_key("xmax")
        self.video.close.side_effect = rtc_worker.SessionError("待确认", unconfirmed=True)
        self.client.post("/api/start", json=self.options("xmax"))
        self.wait_for("waiting")
        self.assertEqual(self.client.post("/api/stop").json()["state"], "stopping")
        self.assertTrue(self.wait_for("error")["uncertain"])
        self.assertIn("控制台", self.tasks.status()["error"])

    def test_unexpected_error_has_no_exception_detail(self):
        secret = self.put_key()
        self.video.start.side_effect = RuntimeError(secret)
        self.client.post("/api/start", json=self.options())
        self.assertNotIn(secret, str(self.wait_for("error")))
        self.video.close.assert_called_once()
