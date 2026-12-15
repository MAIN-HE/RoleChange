"""Loopback API. The per-launch secret is added by the desktop session, never by Vue."""
import hmac
from pathlib import Path
import threading
import time
from typing import Literal

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, StrictBool, model_validator

from . import devices, rtc_worker
from .library import Library, MAX_IMAGE_BYTES, PublicError, Settings
from .role_provider_config import create_router
from .tasks import Tasks
from .vidu_config import ViduConfigService
from .xmax_config import XmaxConfigService

ROOT = Path(__file__).resolve().parents[1]
CSP = ("default-src 'none'; script-src 'self'; img-src 'self' data: blob:; "
       "connect-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class Start(Settings):
    consent: StrictBool
    microphone_consent: StrictBool = False

    @model_validator(mode="after")
    def check_consent(self):
        if not self.consent or self.microphone_consent != (self.mode == "avatar"):
            raise ValueError("请确认本次会话及所需设备权限")
        return self


class Preview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview: StrictBool


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmed: Literal[True]


def problem(message, status=400):
    return JSONResponse({"detail": message}, status_code=status)


class Probe:
    """Do not block the event loop on DLL loading or repeat probes for every settings update."""
    def __init__(self, provider):
        self.provider = provider
        self.lock = threading.Lock()
        self.expires = 0
        self.ok = False

    def __call__(self):
        with self.lock:
            if time.monotonic() >= self.expires:
                try:
                    rtc_worker.probe(self.provider)
                    self.ok = True
                except Exception:
                    self.ok = False
                self.expires = time.monotonic() + (60 if self.ok else 3)
            return self.ok


def create_app(directory, token: str, host: str, *, store=None):
    if len(token) < 32:
        raise ValueError("Missing desktop channel")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    library = Library(directory)
    configs = {cls.provider: cls(data_dir=directory, store=store)
               for cls in (ViduConfigService, XmaxConfigService)}
    tasks = Tasks(library, configs)
    app.state.tasks = tasks
    app.state.library = library
    for provider, service in configs.items():
        app.include_router(create_router(service, media_ready=Probe(provider)))

    @app.middleware("http")
    async def boundary(request: Request, call_next):
        headers = request.headers
        if (headers.get("host") != host or headers.get("origin") not in (None, "http://" + host)
                or not hmac.compare_digest(headers.get("x-rolechange", "").encode(), token.encode())):
            return problem("访问被拒绝。", 403)
        limit = MAX_IMAGE_BYTES + 64 * 1024 if request.url.path == "/api/assets" else 64 * 1024
        length = headers.get("content-length", "0")
        if ("transfer-encoding" in headers or not length.isascii() or not length.isdecimal()
                or len(length) > 10 or int(length) > limit):
            return problem("请求过大。原图请控制在 100 MB 以内。", 413)
        try:
            response = await call_next(request)
        except Exception:
            response = problem("操作失败，请检查本机存储空间和组件状态。", 500)
        response.headers.update({"Cache-Control": "no-store", "Content-Security-Policy": CSP,
                                 "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                                 "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
                                 "Cross-Origin-Resource-Policy": "same-origin"})
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return problem("请检查配置格式、确认选项和提示词长度。", 422)

    @app.exception_handler(PublicError)
    async def public_error(request, error):
        return problem(str(error), 409)

    @app.get("/api/devices")
    def list_devices():
        error, cameras = "", []
        try:
            cameras = devices.list_cameras()
        except devices.DeviceError as exc:
            error = str(exc)
        return {"cameras": cameras, "outputs": devices.list_outputs(), "error": error}

    @app.get("/api/settings")
    def read_settings():
        return library.settings()

    @app.put("/api/settings")
    def save_settings(body: Preview | Settings):
        return tasks.save(body.preview if isinstance(body, Preview) else body)

    @app.get("/api/assets")
    def list_assets():
        return library.assets()

    @app.post("/api/assets", status_code=201)
    def upload(file: UploadFile = File(...)):
        try:
            return library.upload(file.file, file.filename)
        except PublicError as exc:
            return problem(str(exc), 422)

    @app.get("/api/assets/selected")
    def selected_assets():
        return library.selected_assets()

    @app.get("/api/assets/{image_id}")
    def image(image_id: str):
        try:
            return Response(library.thumbnail(image_id), media_type="image/png")
        except (OSError, PublicError):
            return problem("找不到角色参考图。", 404)

    @app.delete("/api/assets/{image_id}", status_code=204)
    def remove(image_id: str):
        tasks.remove(image_id)
        return Response(status_code=204)

    @app.post("/api/start")
    def start(body: Start):
        settings = Settings.model_validate(body.model_dump(exclude={"consent", "microphone_consent"}))
        return tasks.start(settings, microphone_consent=body.microphone_consent)

    @app.post("/api/stop")
    def stop():
        return tasks.stop()

    @app.post("/api/acknowledge")
    def acknowledge(body: Confirmation):
        return tasks.acknowledge()

    @app.post("/api/recheck")
    def recheck():
        return tasks.recheck()

    @app.get("/api/status")
    def status():
        return tasks.status()

    @app.get("/api/preview")
    def preview():
        if not library.settings().preview:
            return Response(status_code=204)
        jpeg = tasks.preview()
        return Response(jpeg, media_type="image/jpeg") if jpeg else Response(status_code=204)

    static = ROOT / "frontend" / "dist"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True))
    return app
