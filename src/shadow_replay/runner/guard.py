"""Host safety guards: backup window, 20 GiB RAM floor, card hand-back, loopback health."""

from __future__ import annotations

import datetime as dt
import fcntl
import http.client
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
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


def _next_window_start_utc(
    local_dt: dt.datetime,
    *,
    tz: ZoneInfo,
    start: dt.time,
) -> dt.datetime:
    """Compute the exact UTC instant when the next local backup window begins (DST-safe)."""
    t = local_dt.timetz().replace(tzinfo=None)
    target_date = local_dt.date() if t < start else local_dt.date() + dt.timedelta(days=1)
    cand = dt.datetime.combine(target_date, start, tzinfo=tz).replace(fold=0)
    cand_utc = cand.astimezone(dt.UTC)
    rt_local = cand_utc.astimezone(tz)
    if rt_local.date() == target_date and rt_local.timetz().replace(tzinfo=None) == start:
        return cand_utc

    # Spring-forward gap (e.g. 02:45 skipped when 01:59:59 jumps to 03:00:00 CDT):
    # binary-search [cand_utc - 3h, cand_utc] for the exact transition instant where
    # local date/time reaches >= (target_date, start).
    lo = cand_utc - dt.timedelta(hours=3)
    hi = cand_utc
    for _ in range(32):
        mid = lo + (hi - lo) / 2
        mid_local = mid.astimezone(tz)
        mid_key = (mid_local.date(), mid_local.timetz().replace(tzinfo=None))
        if mid_key >= (target_date, start):
            hi = mid
        else:
            lo = mid
    return hi


def is_in_backup_window(
    when: dt.datetime,
    *,
    tz: ZoneInfo = BACKUP_TZ,
    start: dt.time = BACKUP_START_TIME,
    end: dt.time = BACKUP_END_TIME,
    measured_max_ticket_seconds: float = 0.0,
) -> bool:
    """Return True if `when` falls inside [02:45, 05:20) CST/CDT or cannot finish before start."""
    if measured_max_ticket_seconds < 0:
        raise ValueError("measured_max_ticket_seconds must be non-negative")
    local_dt = when.astimezone(tz) if when.tzinfo is not None else when.replace(tzinfo=tz)
    t = local_dt.timetz().replace(tzinfo=None)
    if start <= t < end:
        return True
    if measured_max_ticket_seconds > 0:
        when_utc = local_dt.astimezone(dt.UTC)
        next_start_utc = _next_window_start_utc(local_dt, tz=tz, start=start)
        remaining_s = (next_start_utc - when_utc).total_seconds()
        if remaining_s <= measured_max_ticket_seconds:
            return True
    return False


@dataclass(frozen=True)
class HostSafetyGuard:
    """Ticket-boundary and mid-run safety check evaluated before each ticket/request."""

    now_fn: Callable[[], dt.datetime] = lambda: dt.datetime.now(tz=BACKUP_TZ)
    mem_available_fn: Callable[[], int | None] = lambda: read_linux_mem_available_bytes()
    min_mem_bytes: int = MIN_MEM_AVAILABLE_BYTES
    handback_signal_path: Path | None = None
    enforce_backup_window: bool = True
    measured_max_ticket_seconds: float = 0.0
    require_meminfo: bool = False

    def _check(self, *, margin_seconds: float) -> str | None:
        if self.handback_signal_path is not None and self.handback_signal_path.exists():
            return "card_handback"

        if self.enforce_backup_window and is_in_backup_window(
            self.now_fn(),
            measured_max_ticket_seconds=margin_seconds,
        ):
            return "backup_window"

        avail = self.mem_available_fn()
        if avail is None:
            if self.require_meminfo:
                return "meminfo_unavailable"
        elif avail < self.min_mem_bytes:
            return "low_memory"

        return None

    def check_boundary(self) -> str | None:
        """Ticket-boundary check including pre-window `measured_max_ticket_seconds` margin."""
        return self._check(margin_seconds=self.measured_max_ticket_seconds)

    def check_mid_ticket(self) -> str | None:
        """Between-turn check: enforces hand-back, hard backup window (margin=0), and RAM floor."""
        return self._check(margin_seconds=0.0)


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
    """Shell-free argv hooks to start/stop/poll the single active loopback model server."""

    health_url: str | None = None
    start_argv: tuple[str, ...] | None = None
    stop_argv: tuple[str, ...] | None = None
    timeout_seconds: float = 30.0
    readiness_timeout_seconds: float = 30.0
    readiness_poll_interval_seconds: float = 0.1

    def __post_init__(self) -> None:
        if self.health_url is not None:
            validate_loopback_endpoint(self.health_url)
        if self.start_argv and not self.health_url:
            raise ArtifactError("health_url is required when start_argv is configured")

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

    def wait_until_ready(self) -> tuple[bool, str]:
        if self.health_url is None:
            return True, "no_health_url_configured"
        deadline = time.monotonic() + max(0.0, self.readiness_timeout_seconds)
        last_detail = "unprobed"
        while True:
            ok, last_detail = check_loopback_server_health(self.health_url)
            if ok:
                return True, last_detail
            if time.monotonic() >= deadline:
                return False, last_detail
            time.sleep(max(0.01, self.readiness_poll_interval_seconds))


def try_acquire_gpu_lock(gpu_lock_path: Path) -> BinaryIO | None:
    """Acquire non-blocking exclusive flock on `gpu_lock_path`, or return None if held."""
    gpu_lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = gpu_lock_path.open("a+b")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fh.close()
        return None
    except BaseException:
        fh.close()
        raise
    return fh


def release_gpu_lock(lock_fh: BinaryIO | None) -> None:
    """Release exclusive flock and close file descriptor if held."""
    if lock_fh is not None:
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
        finally:
            lock_fh.close()


def run_guarded_cycle(
    *,
    guard: HostSafetyGuard,
    hooks: ServerLifecycleHooks | None,
    runner_fn: Callable[[Callable[[], str | None]], Any],
    gpu_lock_path: Path | None = None,
) -> dict[str, Any]:
    """Run one guarded execution cycle: preflight, lock, start+poll server, run, stop, unlock."""
    preflight_reason = guard.check_boundary()
    if preflight_reason is not None:
        return {
            "paused_reason": preflight_reason,
            "server_started": False,
            "server_stopped": False,
            "status": "paused_preflight",
            "summary": None,
        }

    lock_fh: BinaryIO | None = None
    if gpu_lock_path is not None:
        lock_fh = try_acquire_gpu_lock(gpu_lock_path)
        if lock_fh is None:
            return {
                "paused_reason": "gpu_busy",
                "server_started": False,
                "server_stopped": False,
                "status": "paused_preflight",
                "summary": None,
            }

    try:
        if hooks is None:
            summary = runner_fn(guard.check_boundary)
            return {
                "paused_reason": getattr(summary, "paused_reason", None),
                "server_started": False,
                "server_stopped": False,
                "status": getattr(summary, "status", "finished"),
                "summary": summary,
            }

        try:
            hooks.run_start()
            ok, detail = hooks.wait_until_ready()
            if not ok:
                raise ArtifactError(f"Model server failed readiness check: {detail}")
            summary = runner_fn(guard.check_boundary)
        finally:
            hooks.run_stop()

        return {
            "paused_reason": getattr(summary, "paused_reason", None),
            "server_started": True,
            "server_stopped": True,
            "status": getattr(summary, "status", "finished"),
            "summary": summary,
        }
    finally:
        release_gpu_lock(lock_fh)
