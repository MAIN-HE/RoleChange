"""Only test doubles generate pixels. NativeProbeTests loads the real SDKs without devices."""

import ctypes as c
from contextlib import suppress
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from server import devices, rtc_worker as worker, vidu_avatar
from server.role_media_output import FrameError
from server.vidu_api import ViduClient, ViduError


class NativeProbeTests(unittest.TestCase):
    def check_isolation(self, provider):
        # Run the path audit inside the same stripped environment, in its own interpreter.
        with worker._work() as work:
            params = worker._command(provider, "--probe", work)
            params["args"][4:] = ["tests.test_rtc_worker", "--audit", provider]
            audit = subprocess.run(**params, stdin=subprocess.DEVNULL, timeout=12)
            self.assertEqual((audit.returncode, audit.stdout.strip()), (0, b"isolated"))

    def test_probe_vidu(self):
        worker.probe("vidu")
        self.check_isolation("vidu")

    def test_probe_xmax(self):
        worker.probe("xmax")
        self.check_isolation("xmax")

    def test_real_worker_passes_native_imports_with_stdin_open(self):
        from tests.isolation import check_worker_startup, environment
        with worker._work() as work:
            check_worker_startup(worker._ROOT, Path(work), environment(Path(work)))

    def test_worker_stops_on_pipe_close_or_explicit_signal(self):
        for signal in (True, False):
            read_fd, write_fd = os.pipe()
            with os.fdopen(read_fd, 'rb') as source, os.fdopen(write_fd, 'wb', buffering=0) as parent:
                stop = worker._WorkerStop(source)
                self.assertFalse(stop.is_set())
                if signal:
                    parent.write(b'1')
                else:
                    parent.close()
                self.assertTrue(stop.is_set())
                self.assertTrue(stop.is_set())

    def test_xmax_rejects_mixed_versions_or_wrong_quality(self):
        for version, model, adaptive in [(b'1.1.8', b'x2.2', 1), (b'2.2.1', b'x2.1', 1),
                                          (b'2.2.1', b'x2.2-flash', 1), (b'2.2.1', b'x2.2', 0)]:
            with self.subTest(version=version, model=model, adaptive=adaptive), patch.object(c, "CDLL") as load:
                bridge = load.return_value
                bridge.rcxmax_probe_options.return_value = 1
                bridge.rcxmax_sdk_version.return_value = version
                bridge.rcxmax_model.return_value = model
                bridge.rcxmax_adaptive_quality.return_value = adaptive
                with self.assertRaises(FrameError):
                    worker.xmax_media.load(Path("."))
                bridge.rcxmax_start_v3.assert_not_called()


def audit_paths(provider):
    expected = worker._path(provider)
    assert Path(sys.executable) == worker._PYTHON
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.GetModuleHandleW.argtypes = [c.c_wchar_p]
    kernel.GetModuleHandleW.restype = c.c_void_p
    kernel.GetModuleFileNameW.argtypes = [c.c_void_p, c.c_wchar_p, c.c_uint32]
    names = {"vidu": ("AliRTCSdk.dll", "alivcffmpeg.dll"),
             "xmax": ("XmaxSDK.dll", "agora_rtc_sdk.dll", "libagora-ffmpeg.dll")}
    other = "xmax" if provider == "vidu" else "vidu"
    with os.add_dll_directory(str(expected)):
        adapter = worker._PROVIDERS[provider]
        bridge = adapter.load(expected)
        if provider == "xmax":
            sdk = c.CDLL(str(expected / "XmaxSDK.dll"))
            sdk.xmax_version.restype = c.c_char_p
            assert sdk.xmax_version() == bridge.rcxmax_sdk_version() == b"2.2.1"
            assert bridge.rcxmax_model() == b"x2.2"
            assert bridge.rcxmax_adaptive_quality() == 1
            # Abort at the first callback, before camera access or upload.
            stages = []
            notify = adapter._STAGE(lambda phase, pct: stages.append((phase, pct)))
            cancel = adapter._CANCEL(lambda _: int(bool(stages)))
            code = c.c_int()
            assert bridge.rcxmax_start_v2(b"", b"", 0, b"", b"", 0, cancel,
                                            c.byref(code), notify) == -1
            assert stages == [(1, -1)] and bridge.rcxmax_http_status() == 0
            assert bridge.rcxmax_close() == 0
            # Both regions must use the same options. Cancel at the camera
            # checkpoint before any enumeration, upload or RTC connection.
            for flash, model in enumerate((b"x2.2", b"x2.2-flash")):
                for adaptive in (0, 1):
                    assert bridge.rcxmax_probe_options(flash, adaptive) == 1
                    assert bridge.rcxmax_model() == model
                    assert bridge.rcxmax_adaptive_quality() == adaptive
                    for region in (0, 1):
                        stages.clear()
                        cancel = adapter._CANCEL(lambda _: int(len(stages) >= 2))
                        assert bridge.rcxmax_start_v3(b"", None, region, b"", b"", 0, cancel, c.byref(code),
                                                      notify, flash, adaptive, 1, 5) == -1
                        assert stages == [(1, -1), (2, -1)] and code.value == 0
                        assert bridge.rcxmax_model() == model
                        assert bridge.rcxmax_adaptive_quality() == adaptive
                        assert bridge.rcxmax_close() == 0 and bridge.rcxmax_closed_session_id() == b""
        for name in (adapter.DLLS[0], *names[provider]):
            module = kernel.GetModuleHandleW(name)
            filename = c.create_unicode_buffer(32768)
            assert module and kernel.GetModuleFileNameW(module, filename, len(filename))
            assert Path(filename.value).resolve() == expected / name
        for other_dll in names[other]:
            assert not kernel.GetModuleHandleW(other_dll)
        print("isolated")


