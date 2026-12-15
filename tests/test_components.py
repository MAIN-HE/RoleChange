"""Portable setup checks in temporary directories, without network, devices or SDK calls."""
from dataclasses import replace
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
from zipfile import ZipFile

from server import components


class ComponentInstall(unittest.TestCase):
    def setUp(self):
        tests = components.ROOT / "build/tests"
        tests.mkdir(parents=True, exist_ok=True)
        work = Path(self.enterContext(tempfile.TemporaryDirectory(dir=tests, prefix="离线安装 ")))
        self.root, self.cache = work / "core", work / "cache"
        self.root.mkdir()
        self.item = components.VIDU_WEB
        self.payload = (components.ROOT / self.item.members).read_bytes()
        self.assertEqual(len(self.payload), self.item.size)
        self.assertEqual(hashlib.sha256(self.payload).hexdigest(), self.item.digest)
        self.target = self.cache / self.item.cache
        self.target.parent.mkdir(parents=True)
        self.installed = self.root / self.item.members
        self.stamp = self.root / "components.ready"
        self.enterContext(patch.object(components, "ROOT", self.root))
        self.enterContext(patch.object(components, "STAMP", self.stamp))
        self.probe = self.enterContext(patch.object(components, "probe"))
        self.emit = self.enterContext(patch.object(components, "emit"))
        self.session = self.enterContext(patch.object(components.requests, "Session"))
        self.client = self.session.return_value.__enter__.return_value
        self.response = self.client.get.return_value.__enter__.return_value
        self.response.is_redirect = False
        self.response.status_code = 200

    def test_cached_script_and_only_allowlisted_archive_members_install_before_ready(self):
        self.target.write_bytes(self.payload)
        stamp = self.target.stat().st_mtime_ns
        archive = self.cache / "test-native.zip"
        with ZipFile(archive, "w") as package:
            package.writestr("lib/native.dll", b"test")
            package.writestr("unauthorized.js", b"no")
        native = components.Component("native", archive.name, "https://example.invalid",
                                      hashlib.sha256(archive.read_bytes()).hexdigest(), archive.stat().st_size,
                                      {"lib/native.dll": "modules/test/native.dll"})
        self.stamp.write_text("old")
        (self.root / "portable.txt").write_text("new")
        self.probe.side_effect = lambda _: self.assertFalse(self.stamp.exists())
        with patch.object(components, "COMPONENTS", (native, self.item)):
            components.prepare(self.cache)
        self.assertEqual(self.installed.read_bytes(), self.payload)
        self.assertEqual((self.root / "modules/test/native.dll").read_bytes(), b"test")
        self.assertFalse(list(self.root.rglob("unauthorized.js")))
        self.assertEqual(self.stamp.read_text().strip(), "new")
        self.assertEqual(self.probe.call_args_list, [call("vidu"), call("xmax")])
        self.assertEqual(self.target.stat().st_mtime_ns, stamp)
        self.session.assert_not_called()

    def test_corrupt_same_size_cache_is_replaced_with_pinned_content(self):
        self.target.write_bytes(bytes(self.item.size))
        self.response.iter_content.return_value = [self.payload[:1024], self.payload[1024:]]
        components.install(self.item, self.cache, 0)
        self.client.get.assert_called_once_with(self.item.url, stream=True, timeout=(12, 45),
                                                allow_redirects=False)
        self.assertIs(self.client.trust_env, False)
        self.assertEqual(self.target.read_bytes(), self.payload)
        self.assertEqual(self.installed.read_bytes(), self.payload)
        self.assertFalse(list(self.cache.rglob("*.part")))
        self.assertFalse(self.stamp.exists())
        self.probe.assert_not_called()

    def test_invalid_replacement_does_not_publish_or_keep_ready_marker(self):
        self.installed.parent.mkdir(parents=True)
        self.installed.write_bytes(b"previous content")
        for data in (self.payload[:-1], self.payload + b"x", bytes(self.item.size)):
            with self.subTest(size=len(data)), patch.object(components, "COMPONENTS", (self.item,)):
                self.stamp.write_text("old")
                self.response.iter_content.return_value = [data]
                with self.assertRaises(components.SetupError):
                    components.prepare(self.cache)
                self.assertFalse(self.stamp.exists() or self.target.exists())
                self.assertFalse(list(self.cache.rglob("*.part")))
                self.assertEqual(self.installed.read_bytes(), b"previous content")
        self.probe.assert_not_called()

    def test_raw_file_cannot_escape_root_or_change_during_copy(self):
        self.target.write_bytes(self.payload)
        invalid = replace(self.item, members="../outside.js")
        with self.assertRaises(components.SetupError):
            components.install(invalid, self.cache, 0)
        self.assertFalse((self.root.parent / "outside.js").exists())
        with patch.object(components.shutil, "copyfileobj", side_effect=lambda src, out: out.write(b"bad")):
            with self.assertRaises(components.SetupError):
                components.install(self.item, self.cache, 0)
        self.assertFalse(list(self.installed.parent.iterdir()))
        self.session.assert_not_called()
