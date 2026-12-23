"""Optional host resource guards configured via gitignored host-guard.local.toml,
plus loopback server health checks, lifecycle hooks, and GPU advisory locking."""

from __future__ import annotations

import datetime as dt
import fcntl
import http.client
import re
import subprocess
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from shadow_replay.canonical import ArtifactError
from shadow_replay.runner.client import validate_loopback_endpoint

DEFAULT_LOCAL_CONFIG_NAME = "host-guard.local.toml"
_HHMM_RE = re.compile(r"^(\d{2}):(\d{2})\Z")


def _parse_hhmm(raw: str, *, field_name: str) -> dt.time:
    match = _HHMM_RE.fullmatch(raw.strip())
    if match is None:
        raise ArtifactError(
            f"Invalid {field_name}={raw!r} (expected 24-hour HH:MM in host-guard.local.toml)"
        )
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ArtifactError(f"Out-of-range {field_name}={raw!r} in host-guard.local.toml")
    return dt.time(hour, minute)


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
    """Compute the exact UTC instant when the next local maintenance window begins (DST-safe)."""
    t = local_dt.timetz().replace(tzinfo=None)
    target_date = local_dt.date() if t < start else local_dt.date() + dt.timedelta(days=1)
    cand = dt.datetime.combine(target_date, start, tzinfo=tz).replace(fold=0)
    cand_utc = cand.astimezone(dt.UTC)
    rt_local = cand_utc.astimezone(tz)
    if rt_local.date() == target_date and rt_local.timetz().replace(tzinfo=None) == start:
        return cand_utc

    # Spring-forward transition where `start` falls in a skipped local hour:
    # binary-search [cand_utc - 3h, cand_utc] for the exact transition instant.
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


def is_in_maintenance_window(
    when: dt.datetime,
    *,
    tz: ZoneInfo,
    start: dt.time,
    end: dt.time,
    measured_max_ticket_seconds: float = 0.0,
) -> bool:
    """Return True if `when` falls inside [start, end) in `tz` or within pre-window margin."""
    if measured_max_ticket_seconds < 0:
        raise ValueError("measured_max_ticket_seconds must be non-negative")
    local_dt = when.astimezone(tz) if when.tzinfo is not None else when.replace(tzinfo=tz)
    t = local_dt.timetz().replace(tzinfo=None)
    if start < end:
        in_window = start <= t < end
    elif start > end:
        in_window = t >= start or t < end
    else:
        raise ArtifactError("maintenance_window start and end must differ when enabled")
    if in_window:
        return True
    if measured_max_ticket_seconds > 0:
        when_utc = local_dt.astimezone(dt.UTC)
        next_start_utc = _next_window_start_utc(local_dt, tz=tz, start=start)
        remaining_s = (next_start_utc - when_utc).total_seconds()
        if remaining_s <= measured_max_ticket_seconds:
            return True
    return False


@dataclass(frozen=True)
class HostGuardConfig:
    """Local host-guard configuration; disabled by default when host-guard.local.toml is absent."""

    enabled: bool = False
    disabled_reason: str | None = (
        f"{DEFAULT_LOCAL_CONFIG_NAME} not found; local host schedule and floor guards are disabled"
    )
    pause_signal_path: Path | None = None
    min_mem_available_bytes: int = 0
    require_meminfo: bool = False
    window_enabled: bool = False
    window_tz: ZoneInfo | None = None
    window_start: dt.time | None = None
    window_end: dt.time | None = None