class ControlTests(unittest.TestCase):
    def test_stop_during_create_performs_same_session_init_then_hangup(self):
        from unittest.mock import Mock
        socket = Mock()
        socket.recv.return_value = json.dumps({"type": 2, "seq_id": 2,
                                               "payload": {"conn_init_ack": {"success": True}}})
        client = ViduClient(dict(api_key="vda_test_only", region="global"), websocket=lambda *a, **kw: socket)
        with self.assertRaises(ViduError) as error:
            client.connect(SimpleNamespace(live_id="cancelled-session"), should_stop=lambda: True)
        self.assertEqual(error.exception.code, "cancelled")
        self.assertEqual([json.loads(entry.args[0])["type"] for entry in socket.send.call_args_list], [1, 5])
        socket.close.assert_called_once()


class FakeCamera:
    def __init__(self, *, device, backend, width, height, fps):
        assert (backend, fps) == ("unitycapture", 25)
        self.device = device
        self.size = (width, height)
        self.frames = []

    def send(self, rgb):
        assert self.size == (rgb.shape[1], rgb.shape[0])
        if self.device == "output failed":
            raise RuntimeError("sensitive backend data")
        self.frames[:] = [rgb]

    def close(self):
        pass


FULL_PROMPT = "  按参考图替换主角，保留服装。\n镜头跟随原动作。  "


class FakeBridge:
    """Fabricated planar/bgra samples, no native SDK, driver, key or network."""

    def rcvidu_avatar_start(self, channel, user, token, consent, code):
        assert (channel, user, token, consent) == (b"channel", b"user", b"token-test", 1)
        return 0

    def rcvidu_rtc_start(self, camera, channel, user, token, render, w, h, code):
        assert (w, h) == (1280, 720) and (token, render) == (b"token-test", b"render")
        assert user != render and camera == b"input"
        return 0

    def rcvidu_rtc_poll(self, code):
        return 0

    def rcvidu_rtc_frame(self, dst, size, w, h, rotation):
        time.sleep(0.02)
        w._obj.value, h._obj.value, rotation._obj.value = 64, 32, 90
        c.memset(dst, 235, 64 * 32)
        c.memset(dst + 64 * 32, 128, 64 * 16)
        return 1

    def rcvidu_rtc_close(self):
        pass

    def rcxmax_start_v3(self, camera, key, region, prompt, image, size, cancel, code, stage,
                         flash, adaptive, uplink, downlink):
        assert key == b"uk-fake-private" and region == 1
        expected = FULL_PROMPT if camera == b"full" else worker.xmax_media.ROLE_PROMPT + "\n我的要求"
        assert prompt == expected.encode("utf-8")
        assert image == b"image-test\0data" and size == len(image)
        assert (flash, adaptive, uplink, downlink) == ((1, 0, 3, 5) if camera == b"flash" else (0, 1, 1, 1))
        self.camera = b"1" if camera in (b"flash", b"full") else camera
        for i in (1, 2, 3):
            stage(i, -1)
        stage(4, 38)
        if camera == b"slow":
            while not cancel(None):
                time.sleep(0.01)
            return -4
        stage(5, -1)
        if camera == b"reject":
            code._obj.value = -13
            return -4
        stage(6, -1)
        stage(7, -1)
        return 0

    def rcxmax_http_status(self):
        return 0

    def rcxmax_frame(self, dst, size, w, h, fmt, code):
        time.sleep(0.02)
        w._obj.value, h._obj.value = 32, 32
        fmt._obj.value = int(self.camera)
        if fmt._obj.value == 1:
            c.memset(dst, 255, 32 * 32 * 4)
        else:
            c.memset(dst, 235, 32 * 32)
            c.memset(dst + 32 * 32, 128, 32 * 16)
        return 1

    def rcxmax_close(self):
        self.closed = True
        return 0 if self.camera in (b"reject", b"slow") else 1

    def rcxmax_closed_session_id(self):
        assert self.closed
        return b"test_session-1"


