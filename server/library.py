"""Local-only image originals, previews and application state."""
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile
import threading
import time
from typing import Literal

from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .modes import DEFAULT_AVATAR_VOICE, Mode, valid_avatar_voice, valid_mode

MAX_IMAGE_BYTES = 100 * 1024**2
MAX_PIXELS = 40_000_000
SUBMISSION_LIMITS = {"vidu": 10 * 1024**2, "xmax": 10 * 1024**2}
IMAGE_ID = r"[a-f0-9]{64}"
_SERVER = Path(__file__).resolve().parent


class PublicError(ValueError):
    """Fixed messages safe for the local UI."""


class ModeDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    provider: Literal["vidu", "xmax"] = "vidu"
    prompt: str = Field(default="", max_length=1800)
    prompt_mode: Literal["supplement", "full"] = "supplement"
    image_id: str = Field(default="", pattern=rf"^(?:{IMAGE_ID})?$")
    resolution: Literal["720p", "1080p"] = "720p"
    # The other engine has its own last selection. Changing local Xmax canvas
    # size must not change the next Vidu service request.
    inactive_resolution: Literal["720p", "1080p"] = "720p"

    @field_validator("prompt", "camera", "camera_name", "output", "avatar_greeting", check_fields=False)
    @classmethod
    def clean_text(cls, value):
        if "\0" in value:
            raise ValueError("不支持空字符")
        value.encode("utf-8")
        return value


class Settings(ModeDraft):
    mode: Mode = "edit"
    drafts: dict[Mode, ModeDraft] = Field(default_factory=dict)
    avatar_greeting: str = Field(default="", max_length=200)
    avatar_voice: str = DEFAULT_AVATAR_VOICE
    camera: str = Field(default="", max_length=512)
    camera_name: str = Field(default="", max_length=512)
    output: str = Field(default="", max_length=512)
    preview: bool = True
    xmax_model: Literal["x2.2", "x2.2-flash"] = "x2.2"
    xmax_adaptive: bool = True
    xmax_uplink: int = Field(default=1, ge=1, le=5)
    xmax_downlink: int = Field(default=1, ge=1, le=5)

    @field_validator("avatar_voice")
    @classmethod
    def check_avatar_voice(cls, value):
        if not valid_avatar_voice(value):
            raise ValueError("请从音色列表中选择。")
        return value

    @model_validator(mode="after")
    def match_engines(self):
        if not valid_mode(self.mode, self.provider) or self.mode in self.drafts or any(
                not valid_mode(mode, draft.provider) for mode, draft in self.drafts.items()):
            raise ValueError("工作模式与引擎配置不匹配")
        return self


def _portrait_index():
    """Resolve only packaged IDs. Requests specify a digest, never a path."""
    manifest = _SERVER / "avatar_presets.json"
    try:
        if manifest.is_symlink() or not manifest.is_file() or manifest.stat().st_size > 65536:
            return {}
        records = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(records, list):
            return {}
        index = {}
        for record in records:
            name, digest = record["id"], record["sha256"]
            if not re.fullmatch(r"[a-z]{1,32}", name) or not re.fullmatch(IMAGE_ID, digest):
                return {}
            path = _SERVER / "portraits" / (name + ".png")
            if digest in index or path in index.values():
                return {}
            index[digest] = path
        return index
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        # A damaged preset manifest must not prevent access to user uploads.
        return {}


def _read_portrait(path, digest):
    """Verify the same in-memory bytes used for preview or submission."""
    try:
        if (path.parent.is_symlink() or path.parent.is_junction() or path.is_symlink()
                or not path.is_file() or not 0 < path.stat().st_size <= MAX_IMAGE_BYTES):
            raise PublicError("内置数字人形象不可用，请检查程序文件。")
        data = path.read_bytes()
    except OSError:
        raise PublicError("内置数字人形象无法读取，请检查程序文件。") from None
    if hashlib.sha256(data).hexdigest() != digest:
        raise PublicError("内置数字人形象校验失败，请检查程序文件。")
    return io.BytesIO(data)


