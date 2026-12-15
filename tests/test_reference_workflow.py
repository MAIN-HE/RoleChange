"""Offline upgrade and rejection coverage for the retired Xmax interaction workflow."""
import io
import json
import unittest

from server import rtc_worker
from server.library import Library, PublicError
from server.tasks import Tasks
from tests import test_application as fixtures


class Upgrade(unittest.TestCase):
    def setUp(self):
        self.api = fixtures.LocalAPI()
        self.addCleanup(self.api.doCleanups)
        self.api.setUp()
        self.client = self.api.client
        self.library = self.api.library
        self.edit = dict(provider="vidu", prompt="保留衣着", image_id="a"*64,
                         resolution="1080p", inactive_resolution="720p")
        self.avatar = dict(provider="vidu", prompt="今天是导游", image_id="b"*64,
                           resolution="1080p", inactive_resolution="720p")
        self.legacy = dict(provider="xmax", prompt="过期互动内容", image_id="c"*64,
                           resolution="1080p", inactive_resolution="720p")
        self.shared = dict(camera="example-id", camera_name="模拟输入", output="模拟输出", preview=False,
                           avatar_greeting="欢迎光临", xmax_model="x2.2-flash", xmax_adaptive=False,
                           xmax_uplink=4, xmax_downlink=3)

    def tearDown(self):
        self.api.probe.assert_not_called()
        self.api.check_camera.assert_not_called()
        self.api.camera.assert_not_called()
        self.api.output.assert_not_called()
        self.api.factory.assert_not_called()

    def migrate(self, raw):
        self.library.put("settings", raw)
        response = self.client.get("/api/settings")
        self.assertEqual(response.status_code, 200, response.text)
        new = response.json()
        self.assertEqual(new["avatar_voice"], "Serena")
        self.assertEqual(self.library.get("settings"), new)
        reopened = Library(self.api.directory)
        try:
            self.assertEqual(reopened.settings().model_dump(), new)
        finally:
            reopened.close()
        for forbidden in ("interact", "过期互动内容", "另一条旧内容", self.legacy["image_id"]):
            self.assertNotIn(forbidden, response.text)
        self.assertEqual({k: new[k] for k in self.shared}, self.shared)
        return new

    def test_13_active_interaction_restores_edit_and_both_engine_resolutions(self):
        for provider in ("vidu", "xmax"):
            with self.subTest(provider=provider):
                draft = dict(self.edit, provider=provider)
                new = self.migrate(dict(self.legacy, **self.shared, mode="interact",
                                        drafts={"edit": draft, "avatar": self.avatar}))
                self.assertEqual((new["mode"], new["provider"]), ("edit", "xmax"))
                self.assertEqual((new["prompt"], new["image_id"]), (draft["prompt"], draft["image_id"]))
                expected = ("720p", "1080p") if provider == "vidu" else ("1080p", "720p")
                self.assertEqual((new["resolution"], new["inactive_resolution"]), expected)
                self.assertEqual(new["prompt_mode"], "supplement")
                self.assertEqual(new["drafts"], {"avatar": dict(self.avatar, prompt_mode="supplement")})

    def test_14_no_edit_draft_never_reuses_interaction_image_or_prompt(self):
        for source in ("camera", "reference"):
            with self.subTest(source=source):
                new = self.migrate(dict(self.legacy, **self.shared, mode="interact", interact_source=source,
                                        inactive_interact_prompt="另一条旧内容", drafts={"avatar": self.avatar}))
                self.assertEqual((new["mode"], new["provider"]), ("edit", "xmax"))
                self.assertEqual((new["prompt"], new["image_id"]), ("", ""))
                self.assertEqual((new["resolution"], new["inactive_resolution"]), ("1080p", "720p"))
                self.assertEqual(new["prompt_mode"], "supplement")
                self.assertEqual(new["drafts"], {"avatar": dict(self.avatar, prompt_mode="supplement")})
                self.assertEqual(self.client.post("/api/start", json=dict(new, consent=True)).status_code, 409)

    def test_saved_edit_and_avatar_only_discard_retired_fields(self):
        for mode, current, other in (("edit", self.edit, {"avatar": self.avatar}),
                                     ("avatar", self.avatar, {"edit": self.edit})):
            for fields in ({}, {"interact_source": "reference", "inactive_interact_prompt": "另一条旧内容"}):
                with self.subTest(mode=mode, legacy_fields=list(fields)):
                    new = self.migrate(dict(current, **self.shared, **fields, mode=mode,
                                            drafts=dict(other, interact=self.legacy)))
                    expected = {key: dict(draft, prompt_mode="supplement") for key, draft in other.items()}
                    self.assertEqual(new, dict(current, **self.shared, mode=mode, drafts=expected,
                                               prompt_mode="supplement", avatar_voice="Serena"))

    def test_retired_text_remains_only_in_local_archive(self):
        self.migrate(dict(self.edit, **self.shared, mode="edit", interact_source="reference",
                          inactive_interact_prompt="另一条旧内容", drafts={"interact": self.legacy}))
        self.assertEqual(self.library.get("legacy_xmax_prompts"),
                         {"reference": self.legacy["prompt"], "camera": "另一条旧内容"})

    def test_upgrade_never_clears_unconfirmed_cloud_session(self):
        self.library.put("pending", "xmax")
        self.library.put("settings", dict(self.legacy, mode="interact", drafts={"edit": self.edit}))
        tasks = Tasks(self.library, {})
        self.addCleanup(tasks.shutdown)
        state = tasks.status()
        self.assertEqual((state["mode"], state["provider"], state["uncertain"]), ("edit", "xmax", True))
        self.assertFalse(state["can_recheck"])
        with self.assertRaisesRegex(PublicError, "上次会话"):
            tasks.start(self.library.settings())
        self.assertEqual(self.library.get("pending"), "xmax")

    def test_api_cannot_reactivate_old_workflow_or_overwrite_settings(self):
        base = self.client.get("/api/settings").json()
        good = {**base, **self.shared, **self.edit, "provider": "xmax"}
        for invalid in ({"mode": "interact"}, {"mode": "interact", "provider": "vidu"},
                        {"mode": "avatar"}, {"interact_source": "reference"}, {"interact_source": "camera"},
                        {"inactive_interact_prompt": ""}, {"drafts": {"interact": self.legacy}}):
            with self.subTest(invalid=invalid):
                body = {**good, **invalid}
                self.assertEqual(self.client.put("/api/settings", json=body).status_code, 422)
                body.update(consent=True, microphone_consent=body["mode"] == "avatar")
                self.assertEqual(self.client.post("/api/start", json=body).status_code, 422)
        self.assertEqual(self.client.get("/api/settings").json(), base)
        self.assertIsNone(self.library.get("pending"))
        self.assertIn(self.client.post("/api/instruction", json={"run_id": "a"*32, "prompt": "测试"}).status_code,
                      (404, 405))
        state = self.client.get("/api/status").json()
        self.assertFalse(any(k.startswith(("interact", "instruction")) or k == "run_id" for k in state))


class WorkerInput(unittest.TestCase):
    def test_retired_fields_modes_and_camera_bypass_rejected_before_sdk(self):
        base = dict(mode="edit", microphone_consent=False, camera_id="test-id", camera="test-input",
                    output="output", preview="preview", image_length=1, bounds=[1280, 720],
                    api_key="uk-test", region="cn", prompt="编辑", xmax_model="x2.2",
                    xmax_adaptive=True, xmax_uplink=1, xmax_downlink=1)

        def decode(**changes):
            pipe = io.BytesIO(json.dumps({**base, **changes}).encode() + b"\nx")
            return rtc_worker._read_input(pipe, "xmax")

        self.assertEqual(decode(), (base, b"x"))
        for invalid in ({"mode": "interact"}, {"mode": "avatar", "microphone_consent": True,
                                                "camera": "", "camera_id": ""},
                        {"camera": ""}, {"camera_id": ""}, {"microphone_consent": True},
                        {"interact_source": "camera"}, {"instruction_slot": "retired"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                decode(**invalid)
