"""SSH client for TrueNAS.

Logs in as a regular (admin) user with a password, then runs every middleware
call through ``sudo -S`` with the same password piped to stdin. The password
is never put on a command line and never logged.
"""

from __future__ import annotations

import json
import re
import shlex
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import paramiko

OutputCallback = Callable[[str, str], None]  # (stream, line)

SUDO_FAILURES = (
    "incorrect password",
    "sorry, try again",
    "is not in the sudoers",
    "not allowed to execute",
    "a password is required",
    "no tty present",
    "a terminal is required",
)


class TrueNASError(Exception):
    """Base error. ``hint`` is a short, user-facing suggestion."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


class ConnectError(TrueNASError):
    pass


class SudoError(TrueNASError):
    pass


class CommandError(TrueNASError):
    def __init__(self, message: str, exit_code: int, output: str):
        super().__init__(message)
        self.exit_code = exit_code
        self.output = output


class Cancelled(Exception):
    pass


@dataclass
class Result:
    exit_code: int
    stdout: str
    stderr: str


class _TofuPolicy(paramiko.MissingHostKeyPolicy):
    """Trust on first use: remember the key the first time, verify afterwards."""

    def __init__(self, path: Path):
        self.path = path

    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)
        try:
            client.save_host_keys(str(self.path))
        except OSError:
            pass


class _LineSplitter:
    """Splits a byte stream on \\n and \\r (progress bars redraw with \\r)."""

    def __init__(self):
        self._buf = ""

    def feed(self, data: bytes) -> list[str]:
        self._buf += data.decode("utf-8", errors="replace")
        parts = self._buf.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        self._buf = parts.pop()
        return parts

    def flush(self) -> list[str]:
        rest, self._buf = self._buf, ""
        return [rest] if rest else []


def quote_cmd(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def last_meaningful_line(text: str) -> str:
    """Best single-line summary of an error output (skips progress noise)."""
    lines = strip_ansi(text).replace("\r", "\n").splitlines()
    for line in reversed(lines):
        line = line.strip()
        if not line or line.startswith(("Status:", "Total Progress:")):
            continue
        if set(line) <= set("-=#_[]. %0123456789"):
            continue
        # "middlewared.service_exception.CallError: [EFAULT] ..." -> "[EFAULT] ..."
        line = re.sub(r"^[\w.]+(?:Error|Exception):\s+", "", line)
        return line[:500]
    return strip_ansi(text).strip()[-300:]


def _midclt_arg(value: Any) -> str:
    """midclt JSON-decodes each argument and falls back to a plain string.

    Pass strings bare (``app.pull_images reelflow ...``) unless the bare form
    would decode to something else (e.g. an app called ``null`` or ``123``).
    """
    if isinstance(value, str):
        try:
            json.loads(value)
        except ValueError:
            return value
    return json.dumps(value)


class TrueNAS:
    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        known_hosts: Path,
        timeout: float = 1800,
    ):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.known_hosts = known_hosts
        self.timeout = timeout
        self._client: paramiko.SSHClient | None = None
        self._lock = threading.Lock()

    @property
    def use_sudo(self) -> bool:
        return self.username != "root"

    @property
    def target(self) -> str:
        return f"{self.username}@{self.host}:{self.port}"

    # -- connection --------------------------------------------------------
    def __enter__(self) -> "TrueNAS":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def connect(self) -> None:
        if not self.host:
            raise ConnectError("No TrueNAS host configured", "Add the host in Settings.")
        client = paramiko.SSHClient()
        if self.known_hosts.exists():
            try:
                client.load_host_keys(str(self.known_hosts))
            except (OSError, paramiko.SSHException):
                pass
        client.set_missing_host_key_policy(_TofuPolicy(self.known_hosts))
        try:
            client.connect(
                hostname=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                look_for_keys=False,
                allow_agent=False,
                timeout=15,
                banner_timeout=30,
                auth_timeout=30,
            )
        except paramiko.BadHostKeyException:
            raise ConnectError(
                f"The SSH host key for {self.host} has changed",
                "If you reinstalled TrueNAS or changed the host, use “Forget host key” in Settings.",
            )
        except paramiko.AuthenticationException:
            raise ConnectError(
                f"SSH login was rejected for {self.username}",
                "Check the password, and in TrueNAS enable “SSH password login” for this user "
                "and “Allow Password Authentication” on the SSH service.",
            )
        except socket.gaierror:
            raise ConnectError(f"Could not resolve host “{self.host}”", "Use the NAS IP address.")
        except (socket.timeout, TimeoutError):
            raise ConnectError(
                f"Timed out connecting to {self.host}:{self.port}",
                "Make sure the SSH service is running in TrueNAS (System → Services → SSH).",
            )
        except (ConnectionRefusedError, paramiko.ssh_exception.NoValidConnectionsError):
            raise ConnectError(
                f"Connection refused by {self.host}:{self.port}",
                "Make sure the SSH service is running in TrueNAS (System → Services → SSH).",
            )
        except (paramiko.SSHException, OSError) as exc:
            raise ConnectError(f"SSH connection to {self.host}:{self.port} failed: {exc}")
        transport = client.get_transport()
        if transport:
            transport.set_keepalive(30)
        self._client = client

    def close(self) -> None:
        if self._client:
            self._client.close()
            self._client = None

    def _transport(self) -> paramiko.Transport:
        transport = self._client.get_transport() if self._client else None
        if transport is None or not transport.is_active():
            self.close()
            self.connect()
            transport = self._client.get_transport()
        return transport

    # -- execution ---------------------------------------------------------
    def run(
        self,
        argv: list[str],
        *,
        sudo: bool = True,
        on_output: OutputCallback | None = None,
        timeout: float | None = None,
        cancel: threading.Event | None = None,
    ) -> Result:
        """Run a command and stream its output. Raises SudoError on sudo failure."""
        command = quote_cmd(argv)
        use_sudo = sudo and self.use_sudo
        if use_sudo:
            # -S: read password from stdin, -p '': no prompt text, -k: ignore cached creds
            command = "sudo -S -k -p '' -- " + command
        timeout = timeout or self.timeout

        with self._lock:
            channel = self._transport().open_session(timeout=30)
        try:
            channel.exec_command(command)
            if use_sudo:
                channel.sendall((self.password + "\n").encode())
            channel.shutdown_write()

            out_buf, err_buf = bytearray(), bytearray()
            out_split, err_split = _LineSplitter(), _LineSplitter()
            deadline = time.monotonic() + timeout

            def emit(stream: str, lines: list[str]) -> None:
                if on_output:
                    for line in lines:
                        on_output(stream, line)

            while True:
                busy = False
                while channel.recv_ready():
                    data = channel.recv(65536)
                    out_buf += data
                    emit("stdout", out_split.feed(data))
                    busy = True
                while channel.recv_stderr_ready():
                    data = channel.recv_stderr(65536)
                    err_buf += data
                    emit("stderr", err_split.feed(data))
                    busy = True
                if (
                    channel.exit_status_ready()
                    and not channel.recv_ready()
                    and not channel.recv_stderr_ready()
                ):
                    break
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                if time.monotonic() > deadline:
                    raise CommandError(
                        f"Timed out after {int(timeout // 60)} min", -1, out_buf.decode(errors="replace")
                    )
                if not busy:
                    time.sleep(0.1)

            emit("stdout", out_split.flush())
            emit("stderr", err_split.flush())
            code = channel.recv_exit_status()
        finally:
            channel.close()

        stdout = out_buf.decode("utf-8", errors="replace")
        stderr = err_buf.decode("utf-8", errors="replace")
        if use_sudo and code != 0:
            lowered = stderr.lower()
            if any(marker in lowered for marker in SUDO_FAILURES):
                raise SudoError(
                    f"sudo failed for {self.username}: {last_meaningful_line(stderr)}",
                    "The password must be correct, and the user needs sudo rights in TrueNAS "
                    "(Credentials → Users → Edit → Allowed sudo commands: “Allow all sudo commands”).",
                )
        return Result(code, stdout, stderr)

    def midclt(
        self,
        method: str,
        *params: Any,
        job: bool = False,
        on_output: OutputCallback | None = None,
        timeout: float | None = None,
        cancel: threading.Event | None = None,
    ) -> Any:
        """Call a middleware method via ``midclt``. Jobs (``-j``) wait for completion."""
        argv = self.midclt_argv(method, *params, job=job)
        result = self.run(argv, on_output=on_output, timeout=timeout, cancel=cancel)
        if result.exit_code != 0:
            combined = (result.stderr + "\n" + result.stdout).strip()
            raise CommandError(last_meaningful_line(combined) or f"exit code {result.exit_code}",
                               result.exit_code, combined)
        if job:
            return result.stdout
        text = result.stdout.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    @staticmethod
    def midclt_argv(method: str, *params: Any, job: bool = False) -> list[str]:
        return ["midclt", "call", *(["-j"] if job else []), method, *(_midclt_arg(p) for p in params)]

    def display_command(self, argv: list[str]) -> str:
        prefix = "sudo " if self.use_sudo else ""
        return prefix + quote_cmd(argv)
