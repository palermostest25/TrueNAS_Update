"""Read and parse the TrueNAS Docker app lifecycle log."""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .truenas import TrueNAS, TrueNASError, last_meaningful_line, strip_ansi

LOG_PATH = "/var/log/app_lifecycle.log"
MAX_BYTES = 256 * 1024
HEADER = re.compile(
    r"^\[(?P<time>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\]\s+"
    r"\((?P<level>[A-Z]+)\)[ \t]+[^\n]*? - (?P<message>[^\n]*)",
    re.MULTILINE,
)
APP_ACTION = re.compile(
    r"""^(?:Failed\s+)?['‘"](?P<action>[^'’"]+)['’"]\s+action\s+for\s+"""
    r"""['‘"](?P<app>[^'’"]+)['’"]\s+app(?:\s*:\s*(?P<body>[\s\S]*))?"""
)
ERROR_LINE = re.compile(
    r"^(?:error(?: response from daemon)?\s*:|dependency failed|failed to |"
    r"\S+\s+error\s+.+)|\b(?:permission denied|address already in use|"
    r"timed? out|unhealthy|no such file|exit(?:ed)? (?:with )?code)\b",
    re.IGNORECASE,
)


def parse_entries(text: str) -> list[dict]:
    text = strip_ansi(text).replace("\r\n", "\n").replace("\r", "\n")
    headers = list(HEADER.finditer(text))
    entries = []
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        raw = text[header.start():end].rstrip()
        message = (header["message"] + text[header.end():end]).rstrip()
        action = APP_ACTION.match(message)
        body = action["body"] if action else message
        # TrueNAS may write Compose output with literal newline escapes.
        lines = (body or "").replace("\\r\\n", "\n").replace("\\n", "\n").splitlines()
        issue = next((line.strip() for line in reversed(lines) if ERROR_LINE.search(line.strip())), "")
        entries.append({
            "time": header["time"],
            "level": header["level"],
            "app": action["app"] if action else None,
            "action": action["action"] if action else None,
            "summary": (issue or last_meaningful_line("\n".join(lines)) or header["message"])[:500],
            "raw": raw,
        })
    if not entries and text.strip():
        entries.append({"time": None, "level": None, "app": None, "action": None,
                        "summary": "Unparsed log output", "raw": text.strip()})
    return entries


def in_window(entry: dict, timezone: ZoneInfo, after: int, before: int) -> bool:
    if not entry["time"]:
        return False
    try:
        time = datetime.strptime(entry["time"], "%Y/%m/%d %H:%M:%S")
    except ValueError:
        return False
    # One local timestamp can represent two instants when clocks go back.
    return any(after <= time.replace(tzinfo=timezone, fold=fold).timestamp() <= before for fold in (0, 1))


def recent_entries(nas: TrueNAS, after: int | None = None, before: int | None = None) -> dict:
    result = nas.run(["tail", "-c", str(MAX_BYTES + 1), "--", LOG_PATH], timeout=15)
    if result.exit_code != 0:
        raise TrueNASError(last_meaningful_line(result.stderr) or f"Could not read {LOG_PATH}")
    # The extra byte distinguishes a bounded read from a full file.
    truncated = len(result.stdout.encode("utf-8")) > MAX_BYTES
    source = result.stdout
    if truncated and not HEADER.match(source):
        _, newline, rest = source.partition("\n")
        if newline:
            source = rest
    entries = parse_entries(source)
    timezone = None
    if after is not None and before is not None:
        zone = nas.run(["timedatectl", "show", "--property=Timezone", "--value"], sudo=False, timeout=10)
        try:
            if zone.exit_code:
                raise ValueError
            timezone = ZoneInfo(zone.stdout.strip())
        except (ValueError, ZoneInfoNotFoundError):
            raise TrueNASError("Could not determine the NAS timezone for this run.") from None
        entries = [entry for entry in entries if in_window(entry, timezone, after, before)]
    return {"entries": entries[::-1], "path": LOG_PATH, "truncated": truncated,
            "timezone": timezone.key if timezone else None}
