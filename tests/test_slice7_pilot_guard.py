"""Slice 7 tests: host safety guards, pre-registration enforcement, and 10-ticket dev pilot."""

from __future__ import annotations

import datetime as dt
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from shadow_replay.canonical import ArtifactError, canonical_bytes, parse_strict_json, sha256_hex
from shadow_replay.cli import main as cli_main
from shadow_replay.commitments import verify_commitments, write_commitments
from shadow_replay.pilot import (
    run_development_pilot,
    run_dryrun_pilot_suite,
    select_longest_development_tickets,
)
from shadow_replay.runner.client import LoopbackViolationError
from shadow_replay.runner.guard import (
    BACKUP_TZ,
    MIN_MEM_AVAILABLE_BYTES,
    HostSafetyGuard,
    ServerLifecycleHooks,
    check_loopback_server_health,
    is_in_backup_window,
    read_linux_mem_available_bytes,
    run_guarded_cycle,
)
from shadow_replay.runner.run import run_model_replay
from shadow_replay.tickets.generator import load_frozen_split

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


class _TwoStepPilotHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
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


def test_backup_window_margin_ram_floor_meminfo_and_handback_guards(tmp_path: Path) -> None:
    # 02:44 CST -> outside when margin=0; inside when measured_max_ticket_seconds=60s (>= 02:45)!
    assert not is_in_backup_window(dt.datetime(2026, 12, 18, 2, 44, tzinfo=BACKUP_TZ))
    assert is_in_backup_window(
        dt.datetime(2026, 12, 18, 2, 44, tzinfo=BACKUP_TZ),
        measured_max_ticket_seconds=60.0,
    )
    assert not is_in_backup_window(
        dt.datetime(2026, 12, 18, 2, 43, tzinfo=BACKUP_TZ),
        measured_max_ticket_seconds=60.0,
    )
    assert is_in_backup_window(dt.datetime(2026, 12, 18, 2, 45, tzinfo=BACKUP_TZ))
    assert is_in_backup_window(dt.datetime(2026, 12, 18, 5, 19, tzinfo=BACKUP_TZ))
    assert not is_in_backup_window(dt.datetime(2026, 12, 18, 5, 20, tzinfo=BACKUP_TZ))
    # Cross-midnight margin check (23:55 + 3h >= next day's 02:45)
    assert is_in_backup_window(
        dt.datetime(2026, 12, 18, 23, 55, tzinfo=BACKUP_TZ),
        measured_max_ticket_seconds=3 * 3600.0,
    )

    # Synthetic /proc/meminfo parser check
    fake_meminfo = tmp_path / "meminfo"
    fake_meminfo.write_text("MemTotal:       65536000 kB\nMemAvailable:   24000000 kB\n")
    assert read_linux_mem_available_bytes(fake_meminfo) == 24_000_000 * 1024

    def safe_time() -> dt.datetime:
        return dt.datetime(2026, 12, 18, 12, 0, tzinfo=BACKUP_TZ)

    def near_backup_time() -> dt.datetime:
        return dt.datetime(2026, 12, 18, 2, 44, 15, tzinfo=BACKUP_TZ)

    low_mem_guard = HostSafetyGuard(
        now_fn=safe_time,
        mem_available_fn=lambda: MIN_MEM_AVAILABLE_BYTES - 1,
    )
    assert low_mem_guard.check_boundary() == "low_memory"

    margin_guard = HostSafetyGuard(
        now_fn=near_backup_time,
        mem_available_fn=lambda: MIN_MEM_AVAILABLE_BYTES + 1024,
        measured_max_ticket_seconds=60.0,
    )
    assert margin_guard.check_boundary() == "backup_window"

    hb_file = tmp_path / "pause-gpu.signal"
    hb_guard = HostSafetyGuard(
        now_fn=safe_time,
        mem_available_fn=lambda: MIN_MEM_AVAILABLE_BYTES + 1024,
        handback_signal_path=hb_file,
    )
    assert hb_guard.check_boundary() is None
    hb_file.write_text("reclaim\n", encoding="utf-8")
    assert hb_guard.check_boundary() == "card_handback"
    assert (
        cli_main(
            [
                "guard",
                "--run-dir",
                str(tmp_path / "preflight-pause"),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--split",
                "development",
                "--model",
                "Qwen3-8B",
                "--endpoint",
                "http://127.0.0.1:9999",
                "--handback-file",
                str(hb_file),
                "--no-backup-guard",
            ]
        )
        == 2
    )


