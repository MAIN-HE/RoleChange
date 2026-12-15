"""Synthetic video on an unregistered high slot, never a product or physical camera."""
from contextlib import contextmanager
import ctypes as c
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import winreg

from server import devices

CAMERA = Path(__file__).resolve().parents[1] / 'modules' / 'virtual-camera'
BUILD = CAMERA / '.build'


def _success(status):
    if status:
        raise c.WinError(status)


@contextmanager
def _private_hive(path: Path, slot: int):
    """App-private file, no writes to HKLM, HKCU, system COM or DirectShow."""
    if slot not in range(64, 74) or path.exists() or not path.resolve().is_relative_to(BUILD.resolve()):
        raise ValueError('Use a new hive within the isolated build directory')
    api = c.WinDLL('advapi32.dll')
    api.RegLoadAppKeyW.argtypes = (c.c_wchar_p, c.POINTER(c.c_void_p), c.c_uint, c.c_uint, c.c_uint)
    api.RegOverridePredefKey.argtypes = (c.c_void_p, c.c_void_p)
    api.RegCloseKey.argtypes = (c.c_void_p,)
    hive = c.c_void_p()
    # REG_PROCESS_APPKEY = 1, excludes every other process.
    _success(api.RegLoadAppKeyW(str(path), c.byref(hive), winreg.KEY_ALL_ACCESS, 1, 0))
    try:
        # Use the stock UnityCapture naming convention. The production
        # RoleChange Camera name is restricted to the real slot 8.
        label = f'Unity Video Capture #{slot + 1}'
        cls = devices._CLASS % (0x10 + 1 + slot)
        guid = cls.split('\\', 1)[1]
        entries = {
            cls: {'': label},
            cls + r'\InprocServer32': {'': str(CAMERA / 'UnityCaptureFilter64.dll')},
            devices._CATEGORY + guid: {
                'FriendlyName': label, 'DevicePath': 'rolechange:test-only',
                'CLSID': guid, 'FilterData': b'registration-free-test',
            },
        }
        # Writes use only the private hive handle, even if HKCR remapping fails.
        for subkey, values in entries.items():
            with winreg.CreateKeyEx(hive.value, subkey, 0, winreg.KEY_WRITE) as key:
                for field, value in values.items():
                    kind = winreg.REG_BINARY if isinstance(value, bytes) else winreg.REG_SZ
                    winreg.SetValueEx(key, field, 0, kind, value)
        _success(api.RegOverridePredefKey(winreg.HKEY_CLASSES_ROOT, hive))
        try:
            yield label
        finally:
            _success(api.RegOverridePredefKey(winreg.HKEY_CLASSES_ROOT, None))
    finally:
        _success(api.RegCloseKey(hive))


def _send(arch: str, hive_path: Path) -> int:
    import cv2
    import numpy as np
    import pyvirtualcam
    from server.role_media_output import Preview, RoleMediaOutput

    frame = np.full((1080, 1920, 3), (192, 97, 31), dtype=np.uint8)
    # Only the reader can select a slot. It checks both registry views and
    # kernel objects before private registry redirection in this process.
    with subprocess.Popen([str(BUILD / f'TestFilter-{arch}.exe'), '--receive-isolated'],
                          stdout=subprocess.PIPE, cwd=CAMERA) as child:
        line = child.stdout.readline().split()
        if len(line) != 2 or line[0] != b'Ready':
            return child.wait(timeout=5)
        slot = int(line[1])
        with _private_hive(hive_path, slot) as label:
            if devices.list_outputs() != [label]:
                raise RuntimeError('No private output')
            preview = Preview()
            writer = RoleMediaOutput((1920, 1080), label, preview)
            try:
                sent = 0
                while child.poll() is None and sent < 110:
                    writer.send(frame)
                    sent += 1
                    time.sleep(0.04)
                print('pyvirtualcam', pyvirtualcam.__version__, 'synthetic_frames', sent)
                data, _ = child.communicate(timeout=5)
                print(data.decode('utf-8').strip())
                return child.returncode
            finally:
                writer.close()
                preview.close()
                if child.poll() is None:
                    child.terminate()


class VirtualOutputTests(unittest.TestCase):
    def test_setup_in_private_hives(self):
        BUILD.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=BUILD) as directory:
            test = subprocess.run(
                ['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
                 str(CAMERA / 'test' / 'PrivateSetup.ps1'), '-Scratch', directory],
                capture_output=True, timeout=20)
        self.assertEqual(test.returncode, 0, test.stderr + test.stdout)
        self.assertIn(b'conflict detection passed', test.stdout)

    def _roundtrip(self, arch):
        if not (BUILD / f'TestFilter-{arch}.exe').is_file():
            self.skipTest('Build virtual-camera test and test32 targets first.')
        with tempfile.TemporaryDirectory(dir=BUILD) as directory:
            test = subprocess.run([sys.executable, '-B', __file__, arch, str(Path(directory) / 'test.hiv')],
                                  capture_output=True, timeout=18)
        if test.returncode in (12, 13, 14):
            self.skipTest('No unregistered, idle high slot could be reserved.')
        self.assertEqual(test.returncode, 0, test.stderr + test.stdout)
        self.assertIn(b'synthetic_BgrMatched=1', test.stdout)
        self.assertRegex(test.stdout, rb'slot=(?:6[4-9]|7[0-3]) bits=')
        print(test.stdout.decode('utf-8').strip())

    def test_filter_x64(self):
        self._roundtrip('x64')

    def test_filter_x86(self):
        self._roundtrip('x86')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] in ('x64', 'x86'):
        sys.exit(_send(sys.argv[1], Path(sys.argv[2])))
    unittest.main()