def normalize(source, *, edge=1536):
    """Retain the original EXIF, aspect padding and LANCZOS policy for submission."""
    try:
        with Image.open(source, formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > MAX_PIXELS:
                raise PublicError("参考图不能超过 4000 万像素。")
            clean = ImageOps.exif_transpose(image).convert("RGB")
            original = clean.size
            clean.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            w, h = clean.size
            target = (max(w, (h + 3) // 4), max(h, (w + 3) // 4))
            result = Image.new("RGB", target, "white")
            result.paste(clean, ((target[0] - w) // 2, (target[1] - h) // 2))
            output = io.BytesIO()
            result.save(output, format="PNG")
            return output.getvalue(), original
    except PublicError:
        raise
    except (OSError, SyntaxError, ValueError, OverflowError, Image.DecompressionBombError):
        raise PublicError("图片无效，请使用 4000 万像素以内的 PNG、JPEG 或 WebP。") from None


class Library:
    def __init__(self, directory):
        self.directory = Path(directory)
        self._portraits = _portrait_index()
        self.folder = self.directory / "images"
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(self.directory / "rolechange.sqlite3", check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript("""
            CREATE TABLE IF NOT EXISTS options(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS images(id TEXT PRIMARY KEY, name TEXT NOT NULL,
                width INTEGER, height INTEGER, size INTEGER, added INTEGER);
        """)

    def close(self):
        with self._lock:
            self._db.close()

    def get(self, key, default=None):
        with self._lock:
            row = self._db.execute("SELECT value FROM options WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def put(self, key, value):
        with self._lock, self._db:
            self._db.execute("REPLACE INTO options VALUES(?,?)", (key, json.dumps(value)))

    def settings(self):
        # Migrate 1.3/1.4 data only at the SQLite boundary. Never reinterpret
        # a start request for a retired mode as consent to use a camera.
        with self._lock:
            stored = self.get("settings", {})
            drafts = stored.get("drafts", {})
            if (stored.get("mode") != "interact" and "interact" not in drafts
                    and "interact_source" not in stored and "inactive_interact_prompt" not in stored):
                return Settings.model_validate(stored)
            source = stored.pop("interact_source", "camera")
            inactive = stored.pop("inactive_interact_prompt", "")
            retired = drafts.pop("interact", {})
            if stored.get("mode") == "interact":
                retired = stored.copy()
                # Only the edit draft may supply an image or prompt. Preserve
                # both engines' canvas choices when switching back to Xmax.
                edit = drafts.pop("edit", None)
                if edit is None:
                    draft = ModeDraft(provider="xmax", resolution=stored.get("resolution", "720p"),
                                      inactive_resolution=stored.get("inactive_resolution", "720p"))
                else:
                    draft = ModeDraft.model_validate(edit)
                    if draft.provider != "xmax":
                        draft.provider = "xmax"
                        draft.resolution, draft.inactive_resolution = draft.inactive_resolution, draft.resolution
                stored.update(mode="edit", **draft.model_dump())
            settings = Settings.model_validate(stored)
            # Keep retired text recoverable locally without exposing it to a
            # current mode, the settings API or either provider.
            archive = {source: retired.get("prompt", ""),
                       "camera" if source == "reference" else "reference": inactive}
            with self._db:
                if any(archive.values()):
                    self._db.execute("INSERT OR IGNORE INTO options VALUES('legacy_xmax_prompts',?)",
                                     (json.dumps(archive),))
                self._db.execute("REPLACE INTO options VALUES('settings',?)", (settings.model_dump_json(),))
            return settings

    def _uploaded(self, digest):
        return self._db.execute("SELECT * FROM images WHERE id=?", (digest,)).fetchone()

    def _record(self, digest):
        """Uploaded copies take precedence. None denotes a read-only portrait."""
        if not re.fullmatch(IMAGE_ID, digest):
            raise PublicError("请选择有效的角色参考图。")
        row = self._uploaded(digest)
        if row is None and digest not in self._portraits:
            raise PublicError("未找到参考图，请重新选择素材或检查内置形象。")
        return row

    @staticmethod
    def _public(row):
        return dict(row, url=f"/api/assets/{row['id']}")

    def assets(self):
        with self._lock:
            return [self._public(row) for row in self._db.execute("SELECT * FROM images ORDER BY added DESC")]

    def selected_assets(self):
        """Restore only the active selection and saved drafts, without opening any files."""
        with self._lock:
            settings = self.settings()
            drafts = (settings, *settings.drafts.values())
            ids = dict.fromkeys(draft.image_id for draft in drafts if draft.image_id)
            selected = []
            for digest in ids:
                row = self._uploaded(digest)
                if row is not None:
                    selected.append(self._public(row))
            return selected

    def upload(self, source, filename):
        name = (Path(filename or "角色参考图").name or "角色参考图")[:160]
        digest = hashlib.sha256()
        length = 0
        with NamedTemporaryFile(dir=self.folder, delete=False) as stage:
            staged = Path(stage.name)
        try:
            with staged.open("wb") as dest:
                while chunk := source.read(1024 * 1024):
                    length += len(chunk)
                    if length > MAX_IMAGE_BYTES:
                        raise PublicError("原图不能超过 100 MB。")
                    digest.update(chunk)
                    dest.write(chunk)
            key = digest.hexdigest()
            with staged.open("rb") as stream:
                content, (width, height) = normalize(stream)
            with self._lock, self._db:
                staged.replace(self.folder / key)
                self._thumbnail(key, content)
                self._db.execute("REPLACE INTO images VALUES(?,?,?,?,?,?)",
                                 (key, name, width, height, length, time.time_ns()))
                return self._public(self._record(key))
        finally:
            staged.unlink(missing_ok=True)

    def _thumbnail(self, digest, content):
        with Image.open(io.BytesIO(content)) as img:
            img.thumbnail((512, 512), Image.Resampling.LANCZOS)
            img.save(self.folder / (digest + ".png"), "PNG")

    def thumbnail(self, digest):
        with self._lock:
            if self._record(digest) is None:
                with _read_portrait(self._portraits[digest], digest) as source:
                    return normalize(source, edge=512)[0]
            path = self.folder / (digest + ".png")
            if not path.is_file():
                self._thumbnail(digest, self.reference(digest, "vidu"))
            return path.read_bytes()

    def reference(self, digest, provider):
        with self._lock:
            row = self._record(digest)
            if row is None:
                original = _read_portrait(self._portraits[digest], digest)
            else:
                path = self.folder / digest
                if not path.is_file() or not 0 < path.stat().st_size == row["size"] <= MAX_IMAGE_BYTES:
                    raise PublicError("已保存的参考图无法读取，请重新上传。")
                original = path.open("rb")
            with original as source:
                if row is not None and hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise PublicError("已保存的参考图校验失败，请重新上传。")
                source.seek(0)
                content, _ = normalize(source)
                if provider == "xmax":
                    # This SDK infers the media type from the header. Vidu's
                    # data URI stays PNG. Only use a cleaned, pixel-identical JPEG.
                    from .jpeg_reference import compact_jpeg
                    content = compact_jpeg(source, content)
        if len(content) > SUBMISSION_LIMITS[provider]:
            raise PublicError("处理后的参考图超过所选引擎 10 MB 限制。")
        return content

    def remove(self, digest):
        with self._lock, self._db:
            if self._record(digest) is None:
                raise PublicError("内置数字人形象为只读，无法删除。")
            (self.folder / digest).unlink(missing_ok=True)
            (self.folder / (digest + ".png")).unlink(missing_ok=True)
            self._db.execute("DELETE FROM images WHERE id=?", (digest,))
            options = self.settings()
            changed = False
            for draft in (options, *options.drafts.values()):
                if draft.image_id == digest:
                    draft.image_id = ""
                    changed = True
            if changed:
                self._db.execute("REPLACE INTO options VALUES('settings',?)", (options.model_dump_json(),))
