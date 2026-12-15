"""Update jobs: a single worker thread runs one job at a time from a queue."""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable

from . import notify
from .config import Config
from .truenas import Cancelled, CommandError, TrueNAS, TrueNASError, strip_ansi

log = logging.getLogger("updater.jobs")

MAX_HISTORY = 60
MAX_LOG_LINES = 4000
APPS_CACHE_TTL = 30

PROGRESS_RE = re.compile(r"(?:Total Progress:\s*)?\[[#_=\-> .]*\]\s*(\d{1,3}(?:\.\d+)?)\s*%")

# App states as reported by app.query
BUSY_STATES = {"DEPLOYING", "STOPPING"}
RESTART_GRACE = 60


class UpdateBusy(Exception):
    """A dashboard update needs exclusive access to the update queue."""


def now() -> float:
    return time.time()


@dataclass
class Job:
    kind: str  # "all" | "pull" | "upgrade" | "self" | "retag"
    title: str
    trigger: str  # "manual" | "schedule"
    app: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "queued"  # queued | running | success | partial | failed | cancelled
    created: float = field(default_factory=now)
    started: float | None = None
    finished: float | None = None
    log: list[dict] = field(default_factory=list)
    log_offset: int = 0  # number of lines dropped from the front
    results: dict[str, dict] = field(default_factory=dict)
    current: str | None = None
    step: int = 0
    total: int = 0
    progress: dict | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    args: dict = field(default_factory=dict, repr=False)  # job inputs (not saved to history)

    def write(self, msg: str, level: str = "info") -> None:
        self.log.append({"t": now(), "level": level, "msg": msg})
        if len(self.log) > MAX_LOG_LINES:
            drop = len(self.log) - MAX_LOG_LINES
            del self.log[:drop]
            self.log_offset += drop

    def counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for result in self.results.values():
            counts[result["status"]] = counts.get(result["status"], 0) + 1
        return counts

    def summary(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "trigger": self.trigger,
            "app": self.app,
            "status": self.status,
            "created": self.created,
            "started": self.started,
            "finished": self.finished,
            "current": self.current,
            "step": self.step,
            "total": self.total,
            "progress": self.progress,
            "error": self.error,
            "counts": self.counts(),
        }

    def detail(self, since: int = 0) -> dict:
        start = max(0, since - self.log_offset)
        return {
            **self.summary(),
            "results": self.results,
            "log": self.log[start:],
            "log_next": self.log_offset + len(self.log),
        }

    def to_json(self) -> dict:
        data = self.detail()
        data.pop("log_next")
        data["log_offset"] = self.log_offset
        return data

    @classmethod
    def from_json(cls, data: dict) -> "Job":
        job = cls(kind=data["kind"], title=data["title"], trigger=data["trigger"], app=data.get("app"))
        for key in ("id", "status", "created", "started", "finished", "results", "error", "step", "total"):
            if key in data:
                setattr(job, key, data[key])
        job.log = data.get("log", [])
        job.log_offset = data.get("log_offset", 0)
        if job.status in ("queued", "running"):
            job.status = "cancelled"
            job.error = "Interrupted by a restart"
        return job


_OWN_ID: str | None = None


def own_container_id() -> str:
    """This container's Docker ID (from bind-mount paths), or its hostname."""
    global _OWN_ID
    if _OWN_ID is None:
        found = ""
        for path in ("/proc/self/mountinfo", "/proc/self/cgroup"):
            try:
                match = re.search(r"(?:containers/|docker-|docker/)([0-9a-f]{64})", open(path).read())
            except OSError:
                continue
            if match:
                found = match.group(1)
                break
        if not found:
            hostname = os.environ.get("HOSTNAME", "")
            found = hostname if re.fullmatch(r"[0-9a-f]{12,64}", hostname) else ""
        _OWN_ID = found
    return _OWN_ID


def is_self(app: dict) -> bool:
    override = os.environ.get("UPDATER_APP_NAME")
    if override:
        return app["name"] == override
    own = own_container_id()
    if not own:
        return False
    return any(cid and (cid.startswith(own) or own.startswith(cid)) and len(cid) >= 12
               for cid in app.get("container_ids", []))


