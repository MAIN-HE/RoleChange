"""Install pinned archives and the standalone Web SDK after first-run confirmation.

The only provider operations here are local DLL probes in separate processes.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from urllib.parse import urljoin, urlsplit
from zipfile import ZipFile, BadZipFile

import requests
from .rtc_worker import probe, SessionError
from .xmax_media import LABEL as XMAX_LABEL, SDK_VERSION as XMAX_SDK

ROOT = Path(__file__).resolve().parents[1]
STAMP = ROOT / "components.ready"


@dataclass(frozen=True)
class Component:
    name: str
    cache: str
    url: str
    digest: str
    size: int
    # An allowlist of archive members, or one fixed destination for a plain file.
    members: dict[str, str] | str


WHEEL = "pyvirtualcam-0.15.0-cp312-cp312-win_amd64.whl"
V = "AliVCSDK_ARTC-7.6.0/x64/Release/"
X_PACKAGE = f"XmaxSDK-{XMAX_SDK}-windows-x64"
X = X_PACKAGE + "/"
V_DLLS = "AliRTCSdk alivcffmpeg alivcx265 PluginAAC x264".split()
X_DLLS = """XmaxSDK agora_rtc_sdk libaosl libagora-fdkaac libagora-ffmpeg libagora-soundtouch
video_dec video_enc libagora_video_encoder_extension libagora_video_av1_encoder_extension
libagora_video_quality_analyzer_extension glfw3 libagora_clear_vision_extension
libagora_content_inspect_extension""".split()
PY_FILES = [
    "pyvirtualcam/" + f for f in ("__init__.py", "_version.py", "camera.py", "util.py",
    "_native_windows_obs.cp312-win_amd64.pyd", "_native_windows_unity_capture.cp312-win_amd64.pyd")
] + ["pyvirtualcam-0.15.0.dist-info/" + f for f in ("licenses/LICENSE", "METADATA", "WHEEL", "top_level.txt", "RECORD")]
NOTICES = ["LICENSE", "THIRD_PARTY.md", "licenses/nlohmann-json-MIT.txt",
           "licenses/agora/IAgoraRtcEngine.h", "licenses/agora/dependencies.json"]
VIDU_WEB = Component(
    "Vidu S3 实时编辑 Web SDK", "rtc/vidu/aliyun-rtc-sdk-7.1.9.js",
    "https://g.alicdn.com/apsara-media-box/imp-web-rtc/7.1.9/aliyun-rtc-sdk.js",
    "8100338351ce622a1d25e26997247e55b09135f458b90e748995b357ce26e376", 968769,
    "modules/vidu-rtc/runtime/aliyun-rtc-sdk.js",
)
COMPONENTS = (
    Component("pyvirtualcam", "pyvirtualcam.zip",
              "https://files.pythonhosted.org/packages/e4/7b/62f987f4c204d23e9e71b90997f9d9dca83dd05a7997001b11af9721d1a6/" + WHEEL,
              "761f8d25e96d7987e0c383ac144bd5d314b9d4edee07e844f057dfb6c8ddb6da", 189615,
              {f: "runtime/Lib/site-packages/" + f for f in PY_FILES}),
    Component("Vidu S3 原生 SDK", "rtc/vidu/aliyun-artc-7.6.0.zip",
              "https://alivc-demo-cms.alicdn.com/versionProduct/sdk/rtc/windows/AliVCSDK_ARTC-7.6.0.zip",
              "5b2d2f5ca7055de5dab1486b6c635abaad02e7ab0137c68b95183523d3585266", 104740687,
              {V + n + ".dll": "modules/vidu-rtc/runtime/" + n + ".dll" for n in V_DLLS}),
    VIDU_WEB,
    Component(XMAX_LABEL, f"rtc/xmax/xmax-sdk-{XMAX_SDK}.zip",
              f"https://github.com/Xmax-AI/XmaxSDK-Windows/releases/download/{XMAX_SDK}/{X_PACKAGE}.zip",
              "368ca2cd02dc8baa6ef20438d67ef926c6b952952292029453113b7424cd4f1a", 53414324,
              {**{X + "bin/" + n + ".dll": "modules/xmax-rtc/runtime/" + n + ".dll" for n in X_DLLS},
               **{X + f: "modules/xmax-rtc/runtime/" + f for f in NOTICES},
               X + "share/XmaxSDK/THIRD_PARTY_NOTICES.txt": "modules/xmax-rtc/runtime/THIRD_PARTY_NOTICES.txt"}),
)
TOTAL = sum(c.size for c in COMPONENTS)


class SetupError(Exception):
    pass


def emit(message, **status):
    print(json.dumps(dict(message=message, **status)), flush=True)


def verify(stream, item):
    if stream.seek(0, os.SEEK_END) != item.size:
        return False
    stream.seek(0)
    return hashlib.file_digest(stream, "sha256").hexdigest() == item.digest


def download(item, target, transferred):
    url = item.url
    with requests.Session() as client:
        client.trust_env = False
        for _ in range(6):
            if urlsplit(url).scheme != "https":
                raise SetupError("下载地址异常，请检查网络后重试。")
            with client.get(url, stream=True, timeout=(12, 45), allow_redirects=False) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status_code != 200:
                    raise SetupError(item.name + " 下载失败，请检查网络或查看离线准备说明。")
                received = 0
                staging = tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False)
                partial = Path(staging.name)
                try:
                    with staging as out:
                        for part in response.iter_content(256 * 1024):
                            received += len(part)
                            if received > item.size:
                                raise SetupError(item.name + " 文件大小异常，已取消安装。")
                            out.write(part)
                            emit("正在下载 " + item.name + "  ·  %.1f / %.1f MiB" %
                                 (received / 1048576, item.size / 1048576),
                                 percent=int(94 * (transferred + received) / TOTAL))
                        out.flush()
                        if received != item.size or not verify(out, item):
                            raise SetupError(item.name + " 文件校验失败，请更换网络后重试。")
                    partial.replace(target)
                finally:
                    partial.unlink(missing_ok=True)
                return
    raise SetupError("组件下载重定向异常，请检查网络或查看离线说明。")


def _install_file(src, relative, expected=None):
    # Never use a downloaded path as a filesystem destination.
    dest = ROOT / relative
    if not dest.resolve().is_relative_to(ROOT):
        raise SetupError("组件目录指向外部位置，请重新解压软件。")
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = tempfile.NamedTemporaryFile(dir=dest.parent, delete=False)
    staged = Path(staging.name)
    try:
        with staging as out:
            shutil.copyfileobj(src, out)
            if expected is not None and not verify(out, expected):
                raise SetupError(expected.name + " 文件校验失败，未安装。")
        staged.replace(dest)
    finally:
        staged.unlink(missing_ok=True)


def install(item, cache, transferred):
    target = cache / item.cache
    target.parent.mkdir(parents=True, exist_ok=True)
    emit("正在校验 " + item.name, percent=int(94 * transferred / TOTAL))
    if not target.is_file() or target.stat().st_size != item.size:
        download(item, target, transferred)
    else:
        with target.open("rb") as existing:
            valid = verify(existing, item)
        if not valid:
            download(item, target, transferred)
    with target.open("rb") as stream:
        if not verify(stream, item):
            raise SetupError(item.name + " 缓存校验失败，未安装。")
        if isinstance(item.members, str):
            stream.seek(0)
            _install_file(stream, item.members, item)
            return
        with ZipFile(stream) as package:
            for member, relative in item.members.items():
                with package.open(member) as src:
                    _install_file(src, relative)


def prepare(cache):
    # No writes to either the app directory or cache before user confirmation.
    STAMP.unlink(missing_ok=True)
    with tempfile.TemporaryFile(dir=ROOT):
        pass
    done = 0
    for item in COMPONENTS:
        install(item, cache, done)
        done += item.size
    for i, (engine, label) in enumerate((("vidu", "Vidu S3"), ("xmax", XMAX_LABEL))):
        emit("正在验证 " + label + " 本地视频组件", percent=95 + 3 * i)
        probe(engine)
    portable = ROOT / "portable.txt"
    if portable.is_file():
        STAMP.write_text(portable.read_text(encoding="ascii").strip() + "\n", encoding="ascii")
    emit("视频组件已就绪，正在打开工作台", percent=100, ready=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "RoleChange/components")
    parser.add_argument("--vidu-web-only", action="store_true", help="Prepare just the Web SDK for development")
    args = parser.parse_args()
    try:
        if args.vidu_web_only:
            install(VIDU_WEB, args.cache, 0)
        else:
            prepare(args.cache)
        return 0
    except SetupError as exc:
        emit(str(exc), error=True)
    except requests.RequestException:
        emit("网络连接失败。请检查网络后重试，或查看组件说明使用离线缓存。", error=True)
    except SessionError:
        emit("组件无法加载。请检查微软 VC++ x64 运行库和 Windows 媒体组件。", error=True, runtime=True)
    except (PermissionError, FileNotFoundError):
        emit("无法写入组件。请将整个压缩包解压到可写位置，并关闭其他副本。", error=True)
    except (BadZipFile, KeyError):
        emit("组件内容不完整，请核对安装包后重试。", error=True)
    except OSError:
        emit("无法写入文件，请检查磁盘空间、目录权限和文件占用。", error=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