def fake_child(provider):
    def simulated_web(config, stop, send):
        worker.vidu_media.run(FakeBridge(), config, b"", stop, send, None)
    with patch.object(worker._PROVIDERS[provider], "load", return_value=FakeBridge()), \
            patch.object(worker.vidu_web, "run", simulated_web), \
            patch.object(devices, "require_camera", side_effect=lambda key: key.removeprefix("id-")), \
            patch.object(devices, "require_output"), patch("pyvirtualcam.Camera", FakeCamera):
        return worker._child(provider, "--worker", sys.stdout.buffer)


class VideoTests(unittest.TestCase):
    def setUp(self):
        factory = patch("server.vidu_api.ViduClient")
        self.client = factory.start().return_value
        self.addCleanup(factory.stop)
        self.client.create.return_value = SimpleNamespace(
            live_id="live", resolution="720p", render_uid="render",
            rtc=dict(provider="artc", app_id="app", token_expire_at=int(time.time()) + 1000,
                     user_id="user", token="token-test", channel_id="channel"),
        )
        self.client.wait_ended.return_value = {"status": "ended"}
        self.control = self.client.connect.return_value
        original = worker._command

        def synthetic_process(provider, mode, work):
            params = original(provider, mode, work)
            self.assertEqual(mode, "--worker")
            self.assertEqual(params["args"][4:], ["server.rtc_worker", "--worker", provider])
            for hidden in ("fake-private", "image-test", "token-test", "我的要求", "镜头跟随原动作"):
                self.assertNotIn(hidden, str(params))
            params["args"][4:] = ["tests.test_rtc_worker", "--fixture", provider]
            return params

        command = patch.object(worker, "_command", synthetic_process)
        command.start()
        self.addCleanup(command.stop)

    def session(self, provider, camera="input", output="output", resolution="720p", prompt="我的要求", **options):
        key = ("vda_" if provider == "vidu" else "uk-") + "fake-private"
        session = worker.VideoSession(provider, camera_id="id-"+camera, camera_name=camera, output_name=output,
                                      credentials=dict(api_key=key, region="global"),
                                      prompt=prompt, reference=b"image-test\0data", resolution=resolution, **options)
        self.addCleanup(self.cleanup_session, session)
        return session

    @staticmethod
    def cleanup_session(session):
        with suppress(worker.SessionError):
            session.close()

    def frame(self, session, expected):
        deadline = time.monotonic() + 7
        while time.monotonic() < deadline:
            count = session.check()
            jpeg = session.preview()
            if count and jpeg:
                self.assertEqual(session.size, expected)
                with Image.open(io.BytesIO(jpeg)) as preview:
                    self.assertEqual(preview.size, expected)
                    self.assertEqual(preview.format, "JPEG")
                    self.assertGreater(min(preview.getpixel((expected[0] // 2, expected[1] // 2))), 240)
                    self.assertLess(max(preview.getpixel((0, 0))), 15)
                return
            time.sleep(0.02)
        self.fail("No rendered frame from test process")

    def test_vidu_private_pipe_i420_rotates_and_releases(self):
        session = self.session("vidu")
        self.assertIsNone(session.preview())
        session.start(threading.Event())
        self.assertIn("<Image1>", self.client.create.call_args.args[0])
        self.assertTrue(self.client.create.call_args.kwargs["images"][0].startswith("data:image/png;base64,"))
        self.frame(session, (720, 1280))
        active_on_hangup = []
        self.control.hangup.side_effect = lambda: active_on_hangup.append(session._proc.poll() is None)
        session.close()
        self.assertEqual(active_on_hangup, [True])
        self.control.hangup.assert_called_once()
        self.control.close.assert_called_once()
        self.client.wait_ended.assert_called_once()
        self.assertIsNone(session.preview())
        self.assertFalse(Path(session._work.name).exists())

    def test_xmax_flash_manual_1080p_and_private_receipt(self):
        session = self.session("xmax", "flash", resolution="1080p", xmax_model="x2.2-flash",
                               xmax_adaptive=False, xmax_uplink=3, xmax_downlink=5)
        session.start(threading.Event())
        self.frame(session, (1920, 1080))
        with self.assertRaises(worker.SessionError) as caught:
            session.close()
        self.assertEqual(caught.exception.check.uid, "test_session-1")
        self.assertEqual(caught.exception.check.region, "global")
        self.assertNotIn("test_session-1", str(caught.exception))

    def test_xmax_full_prompt_reaches_simulated_sdk_verbatim(self):
        session = self.session("xmax", "full", prompt=FULL_PROMPT, prompt_mode="full")
        with self.assertLogs("rolechange", level="INFO") as logs:
            session.start(threading.Event())
            self.assertIsNone(session._prompt)
            self.frame(session, (1280, 720))
            with self.assertRaises(worker.SessionError) as caught:
                session.close()
        self.assertEqual(caught.exception.check.uid, "test_session-1")
        self.assertNotIn("镜头跟随原动作", str(logs.output) + str(caught.exception))
        self.client.create.assert_not_called()

    def test_unsupported_provider_mode_pairs_fail_before_launch(self):
        for provider, mode in (("xmax", "interact"), ("vidu", "interact"), ("xmax", "avatar")):
            with self.subTest(provider=provider, mode=mode), self.assertRaisesRegex(worker.SessionError, "模式"):
                self.session(provider, mode=mode, microphone_consent=mode == "avatar")
        self.client.create.assert_not_called()

    def test_avatar_worker_without_camera_uses_voice_entrypoint_and_tears_down(self):
        with patch.object(vidu_avatar, "ViduAvatarClient") as factory:
            client = factory.return_value
            client.create.return_value = SimpleNamespace(live_id="test-live", resolution="720p", render_uid="",
                rtc=dict(provider="artc", app_id="app", channel_id="channel", user_id="user",
                         token="token-test", token_expire_at=int(time.time())+1000))
            client.wait_ended.return_value = {"status":"ended"}
            session = worker.VideoSession("vidu", camera_id="", camera_name="", output_name="output",
                mode="avatar", microphone_consent=True, credentials={"api_key":"vda_fake-private","region":"cn"},
                reference=b"image-test\0data", prompt="我的要求", resolution="720p", greeting="你好")
            self.addCleanup(self.cleanup_session, session)
            session.start(threading.Event())
            self.frame(session, (720, 1280))
            session.close()
            client.connect.return_value.hangup.assert_called_once()
            client.wait_ended.assert_called_once_with("test-live", timeout=6)
            self.assertFalse(Path(session._work.name).exists())
            self.client.create.assert_not_called()

    def test_xmax_bgra_nv12_i420_close_needs_receipt(self):
        for fmt in ("1", "2", "3"):
            with self.subTest(fmt=fmt):
                session = self.session("xmax", fmt, xmax_uplink=2, xmax_downlink=4)
                session.start(threading.Event())
                self.frame(session, (1280, 720))
                with self.assertRaises(worker.SessionError) as caught:
                    session.close()
                self.assertTrue(caught.exception.unconfirmed)
                self.assertFalse(Path(session._work.name).exists())
        self.client.create.assert_not_called()

    def test_xmax_reject_before_generation(self):
        session = self.session("xmax", "reject")
        session.start(threading.Event())
        with self.assertRaisesRegex(worker.SessionError, "内容安全"):
            self.frame(session, (1280, 720))
        self.assertEqual(session.size, (0, 0))
        session.close()

    def test_abort_during_upload_propagates_stage_without_creating(self):
        session = self.session("xmax", "slow")
        session.start(threading.Event())
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and session.startup()[0] < 4:
            self.assertEqual(session.check(), 0)
            time.sleep(0.04)
        self.assertEqual(session.startup(), (4, 38))
        self.assertEqual(session.check(), 0)
        session.close()
        self.assertFalse(session._uncertain)

    def test_numeric_progress_only_and_out_of_order_reports_ignored(self):
        session = self.session("xmax", "slow")
        session._on_stage(4, 52)
        for update in [(4, 40), (3, -1), (4, 999), (4, "private"), (8, 71), (True, 88)]:
            session._on_stage(*update)
        self.assertEqual(session.startup(), (4, 52))
        session._on_stage(5, -1)
        self.assertEqual(session.startup(), (5, 100))
        session._on_stage(6, -1)
        self.assertEqual(session.startup(), (6, -1))
        session._on_stage(7, -1)
        self.assertEqual(session.startup(), (7, -1))

    def test_same_name_camera_swapped_during_setup(self):
        session = self.session("xmax", "1")
        session._devices["camera_id"] = "id-unplugged"
        session.start(threading.Event())
        with self.assertRaisesRegex(worker.SessionError, "摄像头"):
            self.frame(session, (1280, 720))
        session.close()

    def test_failed_output_never_reports_success(self):
        session = self.session("vidu", output="output failed")
        session.start(threading.Event())
        with self.assertRaisesRegex(worker.SessionError, "虚拟摄像头"):
            self.frame(session, (720, 1280))
        self.assertEqual(session.size, (0, 0))
        session.close()

    def test_create_timeout_remains_locked_without_retry(self):
        self.client.create.side_effect = ViduError("create_unconfirmed", "创建未确认")
        session = self.session("vidu")
        with self.assertRaises(worker.SessionError) as error:
            session.start(threading.Event())
        self.assertTrue(error.exception.unconfirmed)
        with self.assertRaises(worker.SessionError) as error:
            session.close()
        self.assertTrue(error.exception.unconfirmed)
        self.client.create.assert_called_once()

    def test_bad_auth_not_treated_as_billable(self):
        self.client.create.side_effect = ViduError("auth", "无效密钥")
        session = self.session("vidu")
        with self.assertRaises(worker.SessionError) as error:
            session.start(threading.Event())
        self.assertFalse(error.exception.unconfirmed)
        session.close()

    def test_mount_failure_still_hangs_up(self):
        session = self.session("vidu")
        with patch.object(worker.subprocess, "Popen", side_effect=OSError("private")):
            with self.assertRaises(worker.SessionError) as error:
                session.start(threading.Event())
        self.assertFalse(error.exception.unconfirmed)
        self.assertNotIn("private", str(error.exception))
        session.close()
        self.control.hangup.assert_called_once()
        self.client.wait_ended.assert_called_once()

    def test_missing_end_receipt_never_unlocks(self):
        self.client.connect.side_effect = ViduError("connection", "网络中断")
        self.client.wait_ended.return_value = None
        session = self.session("vidu")
        with self.assertRaises(worker.SessionError):
            session.start(threading.Event())
        with self.assertRaises(worker.SessionError) as error:
            session.close()
        self.assertTrue(error.exception.unconfirmed)

    def test_cancel_before_start_has_no_side_effect(self):
        stop = threading.Event()
        stop.set()
        session = self.session("vidu")
        session.start(stop)
        session.close()
        self.client.create.assert_not_called()
        self.assertIsNone(session._proc)

    def test_malformed_metadata_cannot_reach_sdk(self):
        for bad_length in (True, -1, 0, 1024, 10 * 1024 * 1024 + 1):
            record = json.dumps(dict(camera="x", output="y", preview="private", prompt="p", api_key="k",
                                     bounds=[1280, 720], image_length=bad_length)).encode()
            with self.assertRaises(ValueError):
                worker._read_input(io.BytesIO(record + b"\na"), "xmax")

    def test_frame_stall(self):
        from unittest.mock import Mock
        output, report = Mock(size=(1280, 720)), Mock()
        send = worker._send_frames(output, threading.Event(), report)
        with patch.object(worker.time, "monotonic", side_effect=[1, 10]):
            send("frame")
            with self.assertRaises(FrameError) as error:
                send(None)
        self.assertEqual(error.exception.code, -9)
        report.assert_called_once_with("frames", count=1, size=output.size)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--audit":
        audit_paths(sys.argv[2])
        raise SystemExit(0)
    if len(sys.argv) == 3 and sys.argv[1] == "--fixture":
        raise SystemExit(fake_child(sys.argv[2]))
    unittest.main()