GENERIC_TITLES = {"custom app", "ix app", "ix-app", "ix_app"}


HTTPS_PORTS = {443, 8443, 9443}


def extract_ports(raw: dict) -> list[dict]:
    """Host TCP ports an app publishes, with the portal name/scheme when TrueNAS gave one."""
    portals: dict[int, dict] = {}
    for label, url in (raw.get("portals") or {}).items():
        match = re.match(r"^(https?)://[^/:]+:(\d+)", str(url))
        if match:
            portals.setdefault(int(match.group(2)), {"label": str(label), "scheme": match.group(1), "path": str(url).split(match.group(2), 1)[1]})
    found: dict[int, dict] = {}
    workloads = raw.get("active_workloads") or {}
    for entry in workloads.get("used_ports") or []:
        if str(entry.get("protocol") or "tcp").lower() != "tcp":
            continue
        for hp in entry.get("host_ports") or []:
            port = hp.get("host_port")
            if isinstance(port, int) and 0 < port < 65536:
                found.setdefault(port, {})
    for port in portals:
        found.setdefault(port, {})
    out = []
    for port in sorted(found, key=lambda p: (p not in portals, p)):
        portal = portals.get(port)
        out.append({
            "port": port,
            "label": portal["label"] if portal else "",
            "scheme": portal["scheme"] if portal else ("https" if port in HTTPS_PORTS else "http"),
            "path": portal["path"] if portal and portal["path"] not in ("", "/") else "",
            "web": bool(portal),
        })
    return out


# Tags that move: pulling them again can give a different image.
FLOATING_TAGS = {"latest", "stable", "main", "master", "nightly", "develop", "dev", "edge", "rolling",
                 "release", "beta", "alpha", "canary", "unstable", "testing", "current"}
TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")


def parse_image(ref: str) -> dict:
    """Split an image reference into repo/tag and say whether the tag is pinned."""
    ref = str(ref)
    name, digest = (ref.split("@", 1) + [""])[:2]
    last = name.rsplit("/", 1)[-1]
    tag = ""
    if ":" in last:
        tag = last.rsplit(":", 1)[1]
        name = name[: len(name) - len(tag) - 1]
    if digest:
        kind, pinned = "digest", True
    elif not tag:
        kind, pinned = "none", False
    elif tag.lower() in FLOATING_TAGS or tag.lower().split("-")[0] in FLOATING_TAGS:
        kind, pinned = "floating", False
    else:
        kind, pinned = "version", True
    return {"image": ref, "repo": shortname(name), "tag": tag or "latest", "digest": digest[:19],
            "pinned": pinned, "kind": kind}


def shortname(repo: str) -> str:
    return re.sub(r"^(?:index\.)?docker\.io/", "", repo).removeprefix("library/")


def normalize_app(raw: dict) -> dict:
    meta = raw.get("metadata") or {}
    workloads = raw.get("active_workloads") or {}
    containers = workloads.get("container_details") or []
    images = workloads.get("images") or sorted({c.get("image") for c in containers if c.get("image")})
    name = raw.get("name") or raw.get("id")
    title = meta.get("title") or ""
    custom = bool(raw.get("custom_app"))
    # Custom apps (YAML or the "Custom App" wizard) all carry a placeholder
    # title, so the app's own name is the only thing that tells them apart.
    generic = custom or not title or title.strip().lower() in GENERIC_TITLES
    if generic:
        title = name
    return {
        "name": name,
        "title": title,
        "icon": meta.get("icon") or "",
        "state": (raw.get("state") or "UNKNOWN").upper(),
        "version": raw.get("version") or "",
        "human_version": raw.get("human_version") or raw.get("version") or "",
        "latest_version": raw.get("latest_version") or "",
        "app_version": meta.get("app_version") or "",
        "upgrade_available": bool(raw.get("upgrade_available")),
        "image_updates_available": bool(raw.get("image_updates_available")),
        "custom_app": custom,
        "generic": generic,
        "train": meta.get("train") or "",
        "containers": len(containers) or workloads.get("containers") or 0,
        "images": images,
        "container_ids": [c.get("id") or "" for c in containers],
        "ports": extract_ports(raw),
        "image_tags": [parse_image(i) for i in images],
    }


