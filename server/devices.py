"""Windows video device discovery. No graph or camera is opened by a list operation."""

from __future__ import annotations

import ctypes
import hashlib
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

if sys.platform == 'win32':
    import winreg


class DeviceError(RuntimeError):
    """Only fixed diagnostics suitable for display, never paths or driver error text."""


_HELPER = Path(__file__).resolve().parents[1] / 'modules' / 'virtual-camera' / 'WinDevices.exe'
_HARDWARE = re.compile(r'^\\\\\?\\(?:USB|USB4|PCI|PCIe|ACPI|I2C|AVC|1394|BTHENUM|BTHLEDEVICE)#', re.I)
_VIRTUAL = re.compile(
    r'unity[\s_-]*capture|\bobs\b|virtual|webcastmate|ai live camera|dhlive[\s-]*camera|'
    r'rolechange|虚拟|manycam|snap camera|xsplit|camo studio|ndi video|droidcam|iriun|vCam',
    re.I,
)
_ERRORS = {
    1: '无法枚举本机摄像头，请检查设备驱动后刷新。',
    2: '所选摄像头已断开或设备标识有变化，请重新选择。',
    3: 'Windows 已拒绝访问，请在摄像头隐私设置中允许桌面应用使用摄像头。',
    4: '摄像头已被占用，请关闭使用该设备的其他应用后重试。',
    5: '摄像头未返回画面，请检查连接并关闭占用摄像头的应用。',
    6: '摄像头启动失败，请检查设备占用、驱动和 Windows 隐私权限。',
}


def _run_helper(path: str = '') -> str:
    checking = bool(path)
    try:
        result = subprocess.run(
            [str(_HELPER), '--check' if checking else '--list'],
            input=path.encode('utf-8'), capture_output=True, timeout=9 if checking else 5,
            creationflags=subprocess.CREATE_NO_WINDOW, cwd=_HELPER.parent,
        )
    except subprocess.TimeoutExpired:
        raise DeviceError(_ERRORS[5 if checking else 1]) from None
    except OSError:
        raise DeviceError('本机摄像头组件无法运行，请重新安装 RoleChange。') from None
    if result.returncode:
        raise DeviceError(_ERRORS.get(result.returncode, _ERRORS[6 if checking else 1]))
    try:
        return result.stdout.decode('utf-8')
    except UnicodeError:
        raise DeviceError(_ERRORS[1]) from None


def _physical() -> dict[str, tuple[str, str]]:
    rows = []
    for row in _run_helper().splitlines():
        name, _, path = row.partition('\t')
        if name:
            rows.append((name, path))
    # Both RTC SDKs resolve names to one native ID. An ambiguous name is unsafe
    # even when just one of the devices with that name has a hardware path.
    names = Counter(name.casefold() for name, _ in rows)
    paths = Counter(path.casefold() for _, path in rows)
    cameras = {}
    for name, path in rows:
        if names[name.casefold()] != 1 or paths[path.casefold()] != 1:
            continue
        if not _HARDWARE.match(path) or _VIRTUAL.search(name):
            continue
        key = hashlib.sha256(path.casefold().encode('utf-8')).hexdigest()
        cameras[key] = (name, path)
    return cameras


def list_cameras() -> list[dict[str, str]]:
    """Read only DirectShow moniker properties. Never persist hardware serials."""
    return [{'id': key, 'name': name} for key, (name, _) in _physical().items()]


def _lookup(camera_id: str) -> tuple[str, str]:
    camera = _physical().get(camera_id)
    if not camera:
        raise DeviceError(_ERRORS[2])
    return camera


def require_camera(camera_id: str) -> str:
    return _lookup(camera_id)[0]


def preflight_camera(camera_id: str) -> str:
    """After explicit Start only. Require a sample then release before entering RTC."""
    name, path = _lookup(camera_id)
    _run_helper(path)
    if require_camera(camera_id) != name:
        raise DeviceError(_ERRORS[2])
    return name


