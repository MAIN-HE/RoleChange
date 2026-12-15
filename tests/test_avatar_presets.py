"""Read-only portraits with isolated uploads and simulated Vidu transports."""
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from server import library, rtc_worker, vidu_api
from tests import test_application as fixtures, test_vidu_avatar


def local_api(test):
    api = fixtures.LocalAPI()
    test.addCleanup(api.doCleanups)
    api.setUp()
    return api


class ReadOnlyPortraits(unittest.TestCase):
    def setUp(self):
        # Only this temporary fixture is ever damaged, removed, or re-uploaded.
        work = self.enterContext(tempfile.TemporaryDirectory(dir=library._SERVER.parent / "build/tests"))
        self.root = Path(work)
        self.enterContext(patch.object(library, "_SERVER", self.root))
        self.data = fixtures.sample(size=(920, 180), rotate=True)
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.url = "/api/assets/" + self.digest
        self.file = self.root / "portraits/sample.png"
        self.file.parent.mkdir()
        self.file.write_bytes(self.data)
        self.manifest = self.root / "avatar_presets.json"
        self.manifest.write_text(json.dumps([dict(id="sample", sha256=self.digest)]))
        self.api = local_api(self)
        self.client = self.api.client
        self.library = self.api.library

    def test_preview_and_reference_preserve_limits_without_upload_or_cache(self):
        self.assertEqual(self.client.get(self.url, headers={"x-rolechange": ""}).status_code, 403)
        thumb = self.client.get(self.url)
        self.assertEqual(thumb.headers["content-type"], "image/png")
        with Image.open(io.BytesIO(thumb.content)) as image:
            self.assertEqual(image.size, (128, 512))
            self.assertFalse(image.getexif())
        with Image.open(io.BytesIO(self.library.reference(self.digest, "vidu"))) as image:
            self.assertEqual(image.size, (230, 920))
            self.assertFalse(image.getexif())
        with patch.dict(library.SUBMISSION_LIMITS, {"vidu": 8}), self.assertRaises(library.PublicError):
            self.library.reference(self.digest, "vidu")
        self.assertEqual(self.client.delete(self.url).status_code, 409)
        self.assertTrue(self.file.read_bytes() == self.data)
        self.assertEqual(self.client.get("/api/assets").json(), [])
        self.assertFalse(list(self.library.folder.iterdir()))
        self.api.factory.assert_not_called()
        self.api.probe.assert_not_called()

    def test_changed_or_missing_file_never_uses_cached_or_unregistered_copy(self):
        self.api.put_key()
        self.api.probe.reset_mock()
        self.assertEqual(self.client.get(self.url).status_code, 200)
        (self.library.folder / self.digest).write_bytes(self.data)
        (self.library.folder / (self.digest + ".png")).write_bytes(self.data)
        options = dict(provider="vidu", mode="avatar", image_id=self.digest, output="Mock output",
                       consent=True, microphone_consent=True)
        self.file.write_bytes(self.data[:-1] + bytes([self.data[-1] ^ 1]))
        for missing in (False, True):
            if missing:
                self.file.unlink()
            self.assertEqual(self.client.get(self.url).status_code, 404)
            self.assertEqual(self.client.post("/api/start", json=options).status_code, 200)
            state = self.api.wait_for("error")
            self.assertIn("内置", state["error"])
            self.assertNotIn(str(self.root), state["error"])
            self.assertFalse(state["uncertain"])
            self.assertIsNone(self.library.get("pending"))
        self.api.probe.assert_not_called()
        self.api.factory.assert_not_called()
        self.api.output.assert_not_called()

    def test_user_copy_is_independent_and_deleting_it_preserves_the_builtin(self):
        self.client.put("/api/settings", json={"mode": "avatar", "image_id": self.digest})
        self.assertEqual(self.client.get("/api/assets/selected").json(), [])
        row = self.api.upload(self.data)
        self.assertEqual(row["id"], self.digest)
        self.assertEqual(self.client.get("/api/assets/selected").json(), [row])
        self.assertEqual(self.client.get("/api/assets").json(), [row])
        self.client.put("/api/settings", json=dict(image_id=self.digest,
                        drafts={"avatar": {"provider": "vidu", "image_id": self.digest}}))
        uploaded = self.library.folder / self.digest
        uploaded.write_bytes(bytes(len(self.data)))
        with self.assertRaisesRegex(library.PublicError, "校验失败"):
            self.library.reference(self.digest, "vidu")
        self.assertEqual(self.client.delete(self.url).status_code, 204)
        settings = self.library.settings()
        self.assertFalse(settings.image_id or settings.drafts["avatar"].image_id)
        self.assertEqual(self.client.get("/api/assets/selected").json(), [])
        self.assertFalse(self.library.assets() or list(self.library.folder.iterdir()))
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.delete(self.url).status_code, 409)
        self.assertTrue(self.file.read_bytes() == self.data)

    def test_paths_invalid_manifests_and_unknown_ids_are_not_accepted(self):
        for digest in ("sample", self.digest.upper(), "a"*64, "../sample.png", "file:///sample.png"):
            with self.assertRaises(library.PublicError):
                self.library.reference(digest, "vidu")
        self.assertEqual(self.client.put("/api/settings", json={"image_id": "sample.png"}).status_code, 422)
        for name in ("../sample", "sub/path", r"sub\path", "sample.png", "a:alternate", "样例", None):
            self.manifest.write_text(json.dumps([dict(id=name, sha256=self.digest)]))
            self.assertFalse(library._portrait_index())
        self.manifest.write_text("[")
        self.assertFalse(library._portrait_index())
        self.manifest.unlink()
        self.assertFalse(library._portrait_index())
        with patch.object(Path, "is_junction", return_value=True), self.assertRaises(library.PublicError):
            self.library.reference(self.digest, "vidu")