def retag_compose(compose: dict, image: str, tag: str) -> str | None:
    """Point every service running ``image`` at ``tag``. Returns the new reference, or None."""
    new_ref = None
    for service in compose["services"].values():
        if isinstance(service, dict) and service.get("image") == image:
            base = image.split("@", 1)[0]
            if ":" in base.rsplit("/", 1)[-1]:
                base = base.rsplit(":", 1)[0]
            new_ref = f"{base}:{tag}"
            service["image"] = new_ref
    return new_ref


class JobManager:
    def __init__(self, config: Config):
        self.config = config
        self.history_path = config.data_dir / "history.json"
        self._lock = threading.RLock()
        self._wake = threading.Condition(self._lock)
        self.queue: deque[Job] = deque()
        self.current: Job | None = None
        self._restart_until = 0.0
        self.history: list[Job] = self._load_history()
        self._apps: dict[str, Any] = {"apps": [], "fetched": None, "error": None, "hint": None, "system": None}
        self._apps_lock = threading.Lock()
        threading.Thread(target=self._worker, name="job-worker", daemon=True).start()

    # -- history -----------------------------------------------------------
    def _load_history(self) -> list[Job]:
        try:
            data = json.loads(self.history_path.read_text())
            return [Job.from_json(item) for item in data][:MAX_HISTORY]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _save_history(self) -> None:
        with self._lock:
            data = [job.to_json() for job in self.history[:MAX_HISTORY]]
        tmp = self.history_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(self.history_path)

    def clear_history(self) -> None:
        with self._lock:
            self.history.clear()
        self._save_history()

    # -- client ------------------------------------------------------------
    def client(self, overrides: dict | None = None) -> TrueNAS:
        cfg = self.config.snapshot()
        if overrides:
            cfg.update({k: v for k, v in overrides.items() if v not in (None, "")})
        return TrueNAS(
            host=cfg["host"],
            port=int(cfg["port"]),
            username=cfg["username"],
            password=cfg["password"],
            known_hosts=self.config.known_hosts,
            timeout=int(cfg["command_timeout"]) * 60,
        )

    # -- apps --------------------------------------------------------------
    def apps(self, refresh: bool = False) -> dict:
        fetched = self._apps["fetched"]
        stale = fetched is None or now() - fetched > APPS_CACHE_TTL
        if (refresh or stale) and self.config.is_configured():
            with self._apps_lock:
                # Another request may have refreshed while we waited.
                fetched = self._apps["fetched"]
                if refresh or fetched is None or now() - fetched > APPS_CACHE_TTL:
                    self._refresh_apps()
        excluded = set(self.config.get("excluded_apps"))
        apps = [{**app, "auto": app["name"] not in excluded, "is_self": is_self(app)} for app in self._apps["apps"]]
        return {**self._apps, "apps": apps, "configured": self.config.is_configured()}

    def _refresh_apps(self) -> None:
        try:
            with self.client() as nas:
                raw = nas.midclt("app.query", timeout=120)
                system = self._system_version(nas)
            apps = sorted((normalize_app(a) for a in raw or []), key=lambda a: a["name"].lower())
            self._apps = {"apps": apps, "fetched": now(), "error": None, "hint": None, "system": system}
        except TrueNASError as exc:
            self._apps = {**self._apps, "fetched": now(), "error": str(exc), "hint": exc.hint}
        except Exception as exc:  # noqa: BLE001 - surface anything to the UI
            log.exception("App query failed")
            self._apps = {**self._apps, "fetched": now(), "error": f"Unexpected error: {exc}", "hint": None}

    def invalidate_apps(self) -> None:
        self._apps["fetched"] = None

    @staticmethod
    def _system_version(nas: TrueNAS) -> str | None:
        try:
            version = nas.midclt("system.version", timeout=60)
            return version if isinstance(version, str) else None
        except TrueNASError:
            return None

    def test_connection(self, overrides: dict | None = None) -> dict:
        nas = self.client(overrides)
        try:
            with nas:
                version = nas.midclt("system.version", timeout=60)
                apps = nas.midclt("app.query", timeout=120)
            return {
                "ok": True,
                "version": version,
                "apps": len(apps or []),
                "sudo": nas.use_sudo,
            }
        except TrueNASError as exc:
            return {"ok": False, "error": str(exc), "hint": exc.hint}

    # -- queue -------------------------------------------------------------
    def submit(self, kind: str, trigger: str = "manual", app: str | None = None, args: dict | None = None) -> Job:
        with self._lock:
            pending = ([self.current] if self.current else []) + list(self.queue)
            if time.monotonic() < self._restart_until:
                raise UpdateBusy("TrueNAS is restarting the updater. Try again in a moment.")
            for job in pending:
                if job.kind == kind and (kind == "self" or job.app == app):
                    return job  # already queued or running
            if kind == "self" and pending:
                raise UpdateBusy("Wait for the other update runs to finish before updating the updater.")
            if any(job.kind == "self" for job in pending):
                raise UpdateBusy("An updater update is in progress. Try again when it finishes.")
            if kind == "all":
                title = "Nightly update" if trigger == "schedule" else "Update all apps"
            elif kind == "self":
                title = "Update the updater"
            elif kind == "upgrade":
                title = f"Upgrade {app}"
            elif kind == "retag":
                title = f"Change image tag of {app}"
            else:
                title = f"Update {app}"
            job = Job(kind=kind, title=title, trigger=trigger, app=app, args=args or {})
            self.queue.append(job)
            self._wake.notify()
            return job

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            for job in list(self.queue):
                if job.id == job_id:
                    self.queue.remove(job)
                    job.status, job.finished = "cancelled", now()
                    self.history.insert(0, job)
                    self._save_history()
                    return True
            if self.current and self.current.id == job_id:
                self.current.cancel.set()
                self.current.write("Cancelling after the current step…", "warn")
                return True
        return False

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            if self.current and self.current.id == job_id:
                return self.current
            for job in list(self.queue) + self.history:
                if job.id == job_id:
                    return job
        return None

    def state(self) -> dict:
        with self._lock:
            return {
                "current": self.current.summary() if self.current else None,
                "queue": [job.summary() for job in self.queue],
                "last": self.history[0].summary() if self.history else None,
                "last_all": next((j.summary() for j in self.history if j.kind == "all"), None),
            }

    def _worker(self) -> None:
        while True:
            with self._lock:
                while not self.queue:
                    self._wake.wait()
                job = self.queue.popleft()
                self.current = job
            runner = Runner(self, job)
            try:
                runner.run()
            except Exception:  # noqa: BLE001
                log.exception("Job crashed")
                job.status = "failed"
                job.error = job.error or "Internal error"
            finally:
                job.finished = job.finished or now()
                job.current = None
                job.progress = None
                with self._lock:
                    self.current = None
                    if job.kind == "self" and runner.after:
                        self._restart_until = float("inf")
                    self.history.insert(0, job)
                    del self.history[MAX_HISTORY:]
                self._complete(job, runner.after)

    def _complete(self, job: Job, after: Callable[[], None] | None) -> None:
        self.invalidate_apps()
        if job.kind == "self" and after:
            # Save the outcome before issuing the command that can stop this worker.
            try:
                self._save_history()
                after()
            except Exception as exc:  # noqa: BLE001
                log.exception("Could not hand off updater redeploy")
                with self._lock:
                    job.status = "failed"
                    job.error = str(exc)
                    job.results[job.app] = {"status": "failed", "detail": str(exc)}
                    job.write(str(exc), "error")
                    self._restart_until = 0.0
                self._try_save_history()
            else:
                with self._lock:
                    self._restart_until = time.monotonic() + RESTART_GRACE
            self._notify(job)
            return
        self._try_save_history()
        self._notify(job)
        if after:
            try:
                after()
            except Exception:  # noqa: BLE001
                log.exception("Could not request deferred updater redeploy")

    def _try_save_history(self) -> None:
        try:
            self._save_history()
        except OSError:
            log.exception("Could not save history")

    # -- notifications -----------------------------------------------------
    def _notify(self, job: Job) -> None:
        mode = self.config.get("notify_on")
        url = self.config.get("notify_url")
        if not url or mode == "never" or job.status == "cancelled":
            return
        counts = job.counts()
        failed = job.status in ("failed", "partial")
        changed = counts.get("updated", 0) + counts.get("upgraded", 0) > 0
        if mode == "failures" and not failed:
            return
        if mode == "changes" and not (failed or changed):
            return
        title, message = describe_result(job)
        try:
            notify.send(url, title, message, {"status": job.status, "results": job.results})
        except Exception as exc:  # noqa: BLE001
            log.warning("Notification failed: %s", exc)


