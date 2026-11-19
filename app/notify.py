"""Optional notifications. The payload format is picked from the URL."""

from __future__ import annotations

import json
import logging
import urllib.request
from urllib.parse import urlparse

log = logging.getLogger("updater.notify")


def send(url: str, title: str, message: str, extra: dict | None = None) -> None:
    if not url:
        return
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    headers = {"User-Agent": "truenas-app-updater"}

    if "discord.com" in host or "discordapp.com" in host:
        body = json.dumps({"content": f"**{title}**\n{message}"[:1990]}).encode()
        headers["Content-Type"] = "application/json"
    elif host == "hooks.slack.com":
        body = json.dumps({"text": f"*{title}*\n{message}"}).encode()
        headers["Content-Type"] = "application/json"
    elif "ntfy" in host:
        body = message.encode()
        headers["Title"] = title.encode("ascii", "ignore").decode()
        headers["Tags"] = "package"
    elif parsed.path.rstrip("/").endswith("/message") and "token=" in (parsed.query or ""):
        # Gotify
        body = json.dumps({"title": title, "message": message, "priority": 5}).encode()
        headers["Content-Type"] = "application/json"
    else:
        body = json.dumps({"title": title, "message": message, **(extra or {})}).encode()
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=15) as response:
        response.read()
