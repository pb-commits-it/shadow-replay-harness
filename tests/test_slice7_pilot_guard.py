"""Slice 7 tests: host safety guards, pre-registration enforcement, and 10-ticket dev pilot."""

from __future__ import annotations

import copy
import datetime as dt
import fcntl
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from shadow_replay.agent.policy import SupportPolicyV1, load_support_policy
from shadow_replay.canonical import ArtifactError, parse_strict_json, sha256_hex
from shadow_replay.cli import main as cli_main
from shadow_replay.commitments import verify_commitments, write_commitments
from shadow_replay.pilot import (
    run_development_pilot,
    run_dryrun_pilot_suite,
    select_longest_development_tickets,
)
from shadow_replay.runner.client import LoopbackViolationError
from shadow_replay.runner.guard import (
    HostSafetyGuard,
    ServerLifecycleHooks,
    check_loopback_server_health,
    is_in_maintenance_window,
    load_host_guard_config,
    read_linux_mem_available_bytes,
    run_guarded_cycle,
)
from shadow_replay.runner.run import run_model_replay
from shadow_replay.tickets.generator import load_frozen_split

SYNTHETIC_TZ = ZoneInfo("Europe/London")
SYNTHETIC_START = dt.time(13, 15)
SYNTHETIC_END = dt.time(14, 45)
SYNTHETIC_MIN_MEM_BYTES = 4096 * 1024 * 1024

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


