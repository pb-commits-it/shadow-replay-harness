"""Host safety guards: backup window, 20 GiB RAM floor, card hand-back, loopback health."""

from __future__ import annotations

import datetime as dt
import http.client
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from shadow_replay.canonical import ArtifactError
from shadow_replay.runner.client import validate_loopback_endpoint

MIN_MEM_AVAILABLE_BYTES = 20 * 1024 * 1024 * 1024  # 20 GiB floor
BACKUP_TZ = ZoneInfo("America/Chicago")
BACKUP_START_TIME = dt.time(2, 45)
BACKUP_END_TIME = dt.time(5, 20)


def read_linux_mem_available_bytes(meminfo_path: Path = Path("/proc/meminfo")) -> int | None:
    """Read MemAvailable from /proc/meminfo in bytes, or None on non-Linux hosts."""
    if not meminfo_path.is_file():
        return None
    for line in meminfo_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
    return None


def is_in_backup_window(
    when: dt.datetime,
    *,
    tz: ZoneInfo = BACKUP_TZ,
    start: dt.time = BACKUP_START_TIME,
    end: dt.time = BACKUP_END_TIME,
    measured_max_ticket_seconds: float = 0.0,
) -> bool:
    """Return True if `when` falls inside [02:45, 05:20) CST or cannot finish before 02:45."""
    if measured_max_ticket_seconds < 0:
        raise ValueError("measured_max_ticket_seconds must be non-negative")
    local_dt = when.astimezone(tz) if when.tzinfo is not None else when.replace(tzinfo=tz)
    t = local_dt.timetz().replace(tzinfo=None)
    if start <= t < end:
        return True
    if measured_max_ticket_seconds > 0:
        next_start_date = local_dt.date() if t < start else local_dt.date() + dt.timedelta(days=1)
        next_start_dt = dt.datetime.combine(next_start_date, start, tzinfo=tz)
        remaining_s = (
            next_start_dt.astimezone(dt.UTC) - local_dt.astimezone(dt.UTC)
        ).total_seconds()
        if remaining_s <= measured_max_ticket_seconds:
            return True
    return False


@dataclass(frozen=True)
class HostSafetyGuard:
    """Ticket-boundary and mid-run safety check evaluated before each ticket/request."""

    now_fn: Callable[[], dt.datetime] = lambda: dt.datetime.now(tz=BACKUP_TZ)
    mem_available_fn: Callable[[], int | None] = read_linux_mem_available_bytes
    min_mem_bytes: int = MIN_MEM_AVAILABLE_BYTES
    handback_signal_path: Path | None = None
    enforce_backup_window: bool = True
    measured_max_ticket_seconds: float = 0.0
    require_meminfo: bool = False

    def check_boundary(self) -> str | None:
        """Return a pause reason string if execution must yield, else None."""
        if self.handback_signal_path is not None and self.handback_signal_path.exists():
            return "card_handback"

        if self.enforce_backup_window and is_in_backup_window(
            self.now_fn(),
            measured_max_ticket_seconds=self.measured_max_ticket_seconds,
        ):
            return "backup_window"

        avail = self.mem_available_fn()
        if avail is None:
            if self.require_meminfo:
                return "meminfo_unavailable"
        elif avail < self.min_mem_bytes:
            return "low_memory"

        return None


def check_loopback_server_health(
    health_url: str, *, timeout_seconds: float = 5.0
) -> tuple[bool, str]:
    """Verify loopback-only model server /health endpoint."""
    host, port, path = validate_loopback_endpoint(health_url)
    target_path = path if path else "/health"
    conn = http.client.HTTPConnection(host, port, timeout=timeout_seconds)
    try:
        conn.request("GET", target_path)
        resp = conn.getresponse()
        _ = resp.read()
        if 200 <= resp.status < 300:
            return True, f"healthy:{resp.status}"
        return False, f"http_{resp.status}"
    except OSError as exc:
        return False, f"connection_error:{type(exc).__name__}"
    finally:
        conn.close()


@dataclass(frozen=True)
class ServerLifecycleHooks:
    """Shell-free argv hooks to start/stop/check the single active model server."""

    health_url: str | None = None
    start_argv: tuple[str, ...] | None = None
    stop_argv: tuple[str, ...] | None = None
    timeout_seconds: float = 15.0

    def run_start(self) -> None:
        if self.start_argv:
            subprocess.run(
                list(self.start_argv),
                check=True,
                shell=False,
                timeout=self.timeout_seconds,
            )

    def run_stop(self) -> None:
        if self.stop_argv:
            subprocess.run(
                list(self.stop_argv),
                check=True,
                shell=False,
                timeout=self.timeout_seconds,
            )

    def check_ready(self) -> tuple[bool, str]:
        if self.health_url is None:
            return True, "no_health_url_configured"
        return check_loopback_server_health(self.health_url)


def run_guarded_cycle(
    *,
    guard: HostSafetyGuard,
    hooks: ServerLifecycleHooks | None,
    runner_fn: Callable[[Callable[[], str | None]], Any],
) -> dict[str, Any]:
    """Run one guarded execution cycle: preflight, start server, run, and always stop server."""
    preflight_reason = guard.check_boundary()
    if preflight_reason is not None:
        if hooks is not None:
            hooks.run_stop()
        return {
            "paused_reason": preflight_reason,
            "server_started": False,
            "server_stopped": hooks is not None,
            "status": "paused_preflight",
            "summary": None,
        }

    if hooks is not None:
        hooks.run_start()
        ok, detail = hooks.check_ready()
        if not ok:
            hooks.run_stop()
            raise ArtifactError(f"Model server failed readiness check: {detail}")

    try:
        summary = runner_fn(guard.check_boundary)
    finally:
        if hooks is not None:
            hooks.run_stop()

    return {
        "paused_reason": getattr(summary, "paused_reason", None),
        "server_started": hooks is not None,
        "server_stopped": hooks is not None,
        "status": getattr(summary, "status", "finished"),
        "summary": summary,
    }
