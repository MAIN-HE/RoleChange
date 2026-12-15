"""No live media. Exercise the mode gate, native ABI and shared decoded-frame path."""

import ctypes as c
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock

from server import rtc_worker, vidu_media
from server.role_media_output import FrameError


def avatar_config():
    return dict(mode="avatar", microphone_consent=True, camera="", camera_id="", render_uid="",
                rtc=dict(provider="artc", app_id="test-app", channel_id="private-room",
                         user_id="local-user", token="not-a-real-token", token_expire_at=int(time.time()) + 300),
                bounds=(1280, 720))


def run_media(sdk, config, stop=None, send=None):
    vidu_media.run(sdk, config, b"", stop or threading.Event(), send or Mock(), Mock())


class AvatarMediaTests(unittest.TestCase):
    def assert_rejected(self, config, expected):
        sdk = Mock()
        with self.assertRaises(FrameError) as raised:
            run_media(sdk, config)
        self.assertEqual(raised.exception.code, expected)
        self.assertNotIn("not-a-real-token", str(raised.exception))
        self.assertEqual(sdk.mock_calls, [])

    def test_consent_is_explicit_for_every_avatar_start(self):
        missing = avatar_config()
        del missing["microphone_consent"]
        self.assert_rejected(missing, -14)
        for bad in (False, 0, 1, "true", None):
            with self.subTest(consent=bad):
                self.assert_rejected(dict(avatar_config(), microphone_consent=bad), -14)

    def test_never_accepts_user_video_or_editing_uid_for_avatar(self):
        for key in ("camera", "camera_id", "render_uid"):
            self.assert_rejected(dict(avatar_config(), **{key: "unexpected"}), -14)
        self.assert_rejected(dict(avatar_config(), mode="unknown"), -10)

    def test_invalid_or_expired_rtc_data_rejected_locally(self):
        for field, value in (("provider", "other"), ("token_expire_at", 1), ("token_expire_at", None),
                             ("app_id", ""), ("token", "bad\0token"), ("channel_id", ""), ("user_id", None)):
            cfg = avatar_config()
            cfg["rtc"][field] = value
            self.assert_rejected(cfg, -10)

    def test_edit_requires_separate_remote_uid_and_silent_camera_abi(self):
        cfg = dict(avatar_config(), mode="edit", camera="Chosen", camera_id="test-id",
                   render_uid="render", microphone_consent=False)
        self.assert_rejected(dict(cfg, microphone_consent=True), -14)
        self.assert_rejected(dict(cfg, render_uid="local-user"), -10)
        sdk = Mock()
        sdk.rcvidu_rtc_start.return_value = -2
        with self.assertRaises(FrameError) as error:
            run_media(sdk, cfg)
        self.assertEqual(error.exception.code, -2)
        self.assertEqual(sdk.rcvidu_rtc_start.call_args.args[:7],
                         (b"Chosen", b"private-room", b"local-user", b"not-a-real-token", b"render", 1280, 720))
        sdk.rcvidu_avatar_start.assert_not_called()
        sdk.rcvidu_audio_probe.assert_not_called()
        sdk.rcvidu_rtc_close.assert_called_once()

    def test_avatar_decodes_remote_only_and_closes(self):
        sdk, stop, frames = Mock(), threading.Event(), []
        sdk.rcvidu_avatar_start.return_value = 0
        sdk.rcvidu_rtc_poll.return_value = 0

        def frame(output, size, width, height, rotation):
            # Synthetic white I420 from the stub renderer.
            self.assertGreaterEqual(size, 12)
            width._obj.value, height._obj.value, rotation._obj.value = 4, 2, 90
            c.memset(output, 235, 8)
            c.memset(output + 8, 128, 4)
            return 1

        sdk.rcvidu_rtc_frame.side_effect = frame

        def send(rgb):
            frames.append(rgb)
            stop.set()

        run_media(sdk, avatar_config(), stop, send)
        self.assertEqual(sdk.rcvidu_avatar_start.call_args.args[:4],
                         (b"private-room", b"local-user", b"not-a-real-token", 1))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].shape, (4, 2, 3))
        self.assertGreater(frames[0].min(), 240)
        sdk.rcvidu_rtc_start.assert_not_called()
        sdk.rcvidu_rtc_close.assert_called_once()

    def test_no_frame_or_success_on_device_failure_and_peer_ambiguity(self):
        for code in (-11, -12, -13, -15):
            sdk, output = Mock(), Mock()
            sdk.rcvidu_avatar_start.return_value = 0
            sdk.rcvidu_rtc_poll.return_value = code
            with self.assertRaises(FrameError) as error:
                run_media(sdk, avatar_config(), send=output)
            self.assertEqual(error.exception.code, code)
            sdk.rcvidu_rtc_frame.assert_not_called()
            output.assert_not_called()
            sdk.rcvidu_rtc_close.assert_called_once()

    def test_cancel_before_join_never_starts_media(self):
        sdk, stop = Mock(), threading.Event()
        stop.set()
        run_media(sdk, avatar_config(), stop=stop)
        sdk.rcvidu_rtc_start.assert_not_called()
        sdk.rcvidu_avatar_start.assert_not_called()

    def test_audio_probe_has_no_start_or_playback_side_effect(self):
        for status in (0, -11, -12, -13, 999):
            sdk = Mock()
            sdk.rcvidu_audio_probe.return_value = status
            if status:
                with self.assertRaises(FrameError) as error:
                    vidu_media.probe_audio(sdk)
                self.assertEqual(error.exception.code, status if status < 0 else -13)
            else:
                vidu_media.probe_audio(sdk)
            self.assertEqual([call[0] for call in sdk.mock_calls], ["rcvidu_audio_probe"])

    def test_real_avatar_exports_refuse_missing_consent_before_devices(self):
        # All native symbols are checked in a fresh interpreter. No endpoint query.
        with rtc_worker._work() as work:
            options = rtc_worker._command("vidu", "--probe", work)
            options["args"][4:] = ["tests.test_avatar_media", "--abi"]
            result = subprocess.run(**options, stdin=subprocess.DEVNULL, timeout=12)
            self.assertEqual((result.returncode, result.stdout.strip()), (0, b"guarded"))


def check_abi():
    path = rtc_worker._path("vidu")
    with os.add_dll_directory(str(path)):
        sdk = vidu_media.load(path)
        code = c.c_int()
        # No valid credentials. The consent guard must precede even input validation.
        assert sdk.rcvidu_avatar_start(None, None, None, 0, c.byref(code)) == -14
        assert sdk.rcvidu_avatar_start(None, None, None, 2, c.byref(code)) == -14
        assert sdk.rcvidu_avatar_start(None, None, None, 1, c.byref(code)) == -1
        assert sdk.rcvidu_rtc_poll(c.byref(code)) == -1
        sdk.rcvidu_rtc_close()
    print("guarded")


if __name__ == "__main__":
    if sys.argv[1:] == ["--abi"]:
        check_abi()
    else:
        unittest.main()
