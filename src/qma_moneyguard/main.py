import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from qma_moneyguard.api import router
from qma_moneyguard.backup_schedule import BackupScheduleError, run_backup
from qma_moneyguard.business import router as business_router
from qma_moneyguard.config import get_settings
from qma_moneyguard.db import engine
from qma_moneyguard.licensing import LicenseError
from qma_moneyguard.licensing import status as license_status
from qma_moneyguard.security import lock_is_configured, valid_unlock_session


@asynccontextmanager
async def lifespan(app: FastAPI):
    async def backup_loop() -> None:
        # Let database initialization and the first UI request finish before doing I/O.
        await asyncio.sleep(60)
        while True:
            with suppress(BackupScheduleError):
                await asyncio.to_thread(run_backup, engine)
            await asyncio.sleep(60 * 60)

    task = asyncio.create_task(backup_loop())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Sahar Ledger", version="1.5.0", lifespan=lifespan)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type"],
        )
    app.include_router(router, prefix="/api/v1")
    app.include_router(business_router, prefix="/api/v1")
    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        public = {
            "/api/v1/health",
            "/api/v1/security/lock/status",
            "/api/v1/security/lock/setup",
            "/api/v1/security/lock/unlock",
        }
        licence_public = {
            "/api/v1/license/status",
            "/api/v1/license/activate",
        }
        protected_api = request.url.path.startswith("/api/v1/") and request.url.path not in public
        if (
            protected_api
            and lock_is_configured()
            and not valid_unlock_session(request.cookies.get("qma_session"))
        ):
            response = JSONResponse({"detail": "App is locked"}, status_code=401)
        elif protected_api and request.url.path not in licence_public:
            try:
                licence = license_status()
            except LicenseError as exc:
                response = JSONResponse(
                    {"detail": f"Offline licence needs attention: {exc}"}, status_code=402
                )
            else:
                if not licence["active"]:
                    response = JSONResponse(
                        {
                            "detail": (
                                "Offline access period has ended. Enter an activation key "
                                "to continue."
                            )
                        },
                        status_code=402,
                    )
                else:
                    response = await call_next(request)
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "img-src 'self' data:; connect-src 'self'"
        )
        return response

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(static_dir / "index.html")

    return app


app = create_app()

