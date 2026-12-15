"""An Xmax reference image is an editing condition. Camera and native SDK calls are simulated."""

import ctypes as c
import threading
import unittest
from unittest.mock import Mock, patch

from server import xmax_media as media
from server.role_media_output import FrameError


class XmaxEditTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(mode="edit", camera="测试相机", camera_id="fixture-id", microphone_consent=False,
                           region="global", api_key="uk-fixture", prompt=media.ROLE_PROMPT + "\n替换角色",
                           xmax_model="x2.2", xmax_adaptive=True, xmax_uplink=2, xmax_downlink=3)
        self.image = b"synthetic\0image"
        self.stop = threading.Event()
        self.bridge = Mock(spec_set=["rcxmax_start_v3", "rcxmax_http_status", "rcxmax_frame",
                                     "rcxmax_close", "rcxmax_closed_session_id"])
        self.bridge.rcxmax_start_v3.return_value = 0
        self.bridge.rcxmax_close.return_value = 1
        self.bridge.rcxmax_closed_session_id.return_value = b"test-session"
        self.frames = []
        self.events = []

    def run_edit(self):
        def output(frame):
            self.frames.append(frame)
            if frame is not None:
                self.stop.set()
            self.assertLess(len(self.frames), 4)

        def report(event, **values):
            self.events.append((event, values))

        media.run(self.bridge, self.config, self.image, self.stop, output, report)

    def test_only_explicit_camera_edit_can_start(self):
        self.bridge.rcxmax_close.return_value = 0
        invalid = [
            (dict(mode="interact"), -10), (dict(mode="avatar"), -10),
            (dict(mode="interact", camera="", camera_id=""), -10),
            (dict(mode="unknown"), -10), (dict(microphone_consent=True), -10),
            (dict(camera_id=""), -2), (dict(camera=" "), -2),
            (dict(camera_id=None), -2), (dict(camera="input\0suffix"), -2),
        ]
        for values, expected in invalid:
            with self.subTest(values=values), patch.dict(self.config, values):
                with self.assertRaises(FrameError) as raised:
                    self.run_edit()
                self.assertEqual(raised.exception.code, expected)
                self.assertEqual(self.events[-1], ("release", dict(code=0, uid="")))
        self.bridge.rcxmax_start_v3.assert_not_called()
        self.bridge.rcxmax_frame.assert_not_called()
        self.bridge.rcxmax_closed_session_id.assert_not_called()

    def test_same_uploaded_reference_and_camera_preserve_both_models_and_quality_policies(self):
        def result(dst, size, width, height, fmt, code):
            width._obj.value = height._obj.value = 2
            fmt._obj.value = 1
            c.memmove(dst, bytes([11, 22, 33, 255]) * 4, 16)
            return 1

        self.bridge.rcxmax_frame.side_effect = result
        for flash, model in enumerate(media.MODELS):
            for automatic in (False, True):
                with self.subTest(model=model, automatic=automatic):
                    self.stop.clear()
                    self.frames.clear()
                    self.bridge.reset_mock()
                    self.config.update(xmax_model=model, xmax_adaptive=automatic)
                    self.run_edit()
                    self.bridge.rcxmax_start_v3.assert_called_once()
                    args = self.bridge.rcxmax_start_v3.call_args.args
                    self.assertEqual(args[:6], (self.config["camera"].encode(), b"uk-fixture", 1,
                                                 self.config["prompt"].encode(), self.image, len(self.image)))
                    self.assertEqual(args[9:], (flash, int(automatic), 1 if automatic else 2, 1 if automatic else 3))
                    self.assertEqual(self.frames[0][0, 0].tolist(), [33, 22, 11])
                    self.bridge.rcxmax_close.assert_called_once()
                    self.bridge.rcxmax_closed_session_id.assert_called_once()
                    self.assertEqual(self.events[-1], ("release", dict(code=1, uid="test-session")))

    def test_track_without_result_never_outputs_reference(self):
        def start(*args):
            args[8](media.READY, -1)
            return 0

        def no_result(*args):
            self.stop.set()
            return 0

        self.bridge.rcxmax_start_v3.side_effect = start
        self.bridge.rcxmax_frame.side_effect = no_result
        self.run_edit()
        self.assertEqual(self.frames, [None])
        self.assertEqual(self.events[0], ("stage", dict(stage=7, percent=-1)))
        self.assertEqual(self.events[-1], ("release", dict(code=1, uid="test-session")))

    def test_safety_failure_skips_generation_and_keeps_diagnostics_private(self):
        def reject(*args):
            args[7]._obj.value = -13
            args[8](5, -1)
            return -4

        self.bridge.rcxmax_start_v3.side_effect = reject
        self.bridge.rcxmax_http_status.return_value = 0
        self.bridge.rcxmax_close.return_value = 0
        self.run_edit()
        self.bridge.rcxmax_start_v3.assert_called_once()
        self.bridge.rcxmax_frame.assert_not_called()
        self.bridge.rcxmax_closed_session_id.assert_not_called()
        self.assertEqual(self.events, [
            ("stage", dict(stage=5, percent=-1)),
            ("error", dict(code=-4, sdk_code=-13, http=0)),
            ("release", dict(code=0, uid="")),
        ])
        self.assertIn("内容安全", media.message(-4, -13, stage=5))

    def test_pre_cancel_does_not_touch_camera_or_upload(self):
        self.stop.set()
        self.bridge.rcxmax_close.return_value = 0
        self.run_edit()
        self.bridge.rcxmax_start_v3.assert_not_called()
        self.bridge.rcxmax_frame.assert_not_called()
        self.assertEqual(self.events, [("release", dict(code=0, uid=""))])

    def test_stream_error_preserves_the_single_shutdown_receipt(self):
        self.bridge.rcxmax_frame.return_value = -6
        with self.assertRaises(FrameError) as raised:
            self.run_edit()
        self.assertEqual(raised.exception.code, -6)
        self.bridge.rcxmax_start_v3.assert_called_once()
        self.bridge.rcxmax_close.assert_called_once()
        self.bridge.rcxmax_closed_session_id.assert_called_once()
        self.assertEqual(self.events, [("release", dict(code=1, uid="test-session"))])


if __name__ == "__main__":
    unittest.main()