def load_host_guard_config(
    path: Path | None = None,
    *,
    root: Path | None = None,
) -> HostGuardConfig:
    """Load gitignored host-guard.local.toml if present, or return disabled config when absent."""
    base_dir = (root or Path.cwd()).resolve()
    if path is not None:
        target = path if path.is_absolute() else base_dir / path
        if not target.is_file():
            raise ArtifactError(
                f"Missing --guard-config file: {target} "
                "(copy host-guard.example.toml to host-guard.local.toml or omit --guard-config)"
            )
    else:
        target = base_dir / DEFAULT_LOCAL_CONFIG_NAME
        if not target.is_file():
            return HostGuardConfig(
                enabled=False,
                disabled_reason=(
                    f"{DEFAULT_LOCAL_CONFIG_NAME} not found; "
                    "local host schedule and floor guards are disabled"
                ),
            )

    try:
        raw = tomllib.loads(target.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ArtifactError(f"Invalid TOML in {target}: {exc}") from exc

    unknown_top = set(raw) - {"guard", "maintenance_window"}
    if unknown_top:
        raise ArtifactError(f"Unknown section(s) in {target}: {sorted(unknown_top)}")

    guard_tbl = raw.get("guard", {})
    win_tbl = raw.get("maintenance_window", {})
    if not isinstance(guard_tbl, dict) or not isinstance(win_tbl, dict):
        raise ArtifactError(f"Invalid table structure in {target}")

    unknown_guard = set(guard_tbl) - {
        "enabled",
        "pause_signal_file",
        "min_mem_available_mib",
        "require_meminfo",
    }
    if unknown_guard:
        raise ArtifactError(f"Unknown [guard] key(s) in {target}: {sorted(unknown_guard)}")

    unknown_win = set(win_tbl) - {"enabled", "timezone", "start", "end"}
    if unknown_win:
        raise ArtifactError(
            f"Unknown [maintenance_window] key(s) in {target}: {sorted(unknown_win)}"
        )

    enabled = bool(guard_tbl.get("enabled", False))
    raw_pause = guard_tbl.get("pause_signal_file", "")
    if not isinstance(raw_pause, str):
        raise ArtifactError("guard.pause_signal_file must be a string")
    pause_path: Path | None = None
    if raw_pause.strip():
        cand = Path(raw_pause.strip())
        pause_path = cand if cand.is_absolute() else (target.parent / cand)

    raw_mem = guard_tbl.get("min_mem_available_mib", 0)
    if isinstance(raw_mem, bool) or not isinstance(raw_mem, int) or raw_mem < 0:
        raise ArtifactError("guard.min_mem_available_mib must be a non-negative integer")
    require_meminfo = bool(guard_tbl.get("require_meminfo", False))

    win_enabled = bool(win_tbl.get("enabled", False))
    win_tz: ZoneInfo | None = None
    win_start: dt.time | None = None
    win_end: dt.time | None = None
    if enabled and win_enabled:
        tz_raw = win_tbl.get("timezone", "")
        start_raw = win_tbl.get("start", "")
        end_raw = win_tbl.get("end", "")
        if (
            not isinstance(tz_raw, str)
            or not tz_raw.strip()
            or tz_raw.strip() == "Area/Location"
            or not isinstance(start_raw, str)
            or not isinstance(end_raw, str)
        ):
            raise ArtifactError(
                "maintenance_window requires configured IANA timezone, start, and end when enabled"
            )
        try:
            win_tz = ZoneInfo(tz_raw.strip())
        except ZoneInfoNotFoundError as exc:
            raise ArtifactError(f"Unknown IANA timezone {tz_raw!r} in {target}") from exc
        win_start = _parse_hhmm(start_raw, field_name="maintenance_window.start")
        win_end = _parse_hhmm(end_raw, field_name="maintenance_window.end")
        if win_start == win_end:
            raise ArtifactError("maintenance_window.start and end must differ when enabled")

    return HostGuardConfig(
        enabled=enabled,
        disabled_reason=(
            None
            if enabled
            else f"{target.name} has guard.enabled = false; local host guards are disabled"
        ),
        pause_signal_path=pause_path if enabled else None,
        min_mem_available_bytes=raw_mem * 1024 * 1024 if enabled else 0,
        require_meminfo=require_meminfo if enabled else False,
        window_enabled=bool(enabled and win_enabled),
        window_tz=win_tz,
        window_start=win_start,
        window_end=win_end,
    )


@dataclass(frozen=True)
class HostSafetyGuard:
    """Ticket-boundary and mid-run safety check; disabled when no config or thresholds are set."""

    enabled: bool = False
    disabled_reason: str | None = (
        f"{DEFAULT_LOCAL_CONFIG_NAME} not found; local host schedule and floor guards are disabled"
    )
    now_fn: Callable[[], dt.datetime] = lambda: dt.datetime.now(tz=dt.UTC)
    mem_available_fn: Callable[[], int | None] = lambda: read_linux_mem_available_bytes()
    min_mem_bytes: int = 0
    pause_signal_path: Path | None = None
    window_enabled: bool = False
    window_tz: ZoneInfo | None = None
    window_start: dt.time | None = None
    window_end: dt.time | None = None
    measured_max_ticket_seconds: float = 0.0
    require_meminfo: bool = False

    @classmethod
    def from_config(
        cls,
        config: HostGuardConfig,
        *,
        now_fn: Callable[[], dt.datetime] | None = None,
        mem_available_fn: Callable[[], int | None] | None = None,
        measured_max_ticket_seconds: float = 0.0,
        pause_signal_override: Path | None = None,
        min_mem_bytes_override: int | None = None,
        require_meminfo_override: bool | None = None,
    ) -> HostSafetyGuard:
        effective_pause = (
            pause_signal_override if pause_signal_override is not None else config.pause_signal_path
        )
        effective_mem = (
            min_mem_bytes_override
            if min_mem_bytes_override is not None
            else config.min_mem_available_bytes
        )
        effective_req_mem = (
            require_meminfo_override
            if require_meminfo_override is not None
            else config.require_meminfo
        )
        effective_enabled = bool(config.enabled or effective_pause is not None or effective_mem > 0)
        default_tz = config.window_tz or dt.UTC
        return cls(
            enabled=effective_enabled,
            disabled_reason=None if effective_enabled else config.disabled_reason,
            now_fn=now_fn or (lambda: dt.datetime.now(tz=default_tz)),
            mem_available_fn=mem_available_fn or (lambda: read_linux_mem_available_bytes()),
            min_mem_bytes=effective_mem,
            pause_signal_path=effective_pause,
            window_enabled=bool(config.enabled and config.window_enabled),
            window_tz=config.window_tz,
            window_start=config.window_start,
            window_end=config.window_end,
            measured_max_ticket_seconds=measured_max_ticket_seconds,
            require_meminfo=effective_req_mem,
        )

    def status_message(self) -> str:
        """Human-readable status explaining whether local host guards are enabled or disabled."""
        if not self.enabled:
            return (
                self.disabled_reason
                or f"{DEFAULT_LOCAL_CONFIG_NAME} not active; local host guards are disabled"
            )
        return "local host guards enabled"

    def _check(self, *, margin_seconds: float) -> str | None:
        if not self.enabled:
            return None

        if self.pause_signal_path is not None and self.pause_signal_path.exists():
            return "pause_signal"

        if (
            self.window_enabled
            and self.window_tz is not None
            and self.window_start is not None
            and self.window_end is not None
            and is_in_maintenance_window(
                self.now_fn(),
                tz=self.window_tz,
                start=self.window_start,
                end=self.window_end,
                measured_max_ticket_seconds=margin_seconds,
            )
        ):
            return "maintenance_window"

        if self.min_mem_bytes > 0:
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
        """Between-turn check: enforces pause signal, hard window (margin=0), and RAM floor."""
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
