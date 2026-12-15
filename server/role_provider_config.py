"""Per-provider role replacement credentials, stored in Windows Credential Manager."""

from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import re
from threading import RLock
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, SecretStr
from starlette.concurrency import run_in_threadpool

if __package__:
    from .credentials import CredentialStore
else:
    from credentials import CredentialStore


_NO_CACHE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_KEY = re.compile(r"[!-~]{8,512}\Z", re.ASCII)
_STORAGE = "Windows 凭据管理器暂不可用，请检查当前用户环境。"


class ConfigInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    api_key: SecretStr | None = None
    region: Literal["cn", "global"] | None = None


class ConfigError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class RoleProviderConfigService:
    provider: str
    name: str
    key_prefix: str

    def __init__(self, *, data_dir=None, store=None):
        path = Path(data_dir or os.environ.get("ROLECHANGE_DATA_DIR") or Path(__file__).resolve().parent)
        normalized = os.path.normcase(str(path.expanduser().resolve())).casefold()
        self.target = f"RoleChange/Video/{self.name}/" + hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        self.store = store if store is not None else CredentialStore()
        self._lock = RLock()

    @property
    def invalid_message(self):
        return f"请检查 {self.name} 服务区域和以 {self.key_prefix} 开头的 API Key。"

    def _key(self, value):
        key = value.get_secret_value().strip() if value else ""
        if key and (not key.startswith(self.key_prefix) or len(key) < len(self.key_prefix) + 5
                    or not _KEY.fullmatch(key)):
            raise ConfigError(400, self.invalid_message)
        return key

    def _read(self):
        try:
            value = self.store.read(self.target)
            if value is None:
                return None
            parsed = ConfigInput.model_validate(json.loads(value))
            key = self._key(parsed.api_key)
            if not key or parsed.region is None:
                raise ValueError("Incomplete provider configuration")
            return {"api_key": key, "region": parsed.region}
        except Exception:
            raise ConfigError(503, _STORAGE) from None

    @staticmethod
    def _public(record=None, storage_available=True):
        return {"configured": record is not None, "storage_available": storage_available,
                "region": record["region"] if record else "cn"}

    def status(self):
        with self._lock:
            try:
                return self._public(self._read())
            except ConfigError:
                return self._public(storage_available=False)

    def resolve_credentials(self):
        """Return a private snapshot for one session lifetime."""
        with self._lock:
            return self._read()

    def save(self, body):
        supplied = self._key(body.api_key)
        with self._lock:
            previous = self._read() or {}
            key = supplied or previous.get("api_key")
            if not key:
                raise ConfigError(400, f"请先输入 {self.name} API Key。")
            record = {"api_key": key, "region": body.region or previous.get("region", "cn")}
            try:
                self.store.write(self.target, json.dumps(record, separators=(",", ":")))
            except Exception:
                raise ConfigError(503, _STORAGE) from None
            return self._public(record)

    def delete(self):
        with self._lock:
            try:
                self.store.delete(self.target)
            except Exception:
                raise ConfigError(503, _STORAGE) from None
            return self._public()


async def _parse(request, invalid_message):
    # FastAPI's normal validation responses may echo submitted values.
    with suppress(Exception):
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > 8192:
                break
            content.extend(chunk)
        else:
            return ConfigInput.model_validate(json.loads(content))
    raise ConfigError(400, invalid_message)


def create_router(service, *, media_ready=None):
    router = APIRouter(prefix=f"/api/{service.provider}", tags=[f"{service.provider}-config"])

    async def respond(operation, request=None):
        try:
            args = () if request is None else (await _parse(request, service.invalid_message),)
            result = await run_in_threadpool(operation, *args)
            if media_ready is not None:
                result["media_ready"] = await run_in_threadpool(media_ready)
            return JSONResponse(result, headers=_NO_CACHE)
        except ConfigError as error:
            return JSONResponse({"detail": str(error)}, status_code=error.status, headers=_NO_CACHE)

    @router.get("/config")
    async def get_config():
        return await respond(service.status)

    @router.put("/config")
    async def put_config(request: Request):
        return await respond(service.save, request)

    @router.delete("/config")
    async def delete_config():
        return await respond(service.delete)

    return router