class _TwoStepPilotHandler(BaseHTTPRequestHandler):
    ready_after_gets = 1
    get_count = 0

    def do_GET(self) -> None:
        type(self).get_count += 1
        if type(self).get_count < type(self).ready_after_gets:
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"status":"loading"}')
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def do_POST(self) -> None:
        assert self.path == "/v1/chat/completions"
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        has_tool_reply = any(m.get("role") == "tool" for m in body.get("messages", []))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if not has_tool_reply:
            c1 = {
                "choices": [
                    {
                        "delta": {
                            "role": "assistant",
                            "tool_calls": [
                                {
                                    "function": {
                                        "arguments": '{"reason":"Pilot escalation check"}',
                                        "name": "escalate",
                                    },
                                    "id": "call_p0",
                                    "index": 0,
                                    "type": "function",
                                }
                            ],
                        },
                        "finish_reason": None,
                        "index": 0,
                    }
                ]
            }
            c2 = {
                "choices": [{"delta": {}, "finish_reason": "tool_calls", "index": 0}],
                "usage": {"completion_tokens": 14, "prompt_tokens": 280},
            }
        else:
            c1 = {
                "choices": [
                    {
                        "delta": {"content": "Escalated in pilot.", "role": "assistant"},
                        "finish_reason": None,
                        "index": 0,
                    }
                ]
            }
            c2 = {
                "choices": [{"delta": {}, "finish_reason": "stop", "index": 0}],
                "usage": {"completion_tokens": 10, "prompt_tokens": 310},
            }
        self.wfile.write(f"data: {json.dumps(c1)}\n\n".encode())
        self.wfile.write(f"data: {json.dumps(c2)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, format: str, *args: object) -> None:
        return


def test_maintenance_window_dst_margin_ram_floor_and_mid_ticket_separation(tmp_path: Path) -> None:
    # Synthetic window [13:15, 14:45) Europe/London
    assert not is_in_maintenance_window(
        dt.datetime(2026, 6, 18, 13, 14, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=SYNTHETIC_START,
        end=SYNTHETIC_END,
    )
    assert is_in_maintenance_window(
        dt.datetime(2026, 6, 18, 13, 14, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=SYNTHETIC_START,
        end=SYNTHETIC_END,
        measured_max_ticket_seconds=60.0,
    )
    assert not is_in_maintenance_window(
        dt.datetime(2026, 6, 18, 13, 13, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=SYNTHETIC_START,
        end=SYNTHETIC_END,
        measured_max_ticket_seconds=60.0,
    )
    assert is_in_maintenance_window(
        dt.datetime(2026, 6, 18, 13, 15, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=SYNTHETIC_START,
        end=SYNTHETIC_END,
    )
    assert is_in_maintenance_window(
        dt.datetime(2026, 6, 18, 14, 44, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=SYNTHETIC_START,
        end=SYNTHETIC_END,
    )
    assert not is_in_maintenance_window(
        dt.datetime(2026, 6, 18, 14, 45, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=SYNTHETIC_START,
        end=SYNTHETIC_END,
    )

    # S1: Spring-forward 2027-03-28 in Europe/London (00:59:59 GMT jumps to 02:00:00 BST,
    # skipping 01:30): at 00:59 GMT only 60 real seconds remain before 02:00 BST.
    assert is_in_maintenance_window(
        dt.datetime(2027, 3, 28, 0, 59, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=dt.time(1, 30),
        end=dt.time(2, 30),
        measured_max_ticket_seconds=1800.0,
    )
    assert not is_in_maintenance_window(
        dt.datetime(2027, 3, 28, 0, 58, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=dt.time(1, 30),
        end=dt.time(2, 30),
        measured_max_ticket_seconds=60.0,
    )

    # Fall-back 2026-10-25 in Europe/London (00:30 BST has 2h30m real time before 02:00 GMT)
    assert is_in_maintenance_window(
        dt.datetime(2026, 10, 25, 0, 30, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=dt.time(2, 0),
        end=dt.time(3, 0),
        measured_max_ticket_seconds=2 * 3600 + 35 * 60,
    )
    assert not is_in_maintenance_window(
        dt.datetime(2026, 10, 25, 0, 30, tzinfo=SYNTHETIC_TZ),
        tz=SYNTHETIC_TZ,
        start=dt.time(2, 0),
        end=dt.time(3, 0),
        measured_max_ticket_seconds=2 * 3600,
    )

    fake_meminfo = tmp_path / "meminfo"
    fake_meminfo.write_text("MemTotal:       65536000 kB\nMemAvailable:   24000000 kB\n")
    assert read_linux_mem_available_bytes(fake_meminfo) == 24_000_000 * 1024

    def safe_time() -> dt.datetime:
        return dt.datetime(2026, 6, 18, 10, 0, tzinfo=SYNTHETIC_TZ)

    def near_window_time() -> dt.datetime:
        return dt.datetime(2026, 6, 18, 13, 14, 15, tzinfo=SYNTHETIC_TZ)

    low_mem_guard = HostSafetyGuard(
        enabled=True,
        now_fn=safe_time,
        mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES - 1,
        min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
    )
    assert low_mem_guard.check_boundary() == "low_memory"
    assert low_mem_guard.check_mid_ticket() == "low_memory"

    # S2: Pre-window margin pauses at ticket boundary, NOT mid-ticket once a ticket already started!
    margin_guard = HostSafetyGuard(
        enabled=True,
        now_fn=near_window_time,
        mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES + 1024,
        min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
        window_enabled=True,
        window_tz=SYNTHETIC_TZ,
        window_start=SYNTHETIC_START,
        window_end=SYNTHETIC_END,
        measured_max_ticket_seconds=60.0,
    )
    assert margin_guard.check_boundary() == "maintenance_window"
    assert margin_guard.check_mid_ticket() is None

    pause_file = tmp_path / "pause.signal"
    sig_guard = HostSafetyGuard(
        enabled=True,
        now_fn=safe_time,
        mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES + 1024,
        min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
        pause_signal_path=pause_file,
    )
    assert sig_guard.check_boundary() is None
    pause_file.write_text("pause\n", encoding="utf-8")
    assert sig_guard.check_boundary() == "pause_signal"
    assert sig_guard.check_mid_ticket() == "pause_signal"

    # N3: Preflight pause does NOT run stop_argv or claim server_stopped=True!
    stop_log = tmp_path / "preflight-stop.log"
    preflight_cycle = run_guarded_cycle(
        guard=sig_guard,
        hooks=ServerLifecycleHooks(
            health_url="http://127.0.0.1:9999/health",
            stop_argv=(
                sys.executable,
                "-c",
                f"from pathlib import Path; Path({str(stop_log)!r}).write_text('stopped')",
            ),
        ),
        runner_fn=lambda _p: None,
    )
    assert preflight_cycle["status"] == "paused_preflight"
    assert preflight_cycle["server_started"] is False
    assert preflight_cycle["server_stopped"] is False
    assert not stop_log.exists()


def test_lifecycle_exception_safety_readiness_polling_and_mid_run_pause(tmp_path: Path) -> None:
    """M2: Validate health_url before start, always run stop_argv on start failure, poll health."""
    lifecycle_log = tmp_path / "lifecycle-err.log"
    log_str = str(lifecycle_log)

    # H1: Non-loopback health_url rejected in __post_init__ BEFORE any start_argv runs!
    with pytest.raises(LoopbackViolationError, match=r"127\.0\.0\.1"):
        ServerLifecycleHooks(
            health_url="http://10.0.0.5:8080/health",
            start_argv=(
                sys.executable,
                "-c",
                f"from pathlib import Path; Path({log_str!r}).open('a').write('start\\n')",
            ),
        )
    assert not lifecycle_log.exists()

    # start_argv without health_url fails closed!
    with pytest.raises(ArtifactError, match="health_url"):
        ServerLifecycleHooks(start_argv=(sys.executable, "-c", "pass"))

    # H2: start_argv exits non-zero -> stop_argv STILL runs via try/finally!
    fail_script = (
        f"import sys; from pathlib import Path; "
        f"Path({log_str!r}).open('a').write('start\\n'); sys.exit(1)"
    )
    fail_hooks = ServerLifecycleHooks(
        health_url="http://127.0.0.1:9999/health",
        start_argv=(sys.executable, "-c", fail_script),
        stop_argv=(
            sys.executable,
            "-c",
            f"from pathlib import Path; Path({log_str!r}).open('a').write('stop\\n')",
        ),
    )
    safe_guard = HostSafetyGuard(
        enabled=True,
        now_fn=lambda: dt.datetime(2026, 6, 18, 10, 0, tzinfo=SYNTHETIC_TZ),
        mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
        min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
    )
    with pytest.raises(subprocess.CalledProcessError):
        run_guarded_cycle(guard=safe_guard, hooks=fail_hooks, runner_fn=lambda _p: None)
    assert lifecycle_log.read_text().splitlines() == ["start", "stop"]

    # Readiness polling (server returns 503 twice then 200) + mid-run low_memory pause & resume
    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:2]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    _TwoStepPilotHandler.get_count = 0
    _TwoStepPilotHandler.ready_after_gets = 3
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TwoStepPilotHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        base_url = f"http://127.0.0.1:{port}"
        ok_log = tmp_path / "lifecycle-ok.log"
        ok_str = str(ok_log)
        hooks = ServerLifecycleHooks(
            health_url=f"{base_url}/health",
            readiness_poll_interval_seconds=0.02,
            start_argv=(
                sys.executable,
                "-c",
                f"from pathlib import Path; Path({ok_str!r}).open('a').write('start\\n')",
            ),
            stop_argv=(
                sys.executable,
                "-c",
                f"from pathlib import Path; Path({ok_str!r}).open('a').write('stop\\n')",
            ),
        )

        mem_calls = 0

        def _dropping_mem() -> int:
            nonlocal mem_calls
            mem_calls += 1
            if mem_calls >= 3:
                return SYNTHETIC_MIN_MEM_BYTES - 4096
            return SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3

        guard1 = HostSafetyGuard(
            enabled=True,
            now_fn=lambda: dt.datetime(2026, 6, 18, 10, 0, tzinfo=SYNTHETIC_TZ),
            mem_available_fn=_dropping_mem,
            min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
        )
        run_dir = tmp_path / "guarded-run"
        cycle1 = run_guarded_cycle(
            guard=guard1,
            hooks=hooks,
            runner_fn=lambda pause_fn: run_model_replay(
                run_dir=run_dir,
                model_id="Qwen3-8B",
                endpoint_url=base_url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
                pause_check=pause_fn,
            ),
        )
        assert cycle1["status"] == "paused"
        assert cycle1["paused_reason"] == "low_memory"
        assert _TwoStepPilotHandler.get_count >= 3
        assert ok_log.read_text().splitlines() == ["start", "stop"]

        guard2 = HostSafetyGuard(
            enabled=True,
            now_fn=lambda: dt.datetime(2026, 6, 18, 10, 10, tzinfo=SYNTHETIC_TZ),
            mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
            min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
        )
        cycle2 = run_guarded_cycle(
            guard=guard2,
            hooks=hooks,
            runner_fn=lambda pause_fn: run_model_replay(
                run_dir=run_dir,
                model_id="Qwen3-8B",
                endpoint_url=base_url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
                pause_check=pause_fn,
            ),
        )
        assert cycle2["status"] == "finished"
        assert cycle2["summary"].completed_count == 2
        assert ok_log.read_text().splitlines() == ["start", "stop", "start", "stop"]
    finally:
        _TwoStepPilotHandler.ready_after_gets = 1
        server.shutdown()
        server.server_close()


def test_preregistration_weights_policy_and_ticket_binding_on_held_out(tmp_path: Path) -> None:
    """M1 + S3 + S4: Enforce pinned weights_sha256, policy SHA-256, ticket bytes, and CLI flags."""
    unpinned_file = tmp_path / "commitments" / "unpinned.json"
    doc = write_commitments(unpinned_file, TICKETS_DIR)
    assert doc["schema"] == "support.commitments.v1"
    assert doc["method"]["seed"] == 0
    assert verify_commitments(unpinned_file, TICKETS_DIR) == doc

    held_tickets, _, _ = load_frozen_split(TICKETS_DIR, "held-out")
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    # M1 Probe 1: unpinned weights_sha256 (null) + caller weights_sha256="ab"*32 -> REFUSED!
    with pytest.raises(ArtifactError, match="unpinned weights_sha256"):
        run_model_replay(
            run_dir=tmp_path / "refused-null-pin",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=unpinned_file,
            tickets_dir=TICKETS_DIR,
        )

    pinned_file = tmp_path / "commitments" / "pinned.json"
    assert (
        cli_main(
            [
                "commitments",
                "--commitments-file",
                str(pinned_file),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--pin-weights",
                f"Qwen3-8B={'cd' * 32}",
            ]
        )
        == 0
    )

    # M1 Probe 2: committed pin "cd"*32 + caller "ab"*32 -> REFUSED!
    with pytest.raises(ArtifactError, match="weights_sha256"):
        run_model_replay(
            run_dir=tmp_path / "refused-wrong-pin",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="ab" * 32,
            commitments_path=pinned_file,
            tickets_dir=TICKETS_DIR,
        )

    # M1 Probe 3: committed pin "cd"*32 + caller None -> REFUSED!
    with pytest.raises(ArtifactError, match="weights_sha256"):
        run_model_replay(
            run_dir=tmp_path / "refused-none-caller",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            weights_sha256=None,
            commitments_path=pinned_file,
            tickets_dir=TICKETS_DIR,
        )

    # S4 Probe P8: tampered caller policy (threshold_cents=100000) -> REFUSED!
    base_pol = load_support_policy()
    bad_pol = SupportPolicyV1(
        policy_id=base_pol.policy_id,
        version=base_pol.version,
        client=base_pol.client,
        fictional_client=base_pol.fictional_client,
        synthetic=base_pol.synthetic,
        currency=base_pol.currency,
        threshold_cents=100000,
        threshold_inclusive=base_pol.threshold_inclusive,
        threshold_display="$1,000.00",
        return_window_days=base_pol.return_window_days,
        operations=base_pol.operations,
        approval_rule=base_pol.approval_rule,
        canonical_sha256="ff" * 32,
    )
    with pytest.raises(ArtifactError, match="policy SHA-256"):
        run_model_replay(
            run_dir=tmp_path / "refused-bad-policy",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            policy=bad_pol,
            weights_sha256="cd" * 32,
            commitments_path=pinned_file,
            tickets_dir=TICKETS_DIR,
        )

    # S4 Probe P8: mutated threshold_cents while keeping genuine canonical_sha256 -> REFUSED!
    forged_pol = SupportPolicyV1(
        policy_id=base_pol.policy_id,
        version=base_pol.version,
        client=base_pol.client,
        fictional_client=base_pol.fictional_client,
        synthetic=base_pol.synthetic,
        currency=base_pol.currency,
        threshold_cents=100000,
        threshold_inclusive=base_pol.threshold_inclusive,
        threshold_display=base_pol.threshold_display,
        return_window_days=base_pol.return_window_days,
        operations=base_pol.operations,
        approval_rule=base_pol.approval_rule,
        canonical_sha256=base_pol.canonical_sha256,
    )
    with pytest.raises(ArtifactError, match="policy SHA-256"):
        run_model_replay(
            run_dir=tmp_path / "refused-forged-policy",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            policy=forged_pol,
            weights_sha256="cd" * 32,
            commitments_path=pinned_file,
            tickets_dir=TICKETS_DIR,
        )

    # S4 Probe P9: tampered held-out ticket message -> REFUSED!
    tampered_t0 = copy.deepcopy(held_tickets[0])
    tampered_t0["agent_input"]["message"] = "Edited message after freeze"
    with pytest.raises(ArtifactError, match="disagrees with frozen held-out dataset"):
        run_model_replay(
            run_dir=tmp_path / "refused-bad-ticket",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=(tampered_t0,),
            dataset_manifest_sha256=manifest_sha,
            weights_sha256="cd" * 32,
            commitments_path=pinned_file,
            tickets_dir=TICKETS_DIR,
        )

    # S3: With active maintenance_window, held-out CLI refuses without --max-ticket-seconds,
    # and an explicit missing --guard-config fails closed!
    active_guard_cfg = tmp_path / "active-guard.toml"
    active_guard_cfg.write_text(
        "[guard]\n"
        "enabled = true\n\n"
        "[maintenance_window]\n"
        "enabled = true\n"
        'timezone = "Europe/London"\n'
        'start = "13:15"\n'
        'end = "14:45"\n',
        encoding="utf-8",
    )
    assert load_host_guard_config(active_guard_cfg).window_enabled is True
    assert (
        cli_main(
            [
                "run",
                "--split",
                "held-out",
                "--run-dir",
                str(tmp_path / "refused-missing-cfg"),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--commitments-file",
                str(pinned_file),
                "--model",
                "Qwen3-8B",
                "--weights-sha256",
                "cd" * 32,
                "--guard-config",
                str(tmp_path / "absent-guard.toml"),
                "--endpoint",
                "http://127.0.0.1:9999",
            ]
        )
        == 1
    )
    assert (
        cli_main(
            [
                "run",
                "--split",
                "held-out",
                "--run-dir",
                str(tmp_path / "refused-no-margin"),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--commitments-file",
                str(pinned_file),
                "--model",
                "Qwen3-8B",
                "--weights-sha256",
                "cd" * 32,
                "--guard-config",
                str(active_guard_cfg),
                "--endpoint",
                "http://127.0.0.1:9999",
            ]
        )
        == 1
    )


def test_dryrun_pilot_honest_incomplete_on_pause_and_pinned_gpu_pilot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M1 + M3 + S5: Dry-run suite, incomplete receipt on pause, and pinned weights on pilot."""
    selected = select_longest_development_tickets(TICKETS_DIR, count=10)
    assert len(selected) == 10
    assert all(t["split"] == "development" for t in selected)

    unpinned_path = tmp_path / "commitments" / "unpinned.json"
    write_commitments(unpinned_path, TICKETS_DIR)

    # Simulate a low-RAM verification host so dry-run proves it never enforces a GPU RAM floor
    monkeypatch.setattr(
        "shadow_replay.runner.guard.read_linux_mem_available_bytes",
        lambda: 2 * 1024**3,
    )

    # 1. Clean 3-model dry-run pilot via CLI (zero GPU, unpinned allowed only in dry-run)
    clean_pilot_dir = tmp_path / "pilot-clean"
    assert (
        cli_main(
            [
                "pilot",
                "--dry-run",
                "--pilot-dir",
                str(clean_pilot_dir),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--commitments-file",
                str(unpinned_path),
            ]
        )
        == 0
    )
    suite = parse_strict_json(
        (clean_pilot_dir / "pilot_suite_receipt.json").read_text(encoding="utf-8")
    )
    assert suite["dry_run"] is True
    assert suite["gpu_used"] is False
    assert all(m["fit_status"] == "fits" and m["completed_count"] == 10 for m in suite["models"])

    # 2. Simulated OOM on Qwen3-14B -> fit_status="not_run" with explicit reason, never dropped!
    oom_suite = run_dryrun_pilot_suite(
        pilot_root=tmp_path / "pilot-oom",
        tickets_dir=TICKETS_DIR,
        commitments_path=unpinned_path,
        simulate_unfit_reasons={
            "Qwen3-14B": "CUDA out of memory allocating 8192-token KV cache on 12 GB card"
        },
    )
    by_model = {m["model_id"]: m for m in oom_suite["models"]}
    assert by_model["Qwen3-8B"]["fit_status"] == "fits"
    assert by_model["Qwen3-14B"]["fit_status"] == "not_run"
    assert by_model["Qwen3-14B"]["max_ticket_seconds"] is None

    # 3. M1 on non-dry-run pilot: refuses if weights_sha256 is unpinned!
    with pytest.raises(ArtifactError, match="unpinned weights_sha256"):
        run_development_pilot(
            pilot_dir=tmp_path / "pilot-unpinned-refused",
            tickets_dir=TICKETS_DIR,
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            commitments_path=unpinned_path,
            weights_sha256="ab" * 32,
        )

    fake_gguf = tmp_path / "qwen3-8b.gguf"
    fake_gguf.write_bytes(b"synthetic-gguf-header-for-hash-test")
    gguf_sha = sha256_hex(fake_gguf.read_bytes())
    pinned_path = tmp_path / "commitments" / "pinned.json"
    write_commitments(pinned_path, TICKETS_DIR, weights_by_model={"Qwen3-8B": gguf_sha})

    # 4. M3: Guard pause before ticket 1 writes fit_status="incomplete" and max_ticket_seconds=None!
    low_mem_guard = HostSafetyGuard(
        enabled=True,
        now_fn=lambda: dt.datetime(2026, 6, 18, 10, 0, tzinfo=SYNTHETIC_TZ),
        mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES - 1,
        min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
    )
    paused_rec = run_development_pilot(
        pilot_dir=tmp_path / "pilot-paused",
        tickets_dir=TICKETS_DIR,
        model_id="Qwen3-8B",
        endpoint_url="http://127.0.0.1:9999",
        commitments_path=pinned_path,
        weights_sha256=gguf_sha,
        guard=low_mem_guard,
    )
    assert paused_rec["fit_status"] == "incomplete"
    assert paused_rec["status"] == "paused"
    assert paused_rec["finished"] is False
    assert paused_rec["completed_count"] == 0
    assert paused_rec["max_ticket_seconds"] is None

    # 5. Live single-model pilot via CLI with --weights-file against loopback server!
    _TwoStepPilotHandler.get_count = 0
    _TwoStepPilotHandler.ready_after_gets = 1
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TwoStepPilotHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        ok, detail = check_loopback_server_health(f"http://127.0.0.1:{port}/health")
        assert ok and detail == "healthy:200"

        live_pilot_dir = tmp_path / "pilot-live-cli"
        monkeypatch.setattr(
            "shadow_replay.runner.guard.read_linux_mem_available_bytes",
            lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
        )
        rc = cli_main(
            [
                "pilot",
                "--pilot-dir",
                str(live_pilot_dir),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--commitments-file",
                str(pinned_path),
                "--model",
                "Qwen3-8B",
                "--weights-file",
                str(fake_gguf),
                "--endpoint",
                f"http://127.0.0.1:{port}",
                "--health-url",
                f"http://127.0.0.1:{port}/health",
                "--no-require-meminfo",
            ]
        )
        assert rc == 0
        receipt = parse_strict_json(
            (live_pilot_dir / "pilot_receipt.json").read_text(encoding="utf-8")
        )
        assert receipt["finished"] is True
        assert receipt["fit_status"] == "fits"
        assert receipt["completed_count"] == 10
        assert isinstance(receipt["max_ticket_seconds"], float)
    finally:
        server.shutdown()
        server.server_close()

    # 6. R2-M1: All-400 non-fit and all-404 responses MUST NOT report fit_status == "fits"!
    http_err_code = 400
    http_err_body = b'{"error":{"type":"invalid_request_error","message":"bad template"}}'

    class _Http4xxPilotHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            self.send_response(http_err_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(http_err_body)))
            self.end_headers()
            self.wfile.write(http_err_body)

        def log_message(self, format: str, *args: object) -> None:
            return

    err_server = ThreadingHTTPServer(("127.0.0.1", 0), _Http4xxPilotHandler)
    err_thread = threading.Thread(target=err_server.serve_forever, daemon=True)
    err_thread.start()
    try:
        err_url = f"http://127.0.0.1:{err_server.server_address[1]}"
        safe_g = HostSafetyGuard(
            enabled=True,
            now_fn=lambda: dt.datetime(2026, 6, 18, 10, 0, tzinfo=SYNTHETIC_TZ),
            mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
            min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
        )

        # (a) All-400 non-fit error -> fit_status="error", max_ticket_seconds=None
        http_err_code = 400
        http_err_body = b'{"error":{"type":"invalid_request_error","message":"bad template"}}'
        rec_400 = run_development_pilot(
            pilot_dir=tmp_path / "pilot-all-400",
            tickets_dir=TICKETS_DIR,
            model_id="Qwen3-8B",
            endpoint_url=err_url,
            commitments_path=pinned_path,
            weights_sha256=gguf_sha,
            guard=safe_g,
        )
        assert rec_400["fit_status"] == "error"
        assert rec_400["status"] == "error"
        assert rec_400["finished"] is False
        assert rec_400["max_ticket_seconds"] is None
        assert rec_400["not_run_reason"] == "http_400"

        # (b) All-404 wrong endpoint -> fit_status="error", max_ticket_seconds=None
        http_err_code = 404
        http_err_body = b"Not Found"
        rec_404 = run_development_pilot(
            pilot_dir=tmp_path / "pilot-all-404",
            tickets_dir=TICKETS_DIR,
            model_id="Qwen3-8B",
            endpoint_url=err_url,
            commitments_path=pinned_path,
            weights_sha256=gguf_sha,
            guard=safe_g,
        )
        assert rec_404["fit_status"] == "error"
        assert rec_404["status"] == "error"
        assert rec_404["finished"] is False
        assert rec_404["max_ticket_seconds"] is None
        assert rec_404["not_run_reason"] == "http_404"

        # (c) llama-server context overflow 400 -> fit_status="not_run" with type+message (N-a)
        http_err_code = 400
        http_err_body = (
            b'{"error":{"code":400,"type":"exceed_context_size_error",'
            b'"message":"request exceeds context window"}}'
        )
        rec_ctx = run_development_pilot(
            pilot_dir=tmp_path / "pilot-ctx-400",
            tickets_dir=TICKETS_DIR,
            model_id="Qwen3-8B",
            endpoint_url=err_url,
            commitments_path=pinned_path,
            weights_sha256=gguf_sha,
            guard=safe_g,
        )
        assert rec_ctx["fit_status"] == "not_run"
        assert rec_ctx["status"] == "not_run"
        assert rec_ctx["max_ticket_seconds"] is None
        assert "exceed_context_size_error" in str(rec_ctx["not_run_reason"])
    finally:
        err_server.shutdown()
        err_server.server_close()


def test_r3_s1_dryrun_pilot_succeeds_against_pinned_commitments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R3-S1: pilot --dry-run without CLI weights flags succeeds on pinned commitments."""
    monkeypatch.setattr(
        "shadow_replay.runner.guard.read_linux_mem_available_bytes",
        lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
    )
    pinned_all = tmp_path / "commitments" / "pinned-all.json"
    write_commitments(
        pinned_all,
        TICKETS_DIR,
        weights_by_model={
            "Qwen3-8B": "11" * 32,
            "Mistral-Nemo-Instruct-2407": "22" * 32,
            "Qwen3-14B": "33" * 32,
        },
    )

    dry_dir = tmp_path / "dryrun-on-pinned"
    rc = cli_main(
        [
            "pilot",
            "--dry-run",
            "--pilot-dir",
            str(dry_dir),
            "--tickets-dir",
            str(TICKETS_DIR),
            "--commitments-file",
            str(pinned_all),
        ]
    )
    assert rc == 0
    suite = parse_strict_json((dry_dir / "pilot_suite_receipt.json").read_text(encoding="utf-8"))
    assert all(m["fit_status"] == "fits" and m["completed_count"] == 10 for m in suite["models"])
    for model_id in ("qwen3-8b", "mistral-nemo-instruct-2407", "qwen3-14b"):
        meta = parse_strict_json((dry_dir / model_id / "run_meta.json").read_text(encoding="utf-8"))
        assert meta["weights_sha256"] is None

    # Explicit mismatching weights_sha256 on dry-run still fails closed
    with pytest.raises(ArtifactError, match="weights_sha256"):
        run_development_pilot(
            pilot_dir=tmp_path / "dryrun-bad-explicit",
            tickets_dir=TICKETS_DIR,
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            commitments_path=pinned_all,
            dry_run=True,
            weights_sha256="ff" * 32,
        )

    # Non-dry-run pilot without --weights-file/--weights-sha256 still fails closed
    assert (
        cli_main(
            [
                "pilot",
                "--pilot-dir",
                str(tmp_path / "live-missing-weights"),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--commitments-file",
                str(pinned_all),
                "--model",
                "Qwen3-8B",
                "--endpoint",
                "http://127.0.0.1:9999",
            ]
        )
        == 1
    )


def test_gpu_lock_file_busy_preflight_and_release_after_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Advisory --gpu-lock-file pauses cleanly when held and unlocks strictly after run_stop()."""
    monkeypatch.setattr(
        "shadow_replay.runner.guard.read_linux_mem_available_bytes",
        lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
    )
    lock_path = tmp_path / "gpu.lock"
    safe_guard = HostSafetyGuard(
        enabled=True,
        now_fn=lambda: dt.datetime(2026, 6, 18, 10, 0, tzinfo=SYNTHETIC_TZ),
        mem_available_fn=lambda: SYNTHETIC_MIN_MEM_BYTES + 4 * 1024**3,
        min_mem_bytes=SYNTHETIC_MIN_MEM_BYTES,
    )
    pinned_path = tmp_path / "commitments" / "pinned.json"
    fake_weights = tmp_path / "model.gguf"
    fake_weights.write_bytes(b"synthetic-weights-bytes")
    w_sha = sha256_hex(fake_weights.read_bytes())
    write_commitments(pinned_path, TICKETS_DIR, weights_by_model={"Qwen3-8B": w_sha})

    def _is_locked_externally(p: Path) -> bool:
        with p.open("a+b") as probe:
            try:
                fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
            return False

    events: list[tuple[str, bool]] = []

    class _LockProbeHooks(ServerLifecycleHooks):
        def run_start(self) -> None:
            events.append(("start", _is_locked_externally(lock_path)))

        def wait_until_ready(self) -> tuple[bool, str]:
            return True, "healthy:200"

        def run_stop(self) -> None:
            events.append(("stop", _is_locked_externally(lock_path)))

    # 1. While another process/descriptor holds LOCK_EX, guard/run/pilot return paused_preflight
    with lock_path.open("a+b") as held:
        fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        busy_cycle = run_guarded_cycle(
            guard=safe_guard,
            hooks=_LockProbeHooks(),
            gpu_lock_path=lock_path,
            runner_fn=lambda _p: pytest.fail("runner_fn must not run while gpu lock is held"),
        )
        assert busy_cycle == {
            "paused_reason": "gpu_busy",
            "server_started": False,
            "server_stopped": False,
            "status": "paused_preflight",
            "summary": None,
        }
        assert events == []

        assert (
            cli_main(
                [
                    "guard",
                    "--run-dir",
                    str(tmp_path / "busy-guard"),
                    "--tickets-dir",
                    str(TICKETS_DIR),
                    "--split",
                    "development",
                    "--model",
                    "Qwen3-8B",
                    "--endpoint",
                    "http://127.0.0.1:9999",
                    "--gpu-lock-file",
                    str(lock_path),
                ]
            )
            == 2
        )
        assert (
            cli_main(
                [
                    "run",
                    "--run-dir",
                    str(tmp_path / "busy-run"),
                    "--tickets-dir",
                    str(TICKETS_DIR),
                    "--split",
                    "development",
                    "--model",
                    "Qwen3-8B",
                    "--endpoint",
                    "http://127.0.0.1:9999",
                    "--gpu-lock-file",
                    str(lock_path),
                ]
            )
            == 2
        )
        busy_pilot_dir = tmp_path / "busy-pilot"
        assert (
            cli_main(
                [
                    "pilot",
                    "--pilot-dir",
                    str(busy_pilot_dir),
                    "--tickets-dir",
                    str(TICKETS_DIR),
                    "--commitments-file",
                    str(pinned_path),
                    "--model",
                    "Qwen3-8B",
                    "--weights-file",
                    str(fake_weights),
                    "--endpoint",
                    "http://127.0.0.1:9999",
                    "--gpu-lock-file",
                    str(lock_path),
                ]
            )
            == 2
        )
        busy_rec = parse_strict_json(
            (busy_pilot_dir / "pilot_receipt.json").read_text(encoding="utf-8")
        )
        assert busy_rec["paused_reason"] == "gpu_busy"
        assert busy_rec["status"] == "paused_preflight"
        assert busy_rec["fit_status"] == "incomplete"
        fcntl.flock(held.fileno(), fcntl.LOCK_UN)

    # 2. When free, lock is held during run_start(), runner_fn(), AND run_stop(), then released!
    class _DummySummary:
        status = "finished"
        paused_reason = None

    def _run_probe(_p: object) -> _DummySummary:
        events.append(("run", _is_locked_externally(lock_path)))
        return _DummySummary()

    ok_cycle = run_guarded_cycle(
        guard=safe_guard,
        hooks=_LockProbeHooks(),
        gpu_lock_path=lock_path,
        runner_fn=_run_probe,
    )
    assert ok_cycle["status"] == "finished"
    assert ok_cycle["server_started"] is True and ok_cycle["server_stopped"] is True
    assert events == [("start", True), ("run", True), ("stop", True)]
    assert _is_locked_externally(lock_path) is False

    # 3. Even when runner_fn raises, lock stays held through run_stop() and is released after!
    events.clear()
    with pytest.raises(RuntimeError, match="boom"):
        run_guarded_cycle(
            guard=safe_guard,
            hooks=_LockProbeHooks(),
            gpu_lock_path=lock_path,
            runner_fn=lambda _p: (_ for _ in ()).throw(RuntimeError("boom")),
        )
    assert events == [("start", True), ("stop", True)]
    assert _is_locked_externally(lock_path) is False
