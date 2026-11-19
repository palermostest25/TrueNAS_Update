"""Persistent settings, stored as JSON in the data directory.

Connection settings may also come from environment variables. A value set in
the environment always wins and is shown read-only in the UI, so a compose
file stays the single source of truth for anything it defines.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))

DEFAULTS: dict[str, Any] = {
    # Connection
    "host": "",
    "port": 22,
    "username": "admin",
    "password": "",
    # Schedule
    "schedule_enabled": True,
    "schedule_time": "03:00",
    "schedule_days": [0, 1, 2, 3, 4, 5, 6],  # Monday = 0
    "timezone": "",
    # Update behaviour
    "refresh_catalog": True,
    "catalog_upgrades": True,
    "redeploy_mode": "smart",  # "smart" | "always"
    "include_stopped": False,
    "prune_images": True,
    "command_timeout": 30,  # minutes, per command
    "excluded_apps": [],
    # Notifications
    "notify_url": "",
    "notify_on": "failures",  # "never" | "failures" | "changes" | "always"
    # Dashboard access
    "web_password_hash": "",
}

# setting -> environment variables (first one found wins)
ENV_LOCKED: dict[str, tuple[str, ...]] = {
    "host": ("TRUENAS_HOST",),
    "port": ("TRUENAS_PORT",),
    "username": ("TRUENAS_USERNAME", "TRUENAS_USER"),
    "password": ("TRUENAS_PASSWORD",),
    "notify_url": ("NOTIFY_URL",),
}

# Environment variables that only seed the initial value.
ENV_SEED: dict[str, tuple[str, ...]] = {
    "schedule_time": ("UPDATE_TIME",),
    "timezone": ("TZ",),
}

SECRET_FIELDS = {"password", "web_password_hash"}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _env(names: tuple[str, ...]) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value is not None and value != "":
            return value
    return None


def _coerce(key: str, value: Any) -> Any:
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if isinstance(default, int):
        return int(value)
    if isinstance(default, list):
        return list(value)
    return "" if value is None else str(value)


class ValidationError(ValueError):
    pass


def validate(key: str, value: Any) -> Any:
    try:
        value = _coerce(key, value)
    except (TypeError, ValueError):
        raise ValidationError(f"Invalid value for {key}")
    if key == "host":
        value = value.strip()
        value = re.sub(r"^[a-z]+://", "", value).rstrip("/")
    elif key == "port" and not 1 <= value <= 65535:
        raise ValidationError("Port must be between 1 and 65535")
    elif key == "username":
        value = value.strip()
        if not value:
            raise ValidationError("Username is required")
    elif key == "schedule_time" and not TIME_RE.match(value):
        raise ValidationError("Time must be HH:MM (24-hour)")
    elif key == "schedule_days":
        value = sorted({int(d) for d in value if 0 <= int(d) <= 6})
    elif key == "timezone" and value:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValidationError(f"Unknown timezone: {value}")
    elif key == "redeploy_mode" and value not in ("smart", "always"):
        raise ValidationError("Redeploy mode must be smart or always")
    elif key == "notify_on" and value not in ("never", "failures", "changes", "always"):
        raise ValidationError("Invalid notification option")
    elif key == "command_timeout" and not 1 <= value <= 240:
        raise ValidationError("Timeout must be between 1 and 240 minutes")
    elif key == "excluded_apps":
        value = sorted({str(v) for v in value})
    elif key == "notify_url" and value and not re.match(r"^https?://", value.strip()):
        raise ValidationError("Notification URL must start with http:// or https://")
    return value


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000)
    return f"pbkdf2${salt}${digest.hex()}"


def check_password_hash(stored: str, password: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000)
    return hmac.compare_digest(candidate.hex(), digest)


class Config:
    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = data_dir / "config.json"
        self.known_hosts = data_dir / "known_hosts"
        self._lock = threading.RLock()
        self._stored: dict[str, Any] = {}
        self._load()
        self.secret_key = self._load_secret()

    # -- persistence -------------------------------------------------------
    def _load(self) -> None:
        if self.path.exists():
            try:
                self._stored = json.loads(self.path.read_text())
            except (OSError, json.JSONDecodeError):
                backup = self.path.with_suffix(".json.broken")
                self.path.replace(backup)
                self._stored = {}
        else:
            for key, names in ENV_SEED.items():
                value = _env(names)
                if value:
                    try:
                        self._stored[key] = validate(key, value)
                    except ValidationError:
                        pass

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._stored, indent=2, sort_keys=True))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    def _load_secret(self) -> bytes:
        path = self.data_dir / "secret.key"
        if path.exists():
            return path.read_bytes()
        key = secrets.token_bytes(32)
        path.write_bytes(key)
        os.chmod(path, 0o600)
        return key

    # -- access ------------------------------------------------------------
    def locked_fields(self) -> list[str]:
        return [k for k, names in ENV_LOCKED.items() if _env(names) is not None]

    def get(self, key: str) -> Any:
        if key in ENV_LOCKED:
            env_value = _env(ENV_LOCKED[key])
            if env_value is not None:
                try:
                    return validate(key, env_value)
                except ValidationError:
                    pass
        with self._lock:
            if key in self._stored:
                return self._stored[key]
        return DEFAULTS[key]

    def snapshot(self) -> dict[str, Any]:
        return {key: self.get(key) for key in DEFAULTS}

    def public(self) -> dict[str, Any]:
        data = self.snapshot()
        data["password_set"] = bool(data.pop("password"))
        data.pop("web_password_hash")
        data["web_password_set"] = self.web_password_enabled()
        data["web_password_env"] = bool(os.environ.get("WEB_PASSWORD"))
        data["locked"] = self.locked_fields()
        data["effective_timezone"] = self.timezone_name()
        return data

    def update(self, values: dict[str, Any]) -> None:
        locked = set(self.locked_fields())
        clean: dict[str, Any] = {}
        for key, value in values.items():
            if key not in DEFAULTS or key in locked or key == "web_password_hash":
                continue
            if key == "password" and (value is None or value == ""):
                continue  # blank means "keep the current password"
            clean[key] = validate(key, value)
        with self._lock:
            self._stored.update(clean)
            self._save()

    def set_web_password(self, password: str | None) -> None:
        with self._lock:
            self._stored["web_password_hash"] = hash_password(password) if password else ""
            self._save()

    def set_excluded(self, app: str, excluded: bool) -> None:
        with self._lock:
            current = set(self.get("excluded_apps"))
            (current.add if excluded else current.discard)(app)
            self._stored["excluded_apps"] = sorted(current)
            self._save()

    # -- helpers -----------------------------------------------------------
    def timezone_name(self) -> str:
        return self.get("timezone") or os.environ.get("TZ") or "UTC"

    def tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone_name())
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo("UTC")

    def web_password_enabled(self) -> bool:
        return bool(os.environ.get("WEB_PASSWORD") or self.get("web_password_hash"))

    def check_web_password(self, password: str) -> bool:
        env_pw = os.environ.get("WEB_PASSWORD")
        if env_pw:
            return hmac.compare_digest(env_pw.encode(), password.encode())
        stored = self.get("web_password_hash")
        return bool(stored) and check_password_hash(stored, password)

    def session_fingerprint(self) -> str:
        """Changes whenever the dashboard password changes, invalidating sessions."""
        return os.environ.get("WEB_PASSWORD", "") + "|" + (self.get("web_password_hash") or "")

    def is_configured(self) -> bool:
        return bool(self.get("host") and self.get("username") and self.get("password"))
