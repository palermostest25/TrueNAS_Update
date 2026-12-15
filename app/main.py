"""HTTP API and static UI."""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from zoneinfo import available_timezones

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from paramiko import SSHException

from . import notify
from .config import Config, ValidationError, validate
from .jobs import TAG_RE, JobManager, UpdateBusy
from .lifecycle import recent_entries
from .scheduler import Scheduler
from .truenas import TrueNASError

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("paramiko").setLevel(logging.WARNING)

STATIC = Path(__file__).parent / "static"
SESSION_COOKIE = "updater_session"
SESSION_DAYS = 30
VERSION = os.environ.get("APP_VERSION", "dev")

config = Config()
jobs = JobManager(config)
scheduler = Scheduler(config, jobs)



@asynccontextmanager
async def lifespan(_app: FastAPI):
    scheduler.start()
    yield


app = FastAPI(title="TrueNAS App Updater", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# -- dashboard password -----------------------------------------------------
def _sign(expires: int) -> str:
    message = f"{expires}|{config.session_fingerprint()}".encode()
    return hmac.new(config.secret_key, message, hashlib.sha256).hexdigest()


def _make_session() -> str:
    expires = int(time.time()) + SESSION_DAYS * 86400
    return f"{expires}.{_sign(expires)}"


def _valid_session(token: str | None) -> bool:
    if not token or "." not in token:
        return False
    expires_str, signature = token.split(".", 1)
    try:
        expires = int(expires_str)
    except ValueError:
        return False
    return expires > time.time() and hmac.compare_digest(signature, _sign(expires))


PUBLIC_PATHS = {"/login", "/api/login", "/healthz", "/favicon.svg"}


@app.middleware("http")
async def auth(request: Request, call_next):
    path = request.url.path
    if (
        config.web_password_enabled()
        and path not in PUBLIC_PATHS
        and not path.startswith("/static/")
        and not _valid_session(request.cookies.get(SESSION_COOKIE))
    ):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Not signed in"}, status_code=401)
        return RedirectResponse("/login")
    response = await call_next(request)
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/login")
def login_page():
    if not config.web_password_enabled():
        return RedirectResponse("/")
    return FileResponse(STATIC / "login.html")


@app.post("/api/login")
def login(request: Request, body: dict = Body(...)):
    if not config.web_password_enabled():
        return {"ok": True}
    if not config.check_web_password(str(body.get("password", ""))):
        time.sleep(1)  # slow down guessing
        raise HTTPException(401, "Incorrect password")
    response = JSONResponse({"ok": True})
    response.set_cookie(
        SESSION_COOKIE,
        _make_session(),
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
    )
    return response


@app.post("/api/logout")
def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(SESSION_COOKIE)
    return response


# -- pages ------------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/favicon.svg")
def favicon():
    return FileResponse(STATIC / "favicon.svg", media_type="image/svg+xml")


@app.get("/healthz")
def healthz():
    return {"ok": True}


# -- state ------------------------------------------------------------------
@app.get("/api/state")
def state():
    next_run = scheduler.next_run()
    return {
        "version": VERSION,
        "configured": config.is_configured(),
        "host": config.get("host"),
        "username": config.get("username"),
        "schedule_enabled": config.get("schedule_enabled"),
        "next_run": next_run.timestamp() if next_run else None,
        "timezone": config.timezone_name(),
        "auth": config.web_password_enabled(),
        **jobs.state(),
    }


@app.get("/api/apps")
def apps(refresh: bool = False):
    return jobs.apps(refresh=refresh)


@app.post("/api/apps/{name}/update")
def update_app(name: str, body: dict = Body(default={})):
    action = body.get("action", "pull")
    if action not in ("pull", "upgrade"):
        raise HTTPException(400, "Unknown action")
    _require_configured()
    return jobs.submit(action, app=name).summary()


@app.post("/api/apps/{name}/tag", status_code=202)
def set_tag(name: str, body: dict = Body(...)):
    image, tag = str(body.get("image") or ""), str(body.get("tag") or "").strip()
    if not image or not TAG_RE.match(tag):
        raise HTTPException(400, "Enter a valid image tag, e.g. 1.2.3 or latest")
    _require_configured()
    return jobs.submit("retag", app=name, args={"image": image, "tag": tag}).summary()


@app.put("/api/apps/{name}/auto")
def set_auto(name: str, body: dict = Body(...)):
    config.set_excluded(name, not bool(body.get("auto", True)))
    return {"ok": True}


@app.post("/api/run")
def run_all():
    _require_configured()
    return jobs.submit("all").summary()


@app.post("/api/self-update", status_code=202)
def self_update():
    _require_configured()
    return jobs.submit("self").summary()


@app.exception_handler(UpdateBusy)
async def update_busy(_request: Request, exc: UpdateBusy):
    return JSONResponse({"detail": str(exc)}, status_code=409)


# -- jobs -------------------------------------------------------------------
@app.get("/api/jobs")
def list_jobs():
    with jobs._lock:
        return {"jobs": [job.summary() for job in jobs.history]}


@app.delete("/api/jobs")
def clear_jobs():
    jobs.clear_history()
    return {"ok": True}


@app.get("/api/jobs/{job_id}")
def job_detail(job_id: str, since: int = 0):
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job.detail(since)


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    if not jobs.cancel(job_id):
        raise HTTPException(404, "Job is not running")
    return {"ok": True}


@app.get("/api/lifecycle")
def lifecycle(after: int | None = Query(None, ge=0), before: int | None = Query(None, ge=0)):
    _require_configured()
    if (after is None) != (before is None) or (after is not None and before is not None and after > before):
        raise HTTPException(400, "Choose a valid start and end time")
    try:
        with jobs.client() as nas:
            return recent_entries(nas, after, before)
    except TrueNASError as exc:
        raise HTTPException(502, " ".join(filter(None, [str(exc), exc.hint]))) from exc
    except (OSError, EOFError, SSHException) as exc:
        logging.getLogger(__name__).warning("Could not read the NAS lifecycle log: %s", exc)
        raise HTTPException(502, "The SSH connection ended while reading the lifecycle log") from exc


# -- settings ---------------------------------------------------------------
@app.get("/api/settings")
def get_settings():
    return {**config.public(), "timezones": sorted(available_timezones())}


@app.put("/api/settings")
def put_settings(body: dict = Body(...)):
    connection_before = (config.get("host"), config.get("port"), config.get("username"), config.get("password"))
    try:
        config.update(body)
    except ValidationError as exc:
        raise HTTPException(400, str(exc))
    if connection_before != (config.get("host"), config.get("port"), config.get("username"), config.get("password")):
        jobs.invalidate_apps()
    return config.public()


@app.post("/api/settings/test")
def test_settings(body: dict = Body(default={})):
    overrides: dict[str, Any] = {}
    locked = set(config.locked_fields())
    for key in ("host", "port", "username", "password"):
        if key in body and key not in locked and body[key] not in (None, ""):
            try:
                overrides[key] = validate(key, body[key])
            except ValidationError as exc:
                return {"ok": False, "error": str(exc)}
    merged = {**config.snapshot(), **overrides}
    if not merged["host"] or not merged["password"]:
        return {"ok": False, "error": "Enter the host and password first"}
    return jobs.test_connection(overrides)


@app.post("/api/settings/forget-host-key")
def forget_host_key():
    try:
        config.known_hosts.unlink()
    except FileNotFoundError:
        pass
    return {"ok": True}


@app.post("/api/settings/web-password")
def set_web_password(request: Request, body: dict = Body(...)):
    if os.environ.get("WEB_PASSWORD"):
        raise HTTPException(400, "The dashboard password is set by the WEB_PASSWORD environment variable")
    password = body.get("password") or ""
    if password and len(password) < 6:
        raise HTTPException(400, "Use at least 6 characters")
    config.set_web_password(password or None)
    response = JSONResponse(config.public())
    if password:  # keep the person who set it signed in
        response.set_cookie(SESSION_COOKIE, _make_session(), max_age=SESSION_DAYS * 86400,
                            httponly=True, samesite="strict", secure=request.url.scheme == "https")
    return response


@app.post("/api/settings/test-notification")
def test_notification(body: dict = Body(default={})):
    url = (body.get("url") or config.get("notify_url") or "").strip()
    if not url:
        return {"ok": False, "error": "Enter a webhook URL first"}
    try:
        notify.send(url, "TrueNAS App Updater", "Test notification — notifications are working.",
                    {"status": "test", "results": {}})
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _require_configured() -> None:
    if not config.is_configured():
        raise HTTPException(400, "Add your TrueNAS connection in Settings first")


@app.exception_handler(404)
async def not_found(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": getattr(exc, "detail", "Not found")}, status_code=404)
    return Response("Not found", status_code=404)
