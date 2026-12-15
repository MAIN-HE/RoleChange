"""Vidu Editing and Avatar transport tests with no cloud calls or device capture."""
from io import BytesIO
from pathlib import Path
import shutil
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from server import vidu_web
from server.role_media_output import FrameError


def config():
    return dict(mode="edit", camera="Fixture", render_uid="result", bounds=[1280, 720],
                rtc=dict(provider="artc", token="fixture-private", token_expire_at=int(time.time())+60,
                         app_id="app", channel_id="test", user_id="sender"))


class ViduWebTests(unittest.TestCase):
    def test_packed_frames_and_error_validation(self):
        payload = b"\x80" * 12
        packed = struct.pack("<iII", 12, 4, 2) + payload
        self.assertEqual(vidu_web._read_frame(BytesIO(packed)), (payload, 4, 2))
        for raw, code in [(packed[:-1], -9), (b"\0", -10), (struct.pack("<iII", -5, 0, 0), -5),
                          (struct.pack("<iII", -88, 0, 0), -4), (struct.pack("<iII", 9, 3, 2), -4),
                          (struct.pack("<iII", 8, 2, 2), -4),
                          (struct.pack("<iII", 3 * 2048 * 1024, 2048, 2048), -4)]:
            with self.subTest(code=code), self.assertRaises(FrameError) as error:
                vidu_web._read_frame(BytesIO(raw))
            self.assertEqual(error.exception.code, code)

    def test_reject_audio_and_cancel_before_launch(self):
        with patch.object(vidu_web.subprocess, "Popen") as create:
            for invalid in (dict(mode="avatar"), dict(microphone_consent=True), dict(render_uid="sender")):
                with self.assertRaises(FrameError):
                    vidu_web.run(config() | invalid, threading.Event(), self.fail)
            cancelled = threading.Event()
            cancelled.set()
            vidu_web.run(config(), cancelled, self.fail)
            create.assert_not_called()

    def test_avatar_requires_consent_and_never_forwards_camera_or_persona(self):
        cfg = config() | dict(mode="avatar", microphone_consent=True, camera="", render_uid="",
                              prompt="persona", greeting="greeting", image="reference", api_key="private")
        self.assertEqual(vidu_web._media_config(cfg), dict(
            mode="avatar", microphone_consent=True, bounds=[1280, 720],
            rtc=dict(user_id="sender", provider="artc", token="fixture-private")))
        for invalid in (dict(microphone_consent=False), dict(microphone_consent=1),
                        dict(camera="camera"), dict(camera_id="id"), dict(render_uid="edit")):
            with self.assertRaises(FrameError) as caught:
                vidu_web._media_config(cfg | invalid)
            self.assertEqual(caught.exception.code, -14)
        for code in range(-15, -10):
            with self.assertRaises(FrameError) as caught:
                vidu_web._read_frame(BytesIO(struct.pack("<iII", code, 0, 0)))
            self.assertEqual(caught.exception.code, code)

    def test_isolated_electron_to_python(self):
        self._run_fixture('edit')

    def test_isolated_avatar_page_has_no_camera_fields(self):
        self._run_fixture('avatar')

    def _run_fixture(self, mode):
        # Use the real media entrypoint and production pipe. The copied page
        # contains only a local fixture, no RTC script or media device calls.
        root = vidu_web.ROOT
        stop = threading.Event()
        args = vidu_web.command()
        started = time.monotonic()
        sizes = []

        def send(rgb):
            if time.monotonic() - started > 12:
                self.fail("No frames from Electron")
            if rgb is None:
                time.sleep(.005)
            else:
                self.assertGreater(int(rgb[120, 120, 0]), 200)
                sizes.append(rgb.shape)
                if len(sizes) == 2:
                    stop.set()

        with tempfile.TemporaryDirectory(dir=root/"build/tests") as folder:
            temp = Path(folder)
            app = temp/"desktop"
            app.mkdir()
            for filename in ("package.json", "main.cjs", "vidu-sdk.cjs", "vidu-preload.cjs", "vidu-worker.cjs"):
                shutil.copy(root/"desktop"/filename, app)
            sdk = Path("modules/vidu-rtc/runtime/aliyun-rtc-sdk.js")
            (temp/sdk.parent).mkdir(parents=True)
            shutil.copy(root/sdk, temp/sdk)
            page = 'vidu-avatar' if mode == 'avatar' else 'vidu-media'
            (app/(page + ".html")).write_text(f'<script src="./{page}.js"></script>', encoding="utf-8")
            (app/(page + ".js")).write_text("""
              const worker = window.viduWorker
              worker.onStop(() => worker.closed())
              worker.start(async cfg => {
                if (cfg.rtc.token !== 'fixture-private' || cfg.rtc.api_key || cfg.rtc.channel_id ||
                    cfg.prompt || cfg.api_key || cfg.image) return worker.fail(-10)
                if (cfg.mode === 'avatar') {
                  if (cfg.microphone_consent !== true || 'camera' in cfg || 'render_uid' in cfg) return worker.fail(-14)
                } else if (cfg.mode !== 'edit' || cfg.camera !== 'Fixture' || cfg.microphone_consent) {
                  return worker.fail(-10)
                }
                const pixels = new Uint8Array(1364 * 768 * 3 / 2)
                pixels.fill(128)
                pixels.fill(220, 0, 1364 * 768)
                for (let i = 0; i < 2; i++) await worker.frame(pixels, 1364, 768)
              })
            """, encoding="utf-8")
            settings = config() | dict(api_key="fixture", image="fixture", prompt="fixture")
            if mode == "avatar":
                settings.update(mode=mode, microphone_consent=True, camera="", render_uid="")
            with patch.object(vidu_web, "command", return_value=[args[0], str(app), args[-1]]), \
                    patch.object(vidu_web.Path, "cwd", return_value=temp):
                vidu_web.run(settings, stop, send)
            self.assertEqual(sizes, [(768, 1364, 3)]*2)
