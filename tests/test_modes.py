"""Vidu editing, Vidu Avatar and Xmax editing, with simulated services and devices."""
import io
import json
import threading
import unittest
from unittest.mock import patch

from server import modes, rtc_worker, vidu_media
from server.library import Library
from tests import test_application as fixtures


class Workflows(unittest.TestCase):
    def setUp(self):
        self.real_session = rtc_worker.VideoSession
        self.api = fixtures.LocalAPI()
        self.addCleanup(self.api.doCleanups)
        self.api.setUp()
        self.client = self.api.client

    def test_drafts_upgrade_persistence_and_asset_cleanup(self):
        old = {"provider": "xmax", "prompt": "原有编辑指令", "resolution": "1080p"}
        self.api.library.put("settings", old)
        prefs = self.client.get("/api/settings").json()
        self.assertEqual(prefs["mode"], "edit")
        self.assertEqual(prefs["avatar_voice"], "Serena")
        self.assertEqual(prefs["prompt_mode"], "supplement")
        self.assertEqual(prefs["drafts"], {})
        self.assertNotIn("microphone_consent", prefs)
        digest = self.api.upload()["id"]
        prefs.update(provider="vidu", mode="avatar", image_id=digest, prompt="人设", avatar_greeting="问好",
                     drafts={"edit": {**old, "image_id": digest}})
        saved = self.client.put("/api/settings", json=prefs)
        self.assertEqual(saved.status_code, 200, saved.text)
        reopened = Library(self.api.directory)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.settings().model_dump(), saved.json())
        self.assertEqual(self.client.delete("/api/assets/"+digest).status_code, 204)
        state = reopened.settings()
        self.assertFalse(state.image_id or any(d.image_id for d in state.drafts.values()))
        self.assertEqual(state.drafts["edit"].prompt, old["prompt"])
        self.assertEqual(state.drafts["edit"].prompt_mode, "supplement")
        self.assertEqual(state.avatar_greeting, "问好")
        self.api.probe.assert_not_called()
        self.api.camera.assert_not_called()
        self.api.factory.assert_not_called()

    def test_explicit_audio_permission_only_per_call(self):
        options = dict(self.api.options(), mode="avatar", camera="", camera_name="")
        for extra in [{}, {"microphone_consent":False}, {"microphone_consent":1},
                      {"microphone_consent":"true"}, {"microphone_consent":True, "consent":1},
                      {"microphone_consent":True, "consent":False},
                      {"microphone_consent":True, "provider":"xmax"},
                      {"mode":"interact","provider":"vidu"},
                      {"mode":"interact","provider":"xmax","microphone_consent":True},
                      {"mode":"edit", "microphone_consent":True}]:
            with self.subTest(extra=extra):
                self.assertEqual(self.client.post("/api/start", json={**options, **extra}).status_code, 422)
        for fields in [{"avatar_greeting":"a"*201}, {"avatar_greeting":"\x00"},
                       {"microphone_consent":True}, {"drafts":{"edit":{}}},
                       {"drafts":{"avatar":{"provider":"xmax"}}},
                       {"drafts":{"unknown":{}}}, {"drafts":{"avatar":{"provider":"vidu","prompt":"x"*1801}}}]:
            self.assertEqual(self.client.put("/api/settings", json=fields).status_code, 422)
        self.assertIsNone(self.api.library.get("pending"))
        self.api.factory.assert_not_called()
        self.api.probe.assert_not_called()

    def test_voice_survives_editing_provider_switch_preview_and_reopen(self):
        self.api.library.put("settings", {"mode": "avatar", "provider": "vidu",
                                          "avatar_greeting": "问好", "prompt": "测试人设"})
        settings = self.client.get("/api/settings").json()
        self.assertEqual(settings["avatar_voice"], "Serena")
        settings["avatar_voice"] = "Eliška"
        for provider, mode in (("vidu", "avatar"), ("xmax", "edit"), ("vidu", "edit"), ("vidu", "avatar")):
            settings.update(provider=provider, mode=mode)
            response = self.client.put("/api/settings", json=settings)
            self.assertEqual(response.status_code, 200, response.text)
            settings = response.json()
            self.assertEqual(settings["avatar_voice"], "Eliška")
        self.client.put("/api/settings", json={"preview": False})
        reopened = Library(self.api.directory)
        self.addCleanup(reopened.close)
        self.assertEqual((reopened.settings().avatar_voice, reopened.settings().avatar_greeting), ("Eliška", "问好"))
        self.api.probe.assert_not_called()
        self.api.camera.assert_not_called()
        self.api.factory.assert_not_called()

    def test_invalid_voice_is_rejected_before_save_or_device_access(self):
        options = dict(self.api.options(), mode="avatar", microphone_consent=True)
        for voice in ("", "serena", "Maia ", "Liora  Mira", "Eliška\0", "private-value", None, True, 1, [], {}):
            with self.subTest(voice=voice):
                for reply in (self.client.put("/api/settings", json={"avatar_voice": voice}),
                              self.client.post("/api/start", json=dict(options, avatar_voice=voice))):
                    self.assertEqual(reply.status_code, 422)
                    self.assertNotIn("private-value", reply.text)
        self.assertEqual(self.client.get("/api/settings").json()["avatar_voice"], "Serena")
        self.assertIsNone(self.api.library.get("pending"))
        self.api.probe.assert_not_called()
        self.api.camera.assert_not_called()
        self.api.factory.assert_not_called()

    def test_full_edit_draft_survives_avatar_and_engine_switch(self):
        original = "  把画面中的人物替换为参考图里的角色。\n保留头发。 "
        draft = dict(provider="xmax", prompt=original, prompt_mode="full", image_id=self.api.upload()["id"])
        avatar = dict(provider="vidu", mode="avatar", prompt="导游", drafts={"edit": draft})
        saved = self.client.put("/api/settings", json=avatar)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["prompt_mode"], "supplement")
        self.client.put("/api/settings", json={"preview": False})
        reopened = Library(self.api.directory)
        self.addCleanup(reopened.close)
        restored = reopened.settings().drafts["edit"].model_dump()
        self.assertEqual((restored["prompt"], restored["prompt_mode"]), (original, "full"))
        changed = self.client.put("/api/settings", json=dict(restored, mode="edit", provider="vidu"))
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual((reopened.settings().prompt, reopened.settings().prompt_mode), (original, "full"))
        self.api.probe.assert_not_called()
        self.api.factory.assert_not_called()

    def test_prompt_validation_before_any_device_or_service(self):
        fields = dict(self.api.options(), prompt_mode="full", prompt="不可回显")
        fields.pop("consent")
        for invalid in ({"prompt_mode": None}, {"prompt_mode": True}, {"prompt_mode": "example"},
                        {"prompt": "不可回显\0"}, {"prompt": "不可回显" + "字"*1797},
                        {"drafts": {"avatar": {"provider": "vidu", "prompt_mode": "bad"}}}):
            with self.subTest(keys=tuple(invalid)):
                body = {**fields, **invalid}
                for response in (self.client.put("/api/settings", json=body),
                                 self.client.post("/api/start", json=dict(body, consent=True))):
                    self.assertEqual(response.status_code, 422)
                    self.assertNotIn("不可回显", response.text)
        self.api.probe.assert_not_called()
        self.api.camera.assert_not_called()
        self.api.factory.assert_not_called()
        self.assertIsNone(self.api.library.get("pending"))

    def test_vidu_create_body_uses_one_image_marker_without_changing_saved_text(self):
        # Keep the real API, session and Vidu request builder. Return a local
        # validation error at the HTTP boundary, before any connection or SDK.
        self.api.factory.side_effect = self.real_session
        http = self.enterContext(patch("server.vidu_api._requests", return_value=(422, {})))
        self.enterContext(patch.object(rtc_worker, "_require_files"))
        proc = self.enterContext(patch.object(rtc_worker.subprocess, "Popen"))
        self.api.put_key()
        options = self.api.options()
        maximum = "🪐"*1800
        for prompt_mode, prompt, expected in (
                ("full", "  替换为参考图中的人，沿用参考图的发色。  ", "替换为<Image1>中的人，沿用参考图的发色。"),
                ("full", "使用 <Image1> 的脸，配合参考图发色。", "使用 <Image1> 的脸，配合参考图发色。"),
                ("full", "保留背景光线。", "以 <Image1> 为角色参考。\n保留背景光线。"),
                ("full", maximum, "以 <Image1> 为角色参考。\n" + maximum),
                ("full", " \n", vidu_media.ROLE_PROMPT),
                ("supplement", "  参考图的发型  ", vidu_media.ROLE_PROMPT + "\n参考图的发型")):
            with self.subTest(mode=prompt_mode, length=len(prompt)):
                http.reset_mock()
                payload = dict(options, prompt_mode=prompt_mode, prompt=prompt, avatar_voice="Liora Mira")
                response = self.client.post("/api/start", json=payload)
                self.assertEqual(response.status_code, 200, response.text)
                state = self.api.wait_for("error")
                http.assert_called_once()
                self.assertEqual(http.call_args.args[0], "POST")
                body = http.call_args.kwargs["body"]
                self.assertNotIn("Liora Mira", str(body))
                self.assertNotIn("voice", self.api.factory.call_args.kwargs)
                self.assertEqual(body["prompt"], expected)
                self.assertEqual(body["prompt"].count("<Image1>"), 1)
                self.assertEqual(len(body["images"]), 1)
                self.assertEqual(body["moderation"], "strict")
                self.assertFalse(state["uncertain"])
                self.assertIsNone(self.api.library.get("pending"))
                self.assertNotIn("prompt", state)
                saved = self.client.get("/api/settings").json()
                self.assertEqual((saved["prompt_mode"], saved["prompt"]), (prompt_mode, prompt))
        proc.assert_not_called()

    def test_avatar_ignores_stale_camera_without_reusing_consent(self):
        self.api.put_key()
        self.api.probe.assert_called_once_with("vidu")
        self.api.probe.reset_mock()
        options = dict(self.api.options(), mode="avatar", microphone_consent=True, prompt="测试人设",
                       avatar_greeting="简短问好", camera_name="stale camera", camera="stale-device")
        result = self.client.post("/api/start", json=options)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["camera"], "")
        self.api.wait_for("waiting")
        self.api.video.check.return_value = 4
        self.assertEqual(self.api.wait_for("running")["mode"], "avatar")
        self.api.probe.assert_called_once_with("vidu", audio=True)
        params = self.api.factory.call_args.kwargs
        self.assertEqual((params["mode"], params["prompt"], params["greeting"]), ("avatar","测试人设","简短问好"))
        self.assertEqual(params["voice"], "Serena")
        self.assertIs(params["microphone_consent"], True)
        self.assertEqual((params["camera_id"], params["camera_name"]), ("", ""))
        prefs = self.client.get("/api/settings").json()
        self.assertNotIn("microphone_consent", prefs)
        self.assertEqual(prefs["camera"], "stale-device")
        self.assertEqual(self.client.put("/api/settings", json={**prefs,"mode":"edit"}).status_code, 409)
        self.client.post("/api/stop")
        self.api.wait_for("stopped")
        self.api.video.close.assert_called_once()
        self.assertEqual(self.client.post("/api/start", json={**prefs,"consent":True}).status_code, 422)
        self.api.camera.assert_not_called()
        self.api.check_camera.assert_not_called()
        self.assertIsNone(self.api.library.get("pending"))

    def test_missing_audio_endpoint_rejects_before_billing(self):
        self.api.put_key()
        self.api.probe.side_effect = rtc_worker.SessionError("没有可用的麦克风")
        options = dict(self.api.options(), mode="avatar", microphone_consent=True, camera="", camera_name="")
        self.assertEqual(self.client.post("/api/start", json=options).status_code, 200)
        state = self.api.wait_for("error")
        self.assertIn("麦克风", state["error"])
        self.assertFalse(state["uncertain"])
        self.api.factory.assert_not_called()
        self.assertIsNone(self.api.library.get("pending"))
        self.api.check_camera.assert_not_called()

    def test_xmax_edit_requires_camera_and_no_microphone(self):
        self.api.put_key("xmax")
        self.api.probe.reset_mock()
        options = dict(self.api.options("xmax"), mode="edit", prompt_mode="full",
                       prompt="  根据参考图换装，保留场景。\n", avatar_greeting="仅用于数字人", avatar_voice="Tina")
        self.assertEqual(self.client.post("/api/start", json={**options, "camera":""}).status_code, 409)
        self.assertEqual(self.client.post("/api/start", json={**options, "microphone_consent":True}).status_code, 422)
        self.assertEqual(self.client.post("/api/start", json=options).status_code, 200)
        self.api.wait_for("waiting")
        self.api.camera.assert_called_once()
        self.api.probe.assert_called_once_with("xmax")
        self.assertEqual(self.api.factory.call_args.args, ("xmax",))
        params = self.api.factory.call_args.kwargs
        self.assertEqual((params["mode"], params["prompt"], params["greeting"]), ("edit", options["prompt"], ""))
        self.assertEqual(params["prompt_mode"], "full")
        self.assertNotIn("voice", params)
        self.assertNotIn("Tina", str(params))
        self.assertEqual((params["camera_id"], params["camera_name"]), ("example-id", "Mock input"))
        self.assertIs(params["microphone_consent"], False)
        self.client.post("/api/stop")
        self.api.wait_for("stopped")