class PackagedPortraits(unittest.TestCase):
    def test_all_bundled_portraits_reach_only_the_confirmed_avatar_request(self):
        # Use the production task, session, image and request builders. Neither
        # the media process nor an external connection is created by this test.
        real_session = rtc_worker.VideoSession
        http = self.enterContext(patch.object(vidu_api, "_requests"))
        ws = self.enterContext(patch.object(vidu_api, "connect_websocket"))
        self.enterContext(patch.object(rtc_worker, "_require_files"))
        proc = self.enterContext(patch.object(rtc_worker.subprocess, "Popen"))
        api = local_api(self)
        api.factory.side_effect = real_session
        key = api.put_key()
        records = json.loads((library._SERVER / "avatar_presets.json").read_text(encoding="utf-8"))
        self.assertEqual({item["id"] for item in records}, {"xiaoman", "zhiwei", "achen", "wenzhou"})
        self.assertEqual(len(records), 4)
        for item in records:
            with self.subTest(preset=item["id"]):
                image_id = item["sha256"]
                file = library._SERVER / "portraits" / (item["id"] + ".png")
                with file.open("rb") as raw:
                    self.assertEqual(hashlib.file_digest(raw, "sha256").hexdigest(), image_id)
                    raw.seek(0)
                    expected, size = library.normalize(raw)
                self.assertEqual(size, (item["width"], item["height"]))
                thumb = api.client.get("/api/assets/" + image_id)
                self.assertEqual(thumb.status_code, 200)
                with Image.open(io.BytesIO(thumb.content)) as image:
                    self.assertLessEqual(max(image.size), 512)
                settings = dict(provider="vidu", mode="avatar", output="Mock output", image_id=image_id,
                                prompt=item["persona"], avatar_greeting=item["greeting"], avatar_voice=item["voice"])
                http.reset_mock()
                ws.reset_mock()
                proc.reset_mock()
                self.assertEqual(api.client.put("/api/settings", json=settings).status_code, 200)
                self.assertEqual(api.client.post("/api/start", json=dict(settings, consent=True)).status_code, 422)
                http.assert_not_called()
                ws.assert_not_called()
                proc.assert_not_called()
                live = dict(id="fixture-call", model="vidu-s3", resolution="720p", status="waiting", call_mode="video")
                rtc = dict(provider="artc", channel_id="fixture", user_id="user", token="mock-rtc-token",
                           token_expire_at=int(time.time())+100, app_id="fixture")
                http.side_effect = [(200, dict(live=live, rtc=rtc, client_secret="fixture-only")),
                                    (200, {"live": {"id": live["id"], "status": "ended"}})]
                ws.return_value = test_vidu_avatar.Socket()
                proc.return_value = Mock(stdin=io.BytesIO(), poll=Mock(return_value=None),
                                         stdout=io.BytesIO(b'{"event":"frames","count":1,"size":[1280,720]}\n'))
                with self.assertLogs("rolechange", level="INFO") as logs:
                    result = api.client.post("/api/start", json=dict(settings, consent=True, microphone_consent=True))
                    self.assertEqual(result.status_code, 200)
                    api.wait_for("running")
                    api.client.post("/api/stop")
                    api.wait_for("stopped")
                self.assertEqual([call.args[0] for call in http.call_args_list], ["POST", "GET"])
                create = http.call_args_list[0]
                self.assertTrue(create.args[1].endswith("/live/s_avatar/realtime"))
                avatar = create.kwargs["body"]["avatar"]
                self.assertEqual(avatar["voice"], item["voice"])
                self.assertEqual(avatar["persona"], item["persona"].strip())
                self.assertEqual(avatar.get("greeting_instruction", ""), item["greeting"].strip())
                prefix, encoded = avatar["image_uri"].split(",", 1)
                self.assertEqual(prefix, "data:image/png;base64")
                self.assertTrue(base64.b64decode(encoded, validate=True) == expected)
                self.assertIsNone(api.library.get("pending"))
                for secret in (key, image_id, item["persona"], encoded[:64]):
                    self.assertNotIn(secret, str(logs.output))
        self.assertFalse(api.library.assets() or list(api.library.folder.iterdir()))
        api.camera.assert_not_called()
        api.check_camera.assert_not_called()