def describe_result(job: Job) -> tuple[str, str]:
    status_word = {
        "success": "completed",
        "partial": "finished with errors",
        "failed": "failed",
        "cancelled": "was cancelled",
    }.get(job.status, job.status)
    title = f"{job.title} {status_word}"
    lines = []
    for name, result in sorted(job.results.items()):
        if result["status"] in ("updated", "upgraded", "failed"):
            lines.append(f"• {name}: {result['status']}" + (f" — {result['detail']}" if result.get("detail") else ""))
    counts = job.counts()
    tally = ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
    if job.error:
        lines.insert(0, job.error)
    if tally:
        lines.append(tally)
    return title, "\n".join(lines) or "Nothing to do."


class Runner:
    """Executes one job against TrueNAS."""

    def __init__(self, manager: JobManager, job: Job):
        self.manager = manager
        self.job = job
        self.cfg = manager.config.snapshot()
        self.nas: TrueNAS | None = None
        self._last_status: str | None = None
        self.after: Callable[[], None] | None = None  # runs once the job is saved

    def _defer(self, method: str, *params: Any) -> None:
        """Start a middleware job without waiting for it.

        Used for changes that restart this container: the job is saved first,
        then TrueNAS is asked to start the job, and it carries on without us.
        """
        def fire() -> None:
            with self.manager.client() as nas:
                nas.midclt(method, *params, timeout=60)
            log.info("Started %s for this updater; restarting", method)
        self.after = fire

    # -- output ------------------------------------------------------------
    def _on_output(self, stream: str, line: str) -> None:
        text = strip_ansi(line).strip()
        if not text:
            return
        # midclt -j draws "Status: <text>" + "Total Progress: [###___] 42.00%"
        if text.startswith("Status:"):
            description = text[len("Status:"):].strip()
            if description and description != "(none)":
                self.job.progress = {**(self.job.progress or {"percent": 0}), "text": description}
                if description != self._last_status:
                    self._last_status = description
                    self.job.write(description, "out")
            return
        bar = PROGRESS_RE.search(text)
        if bar:
            self.job.progress = {**(self.job.progress or {"text": ""}), "percent": min(100.0, float(bar.group(1)))}
            return
        if self.job.log and self.job.log[-1]["msg"] == text:
            return
        self.job.write(text, "out" if stream == "stdout" else "err")

    def _midclt(self, method: str, *params: Any, job: bool = False) -> Any:
        argv = TrueNAS.midclt_argv(method, *params, job=job)
        self.job.write("$ " + self.nas.display_command(argv), "cmd")
        self.job.progress = None
        self._last_status = None
        try:
            # Never interrupt a running middleware call: TrueNAS would keep running the
            # job anyway, and we'd lose track of its result. Cancel takes effect between steps.
            return self.nas.midclt(method, *params, job=job, on_output=self._on_output)
        finally:
            self.job.progress = None

    # -- entry point -------------------------------------------------------
    def run(self) -> None:
        job = self.job
        job.status = "running"
        job.started = now()
        self.nas = self.manager.client()
        job.write(f"Connecting to {self.nas.target}")
        try:
            self.nas.connect()
            version = self.manager._system_version(self.nas)
            job.write(f"Connected{' · ' + version if version else ''}", "ok")
            if job.kind == "all":
                self._run_all()
            elif job.kind == "self":
                self._run_self()
            elif job.kind == "retag":
                self._run_retag()
            elif job.kind == "upgrade":
                self._run_single(job.app, upgrade=True)
            else:
                self._run_single(job.app, upgrade=False)
        except Cancelled:
            job.status = "cancelled"
            job.write("Cancelled", "warn")
        except TrueNASError as exc:
            job.status = "failed"
            job.error = str(exc)
            job.write(str(exc), "error")
            if exc.hint:
                job.write(exc.hint, "warn")
        finally:
            self.nas.close()
            job.finished = now()
        if job.status == "running":
            failed = job.counts().get("failed", 0)
            ok = len(job.results) - failed
            job.status = "success" if not failed else ("partial" if ok else "failed")
        duration = job.finished - job.started
        job.write(f"Finished in {format_duration(duration)}", "ok" if job.status == "success" else "info")

    # -- single app --------------------------------------------------------
    def _run_self(self) -> None:
        apps = self.nas.midclt("app.query", timeout=120) or []
        matches = [app for app in map(normalize_app, apps) if is_self(app)]
        if len(matches) != 1:
            raise TrueNASError(
                "Could not uniquely identify this updater on TrueNAS",
                "If this updater is a TrueNAS app, set UPDATER_APP_NAME to its exact name.",
            )
        app = matches[0]
        if app["state"] in BUSY_STATES:
            raise TrueNASError("TrueNAS is already changing this updater. Try again when it finishes.")
        self.job.app = self.job.current = app["name"]
        self.job.total = self.job.step = 1
        self._update_self(app, upgrade=False, force=False)

    def _run_retag(self) -> None:
        job, name = self.job, self.job.app
        image, tag = job.args.get("image", ""), job.args.get("tag", "")
        job.total = job.step = 1
        job.current = name
        app = self._find_app(name)
        if app is None:
            raise TrueNASError(f"App “{name}” was not found")
        if not app["custom_app"]:
            raise TrueNASError("Only custom apps can have their image tag changed here",
                               "Catalog apps take their image from the catalog version; use Upgrade instead.")
        if is_self(app):
            raise TrueNASError("Change this updater's own tag in TrueNAS (Apps → Edit)")
        if app["state"] in BUSY_STATES:
            raise TrueNASError(f"App is {app['state'].lower()}. Try again when it finishes.")
        config = self.nas.midclt("app.config", name, timeout=120)
        compose = config.get("custom_compose_config") if isinstance(config, dict) else None
        if not isinstance(compose, dict) or not isinstance(compose.get("services"), dict):
            keys = ", ".join(sorted(config)) if isinstance(config, dict) else type(config).__name__
            raise TrueNASError("Couldn't read this app's Compose config from TrueNAS", f"app.config returned: {keys or 'nothing'}")
        new_ref = retag_compose(compose, image, tag)
        if new_ref is None:
            raise TrueNASError(f"No service uses the image {image}", "The app may have changed. Refresh and try again.")
        job.write(f"Changing {image} → {new_ref}", "step")
        self._midclt("app.update", name, {"custom_compose_config": compose}, job=True)
        job.results[name] = {"status": "updated", "detail": f"{image} → {new_ref}"}
        job.write(f"{name} now uses {new_ref}", "ok")

    def _find_app(self, name: str) -> dict | None:
        raw = self.nas.midclt("app.query", [["name", "=", name]], timeout=120) or []
        return normalize_app(raw[0]) if raw else None

    def _run_single(self, name: str, upgrade: bool) -> None:
        job = self.job
        job.total, job.step, job.current = 1, 1, name
        app = self._find_app(name)
        if app is not None and is_self(app):
            self._update_self(app, upgrade=upgrade, force=True)
            return
        if upgrade:
            if app is None:
                raise TrueNASError(f"App “{name}” was not found")
            self._upgrade(app)
        else:
            # Exactly: sudo midclt call -j app.pull_images <name> '{"redeploy": true}'
            job.write(f"Pulling images and redeploying {name}", "step")
            try:
                self._midclt("app.pull_images", name, {"redeploy": True}, job=True)
                job.results[name] = {"status": "updated", "detail": "Pulled and redeployed"}
                job.write(f"{name} pulled and redeployed", "ok")
            except CommandError as exc:
                job.results[name] = {"status": "failed", "detail": str(exc)}
                job.write(f"{name} failed: {exc}", "error")
        if self.cfg["prune_images"] and job.results.get(name, {}).get("status") != "failed":
            self._prune()

    # -- everything --------------------------------------------------------
    def _run_all(self) -> None:
        job, cfg = self.job, self.cfg
        if cfg["refresh_catalog"]:
            job.write("Refreshing app catalog", "step")
            try:
                self._midclt("catalog.sync", job=True)
            except CommandError as exc:
                job.write(f"Catalog refresh failed, continuing: {exc}", "warn")

        raw = self.nas.midclt("app.query", timeout=120) or []
        apps = sorted((normalize_app(a) for a in raw), key=lambda a: a["name"].lower())
        excluded = set(cfg["excluded_apps"])
        targets = []
        for app in apps:
            name = app["name"]
            if name in excluded:
                job.results[name] = {"status": "skipped", "detail": "Excluded from automatic updates"}
            elif app["state"] in BUSY_STATES:
                job.results[name] = {"status": "skipped", "detail": f"App is {app['state'].lower()}"}
            elif app["state"] == "STOPPED" and not cfg["include_stopped"]:
                job.results[name] = {"status": "skipped", "detail": "App is stopped"}
            else:
                targets.append(app)

        own = next((a for a in targets if is_self(a)), None)
        if own:
            targets.remove(own)
        job.write(f"Found {len(apps)} apps · {len(targets) + bool(own)} to update", "info")
        job.total = len(targets)
        for index, app in enumerate(targets, start=1):
            if self.job.cancel.is_set():
                for rest in targets[index - 1:]:
                    job.results[rest["name"]] = {"status": "skipped", "detail": "Cancelled"}
                raise Cancelled()
            job.step, job.current = index, app["name"]
            try:
                if cfg["catalog_upgrades"] and app["upgrade_available"] and not app["custom_app"]:
                    self._upgrade(app)
                else:
                    self._refresh_images(app)
            except CommandError as exc:
                job.results[app["name"]] = {"status": "failed", "detail": str(exc)}
                job.write(f"{app['name']} failed: {exc}", "error")
        job.current = None

        changed = any(r["status"] in ("updated", "upgraded") for r in job.results.values())
        if cfg["prune_images"] and changed:
            self._prune()

        if own and not self.job.cancel.is_set():
            try:
                self._update_self(own, upgrade=cfg["catalog_upgrades"] and own["upgrade_available"], force=False)
            except CommandError as exc:
                job.results[own["name"]] = {"status": "failed", "detail": str(exc)}
                job.write(f"{own['name']} failed: {exc}", "error")

    def _update_self(self, app: dict, upgrade: bool, force: bool) -> None:
        """Update the app this updater runs in. It goes last and restarts us."""
        name, job = app["name"], self.job
        job.write(f"{name} is this updater — updating it last", "step")
        if upgrade and app["upgrade_available"]:
            job.results[name] = {"status": "upgraded", "detail": "Upgrade started — the updater restarts"}
            job.write("Upgrade handed to TrueNAS; the updater will restart", "ok")
            self._defer("app.upgrade", name, {"app_version": "latest"})
            return
        self._midclt("app.pull_images", name, {"redeploy": False}, job=True)
        stale = self._stale_containers(name)
        if stale is None and job.kind == "self":
            raise TrueNASError("Pulled the updater image, but could not compare it with the running image")
        if not force and not stale:
            job.results[name] = {"status": "unchanged", "detail": "Already up to date"}
            job.write(f"{name} is up to date", "ok")
            return
        job.results[name] = {"status": "updated", "detail": "Redeploy started — the updater restarts"}
        job.write("Redeploy handed to TrueNAS; the updater will restart", "ok")
        self._defer("app.redeploy", name)

    def _upgrade(self, app: dict) -> None:
        name, job = app["name"], self.job
        if not app["upgrade_available"]:
            job.write(f"{name} is already on the latest version", "info")
            job.results[name] = {"status": "unchanged", "detail": "Already on the latest version"}
            return
        target = app["latest_version"] or "latest"
        job.write(f"Upgrading {name} {app['version']} → {target}", "step")
        try:
            self._midclt("app.upgrade", name, {"app_version": "latest"}, job=True)
            job.results[name] = {"status": "upgraded", "detail": f"{app['version']} → {target}"}
            job.write(f"{name} upgraded to {target}", "ok")
        except CommandError as exc:
            job.results[name] = {"status": "failed", "detail": str(exc)}
            job.write(f"{name} upgrade failed: {exc}", "error")

    def _refresh_images(self, app: dict) -> None:
        name, job = app["name"], self.job
        running = app["state"] != "STOPPED"
        if self.cfg["redeploy_mode"] == "always" and running:
            job.write(f"Pulling images and redeploying {name}", "step")
            self._midclt("app.pull_images", name, {"redeploy": True}, job=True)
            job.results[name] = {"status": "updated", "detail": "Pulled and redeployed"}
            job.write(f"{name} pulled and redeployed", "ok")
            return

        job.write(f"Pulling images for {name}", "step")
        self._midclt("app.pull_images", name, {"redeploy": False}, job=True)
        if not running:
            job.results[name] = {"status": "unchanged", "detail": "Images pulled (app is stopped)"}
            job.write(f"{name} is stopped — images pulled, not started", "info")
            return

        stale = self._stale_containers(name)
        if stale is None:
            job.write("Could not compare image IDs — redeploying to be safe", "warn")
        elif not stale:
            job.results[name] = {"status": "unchanged", "detail": "Already up to date"}
            job.write(f"{name} is up to date", "ok")
            return
        else:
            job.write(f"New image for {', '.join(sorted(stale))}", "info")

        job.write(f"Redeploying {name}", "step")
        self._midclt("app.redeploy", name, job=True)
        job.results[name] = {"status": "updated", "detail": "New image deployed"}
        job.write(f"{name} updated", "ok")

    def _stale_containers(self, name: str) -> set[str] | None:
        """Containers whose running image differs from the freshly pulled tag.

        Returns None when the comparison isn't possible (e.g. docker unavailable).
        """
        project = shlex.quote(f"ix-{name}")
        script = (
            f"ids=$(docker ps -aq --filter label=com.docker.compose.project={project}) || exit 3; "
            'for c in $ids; do '
            "n=$(docker inspect -f '{{index .Config.Labels \"com.docker.compose.service\"}}' \"$c\"); "
            "i=$(docker inspect -f '{{.Config.Image}}' \"$c\"); "
            "a=$(docker inspect -f '{{.Image}}' \"$c\"); "
            "b=$(docker image inspect -f '{{.Id}}' \"$i\" 2>/dev/null); "
            'echo "$n|$i|$a|$b"; done'
        )
        try:
            result = self.nas.run(["sh", "-c", script], timeout=120)
        except CommandError:
            return None
        if result.exit_code != 0:
            return None
        rows = [line.split("|") for line in result.stdout.splitlines() if line.count("|") == 3]
        if not rows or any(not current or not latest for _, _, current, latest in rows):
            return None
        return {f"{service or image}" for service, image, current, latest in rows if latest and current != latest}

    def _prune(self) -> None:
        self.job.write("Removing unused old images", "step")
        try:
            result = self.nas.run(["docker", "image", "prune", "-f"], timeout=600)
            reclaimed = next((l for l in result.stdout.splitlines() if "reclaimed" in l.lower()), "")
            if result.exit_code == 0:
                self.job.write(reclaimed or "Old images removed", "info")
            else:
                self.job.write("Image cleanup skipped: " + (result.stderr.strip() or "docker unavailable"), "warn")
        except TrueNASError as exc:
            self.job.write(f"Image cleanup skipped: {exc}", "warn")


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"