class ModeIsolation(unittest.TestCase):
    def test_mode_specific_prompts_and_defaults(self):
        self.assertEqual(modes.compose_prompt("edit","换装","编辑前缀"), "编辑前缀\n换装")
        self.assertEqual(modes.compose_prompt("avatar"," 聊天人设 ","编辑前缀"), "聊天人设")
        self.assertIn("中文", modes.compose_prompt("avatar","","编辑前缀"))
        for provider in ("xmax", "vidu"):
            self.assertEqual(modes.compose_prompt("edit", " \t\n", "编辑前缀", prompt_mode="full",
                                                  provider=provider), "编辑前缀")
            self.assertEqual(modes.compose_prompt("edit", "  保留参考图发型 \n", "编辑前缀",
                                                  provider=provider), "编辑前缀\n保留参考图发型")
        self.assertEqual(modes.compose_prompt("avatar", "  ", "编辑前缀", provider="vidu", prompt_mode="full"),
                         modes.PERSONA)
        with self.assertRaises(ValueError):
            modes.compose_prompt("interact","一起喝茶","编辑前缀")

    def test_worker_rejects_spurious_permission_and_wrong_source(self):
        cfg = dict(mode="avatar", microphone_consent=True, camera="", camera_id="", output="out",
                   preview="sample", bounds=[1280,720], image_length=0)
        for invalid in ({"microphone_consent":False}, {"microphone_consent":1}, {"camera":"camera"},
                        {"camera_id":"id"}, {"render_uid":"uid"}, {"mode":"interact"}, {"voice":"Serena"},
                        {"mode":"edit","camera_id":"id","camera":"camera"}):
            with self.assertRaises(ValueError):
                raw = json.dumps({**cfg, **invalid}).encode()+b"\n"
                rtc_worker._read_input(io.BytesIO(raw), "vidu")
        rtc_worker._read_input(io.BytesIO(json.dumps(cfg).encode()+b"\n"), "vidu")

    def test_avatar_does_not_use_editing_control_or_prompt(self):
        with patch("server.vidu_avatar.ViduAvatarClient") as avatar, patch("server.vidu_api.ViduClient") as edit:
            client = avatar.return_value
            client.create.return_value.live_id = "mock-avatar"
            client.wait_ended.return_value = {"status":"ended"}
            v = rtc_worker.VideoSession("vidu", mode="avatar", microphone_consent=True, prompt_mode="full",
                    credentials={"api_key":"vda_mock","region":"cn"}, camera_id="", camera_name="",
                    output_name="mock", reference=b"test", prompt="参考图里的小助手", greeting="早安", resolution="1080p")
            v._open_vidu(threading.Event())
            client.create.assert_called_once_with("参考图里的小助手", images=["data:image/png;base64,dGVzdA=="],
                                                  resolution="1080p", greeting="早安", voice="Serena")
            edit.assert_not_called()
            v.close()
            client.connect.return_value.hangup.assert_called_once()
            client.wait_ended.assert_called_once_with("mock-avatar", timeout=6)