def test_mid_run_low_memory_pause_stops_server_and_resumes_cleanly(tmp_path: Path) -> None:
    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:2]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    server = ThreadingHTTPServer(("127.0.0.1", 0), _TwoStepPilotHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        base_url = f"http://127.0.0.1:{port}"
        lifecycle_log = tmp_path / "lifecycle.log"
        log_str = str(lifecycle_log)
        hooks = ServerLifecycleHooks(
            health_url=f"{base_url}/health",
            start_argv=(
                sys.executable,
                "-c",
                f"from pathlib import Path; Path({log_str!r}).open('a').write('start\\n')",
            ),
            stop_argv=(
                sys.executable,
                "-c",
                f"from pathlib import Path; Path({log_str!r}).open('a').write('stop\\n')",
            ),
        )

        # Drop MemAvailable below 20 GiB right after ticket 1 starts (between step 1 and step 2)
        mem_calls = 0

        def _dropping_mem() -> int:
            nonlocal mem_calls
            mem_calls += 1
            if mem_calls >= 3:
                return MIN_MEM_AVAILABLE_BYTES - 4096
            return MIN_MEM_AVAILABLE_BYTES + 4 * 1024**3

        guard1 = HostSafetyGuard(
            now_fn=lambda: dt.datetime(2026, 12, 18, 12, 0, tzinfo=BACKUP_TZ),
            mem_available_fn=_dropping_mem,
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
        assert lifecycle_log.read_text().splitlines() == ["start", "stop"]

        # Resume once memory recovers: starts server, checks health, finishes both, stops server
        guard2 = HostSafetyGuard(
            now_fn=lambda: dt.datetime(2026, 12, 18, 12, 10, tzinfo=BACKUP_TZ),
            mem_available_fn=lambda: MIN_MEM_AVAILABLE_BYTES + 4 * 1024**3,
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
        assert lifecycle_log.read_text().splitlines() == ["start", "stop", "start", "stop"]
    finally:
        server.shutdown()
        server.server_close()


def test_health_check_rejects_non_loopback() -> None:
    with pytest.raises(LoopbackViolationError, match=r"127\.0\.0\.1"):
        check_loopback_server_health("http://localhost:8080/health")
    with pytest.raises(LoopbackViolationError, match=r"127\.0\.0\.1"):
        check_loopback_server_health("https://example.com/health")


def test_preregistration_commitments_enforced_on_held_out_runs(tmp_path: Path) -> None:
    out_file = tmp_path / "commitments" / "pre-replay.json"
    doc = write_commitments(out_file, TICKETS_DIR)
    assert doc["schema"] == "support.commitments.v1"
    assert len(doc["method_sha256"]) == 64
    assert len(doc["pilot_rule_sha256"]) == 64
    assert len(doc["models"]) == 3
    assert verify_commitments(out_file, TICKETS_DIR) == doc

    # Held-out run MUST refuse to start if commitments are missing or tampered
    held_tickets, _, _ = load_frozen_split(TICKETS_DIR, "held-out")
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    with pytest.raises(ArtifactError, match="commitments"):
        run_model_replay(
            run_dir=tmp_path / "refused-no-arg",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
        )

    missing_path = tmp_path / "missing-commitments.json"
    assert (
        cli_main(
            [
                "run",
                "--split",
                "held-out",
                "--run-dir",
                str(tmp_path / "refused-missing"),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--commitments-file",
                str(missing_path),
                "--model",
                "Qwen3-8B",
                "--endpoint",
                "http://127.0.0.1:9999",
                "--no-backup-guard",
            ]
        )
        != 0
    )

    # Tamper method_sha256 in commitments -> held-out run refuses to start
    tampered = parse_strict_json(out_file.read_text(encoding="utf-8"))
    tampered["step_budget"] = 99
    tampered_path = tmp_path / "tampered-commitments.json"
    tampered_path.write_bytes(canonical_bytes(tampered) + b"\n")
    with pytest.raises(ArtifactError, match="commitments"):
        run_model_replay(
            run_dir=tmp_path / "refused-tampered",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            commitments_path=tampered_path,
            tickets_dir=TICKETS_DIR,
        )

    # Overriding max_tokens or seed against valid commitments fails closed
    with pytest.raises(ArtifactError, match="max_tokens"):
        run_model_replay(
            run_dir=tmp_path / "refused-max-tokens",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            max_tokens=512,
            commitments_path=out_file,
            tickets_dir=TICKETS_DIR,
        )
    with pytest.raises(ArtifactError, match="seed"):
        run_model_replay(
            run_dir=tmp_path / "refused-seed",
            model_id="Qwen3-8B",
            endpoint_url="http://127.0.0.1:9999",
            tickets=held_tickets[:1],
            dataset_manifest_sha256=manifest_sha,
            seed=7,
            commitments_path=out_file,
            tickets_dir=TICKETS_DIR,
        )


def test_dryrun_pilot_suite_and_unfit_model_recorded_as_not_run(tmp_path: Path) -> None:
    selected = select_longest_development_tickets(TICKETS_DIR, count=10)
    assert len(selected) == 10
    assert all(t["split"] == "development" for t in selected)
    assert all(str(t["ticket_id"]).startswith("D-") for t in selected)
    lengths = [len(str(t["agent_input"]["message"])) for t in selected]
    assert lengths == sorted(lengths, reverse=True)

    commitments_path = tmp_path / "commitments" / "pre-replay.json"
    write_commitments(commitments_path, TICKETS_DIR)

    # 1. Clean 3-model dry-run pilot via CLI (zero GPU)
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
                str(commitments_path),
            ]
        )
        == 0
    )
    suite = parse_strict_json(
        (clean_pilot_dir / "pilot_suite_receipt.json").read_text(encoding="utf-8")
    )
    assert suite["dry_run"] is True
    assert suite["gpu_used"] is False
    assert len(suite["models"]) == 3
    assert all(m["fit_status"] == "fits" and m["completed_count"] == 10 for m in suite["models"])

    # 2. Simulated OOM on Qwen3-14B -> fit_status="not_run" with explicit reason, never dropped!
    oom_suite = run_dryrun_pilot_suite(
        pilot_root=tmp_path / "pilot-oom",
        tickets_dir=TICKETS_DIR,
        commitments_path=commitments_path,
        simulate_unfit_reasons={
            "Qwen3-14B": "CUDA out of memory allocating 8192-token KV cache on 12 GB card"
        },
    )
    by_model = {m["model_id"]: m for m in oom_suite["models"]}
    assert set(by_model) == {"Qwen3-8B", "Mistral-Nemo-Instruct-2407", "Qwen3-14B"}
    assert by_model["Qwen3-8B"]["fit_status"] == "fits"
    assert by_model["Mistral-Nemo-Instruct-2407"]["fit_status"] == "fits"
    assert by_model["Qwen3-14B"]["fit_status"] == "not_run"
    assert "out of memory" in str(by_model["Qwen3-14B"]["not_run_reason"]).lower()

    # Single-model pilot against live loopback server
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TwoStepPilotHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        ok, detail = check_loopback_server_health(f"http://127.0.0.1:{port}/health")
        assert ok and detail == "healthy:200"

        safe_guard = HostSafetyGuard(
            now_fn=lambda: dt.datetime(2026, 12, 18, 13, 0, tzinfo=BACKUP_TZ),
            mem_available_fn=lambda: MIN_MEM_AVAILABLE_BYTES + 4 * 1024**3,
        )
        receipt = run_development_pilot(
            pilot_dir=tmp_path / "pilot-single",
            tickets_dir=TICKETS_DIR,
            model_id="Qwen3-8B",
            endpoint_url=f"http://127.0.0.1:{port}",
            commitments_path=commitments_path,
            guard=safe_guard,
        )
        assert receipt["finished"] is True
        assert receipt["fit_status"] == "fits"
        assert receipt["completed_count"] == 10
        assert receipt["split"] == "development"
    finally:
        server.shutdown()
        server.server_close()