OUTPUT_NAME = 'RoleChange Camera'
_OUR_SLOT = 8
_CLASS = r'CLSID\{5C2CD55C-92AD-4999-8666-912BD3E700%02X}'
_CATEGORY = 'CLSID\\{860BB310-5D01-11D0-BD3B-00A0C911CE86}\\Instance\\'
_FILTER64 = 'b24f98f84d2d3fdef9e93fb3f6bfe9856ae548c8582860d8f0819622c87cbd2d'
_STOCK64 = '72812f5363d8ecb45632253f8c8c888844b1b62e27616f3c8cc21064ccde25e5'


def _read(key: str, field: str = ''):
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as handle:
        return winreg.QueryValueEx(handle, field)[0]


def _valid_filter(path: str, own: bool) -> bool:
    # Never load the COM server into the API process. Only accept the verified
    # upstream binary on a local drive. Reject UNC and remote paths.
    if not isinstance(path, str) or not re.match(r'^[a-zA-Z]:\\', path):
        return False
    if 'dhlive' in path.casefold():
        return False
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    if kernel.GetDriveTypeW(path[:3]) != 3:  # DRIVE_FIXED
        return False
    file = Path(path)
    if not file.is_file() or file.stat().st_size != 157696:
        return False
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    return digest == _FILTER64 or (not own and digest == _STOCK64)


def _registered() -> dict[str, int]:
    # pyvirtualcam 0.15.0 enumerates 74 UnityCapture slots directly from HKCR.
    # Its ANSI name lookup and first-match behavior make ambiguous names unsafe.
    candidates = {}
    names = Counter()
    for slot in range(74):
        cls = _CLASS % (0x10 + slot + bool(slot))
        guid = cls.split('\\', 1)[1]
        item = _CATEGORY + guid
        try:
            name = _read(cls).rstrip()
            if not name or not name.isascii() or not name.isprintable():
                continue
            names[name] += 1
            if name == OUTPUT_NAME:
                if slot != _OUR_SLOT or _read(item, 'DevicePath') != 'rolechange:camera':
                    continue
            elif not re.fullmatch(r'Unity Video Capture(?: #\d+)?', name):
                # A product-managed filter may disappear with its owner.
                # Never inspect its files or target one of its output slots.
                continue
            if (_read(item, 'FriendlyName') != name or _read(item, 'CLSID').upper() != guid
                    or not _read(item, 'FilterData')
                    or not _valid_filter(_read(cls + r'\InprocServer32'), name == OUTPUT_NAME)):
                continue
            candidates[name] = slot
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return {name: slot for name, slot in candidates.items() if names[name] == 1}


def _sender_present(slot: int) -> bool:
    # UnityCapture_Want is created by a writer, not by an idle reader.
    # A reader can retain a handle after a writer leaves. Fail closed until
    # this client is restarted; never take ownership of another process.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenEventW.argtypes = ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p
    kernel.OpenEventW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
    event = 'UnityCapture_Want' + (chr(ord('0') + slot) if slot else '')
    handle = kernel.OpenEventW(0x00100000, False, event)
    if not handle:
        return ctypes.get_last_error() != 2  # ERROR_FILE_NOT_FOUND
    kernel.CloseHandle(handle)
    return True


def list_outputs() -> list[str]:
    return sorted(_registered(), key=lambda name: (name != OUTPUT_NAME, name))


def output_status(name: str = '') -> dict:
    registered = _registered()
    if not name:
        name = OUTPUT_NAME if OUTPUT_NAME in registered else min(registered, default=OUTPUT_NAME)
    installed = name in registered
    busy = installed and _sender_present(registered[name])
    message = ''
    if not installed:
        message = '未检测到有效的虚拟摄像头，请安装 RoleChange Camera 或重新选择输出设备。'
    elif busy:
        message = '虚拟摄像头可能正被占用，请先停止其他输出，必要时重新打开直播软件。'
    return {'name': name, 'installed': installed, 'busy': busy, 'message': message}


def require_output(name: str) -> str:
    if not name:
        raise DeviceError('请先选择虚拟摄像头。')
    status = output_status(name)
    if not status['installed'] or status['busy']:
        raise DeviceError(status['message'])
    return status['name']
