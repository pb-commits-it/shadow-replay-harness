"""Slice 4 tests: loopback enforcement, write-once bodies, journal chain, pause/resume, retry."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from shadow_replay.canonical import ArtifactError, parse_strict_json, sha256_hex
from shadow_replay.runner.client import (
    LoopbackChatClient,
    LoopbackViolationError,
    validate_loopback_endpoint,
)
from shadow_replay.runner.journal import reconstruct_journal_state, verify_journal
from shadow_replay.runner.records import (
    RunRecordStore,
    WriteOnceViolationError,
    write_exclusive_bytes,
)
from shadow_replay.runner.run import run_model_replay
from shadow_replay.tickets.generator import load_frozen_split

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


class _FakeServerState:
    def __init__(self) -> None:
        self.request_count = 0
        self.fail_on_request_numbers: set[int] = set()
        self.received_bodies: list[bytes] = []


def _sse_tool_call_response(call_id: str, tool_name: str, args_obj: dict[str, Any]) -> bytes:
    args_str = json.dumps(args_obj, separators=(",", ":"))
    mid = max(1, len(args_str) // 2)
    c1 = {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "function": {"arguments": args_str[:mid], "name": tool_name},
                            "id": call_id,
                            "index": 0,
                        }
                    ]
                },
                "finish_reason": None,
                "index": 0,
            }
        ]
    }
    c2 = {
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "function": {"arguments": args_str[mid:]},
                            "index": 0,
                        }
                    ]
                },
                "finish_reason": "tool_calls",
                "index": 0,
            }
        ],
        "usage": {"completion_tokens": 18, "prompt_tokens": 210},
    }
    return (f"data: {json.dumps(c1)}\n\ndata: {json.dumps(c2)}\n\ndata: [DONE]\n\n").encode()


def _start_fake_sse_server(state: _FakeServerState) -> tuple[HTTPServer, threading.Thread, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            state.request_count += 1
            req_num = state.request_count
            state.received_bodies.append(body)

            if req_num in state.fail_on_request_numbers:
                # Truncated SSE stream mid-response -> transient interruption
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"index":0,"delta":{"content":"part"}}]}\n\n')
                self.wfile.flush()
                return

            payload = json.loads(body.decode("utf-8"))
            msgs = payload["messages"]
            has_tool_reply = any(m.get("role") == "tool" for m in msgs)

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if not has_tool_reply:
                wire = _sse_tool_call_response(
                    f"call_{req_num}",
                    "escalate",
                    {"reason": "fake_server_escalate"},
                )
            else:
                wire = b"data: [DONE]\n\n"
            self.wfile.write(wire)
            self.wfile.flush()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{port}"


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://127.0.0.1:8080",
        "http://localhost:8080",
        "http://0.0.0.0:8080",
        "http://192.168.1.10:8080",
        "http://api.openai.com/v1",
        "http://127.0.0.1",
        "http://user:pass@127.0.0.1:8080",
    ],
)
def test_non_loopback_urls_refused_before_opening_socket(bad_url: str) -> None:
    with pytest.raises(LoopbackViolationError):
        validate_loopback_endpoint(bad_url)


def test_http_redirect_refused_on_loopback_server() -> None:
    class RedirectHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            self.send_response(302)
            self.send_header("Location", "http://example.com/v1/chat/completions")
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), RedirectHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = LoopbackChatClient(f"http://127.0.0.1:{port}")
        with pytest.raises(LoopbackViolationError, match="redirect"):
            client.stream_chat_completion(
                model_id="Qwen3-8B",
                messages=[{"role": "user", "content": "ping"}],
                tools=[],
            )
    finally:
        server.shutdown()
        server.server_close()


def test_write_once_bodies_and_exclusive_records(tmp_path: Path) -> None:
    target = tmp_path / "exclusive.json"
    write_exclusive_bytes(target, b'{"ok":true}\n')
    with pytest.raises(WriteOnceViolationError):
        write_exclusive_bytes(target, b'{"ok":false}\n')

    store = RunRecordStore(tmp_path / "run")
    d1 = store.store_body(b"exact-bytes-1")
    d2 = store.store_body(b"exact-bytes-1")
    assert d1 == d2
    assert store.read_body(d1) == b"exact-bytes-1"

    # Corrupting stored body on disk triggers WriteOnceViolationError on read/write
    (store.bodies_dir / d1).write_bytes(b"corrupted")
    with pytest.raises(WriteOnceViolationError):
        store.read_body(d1)
    with pytest.raises(WriteOnceViolationError):
        store.store_body(b"exact-bytes-1")


def test_runner_pause_resume_retry_once_and_journal_tamper_detection(
    tmp_path: Path,
) -> None:
    dev_tickets, _, _manifest = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:4]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    state = _FakeServerState()
    # Force transient SSE truncation on request #2 (ticket 2's first attempt)
    state.fail_on_request_numbers.add(2)
    server, _, endpoint = _start_fake_sse_server(state)
    try:
        run_dir = tmp_path / "run-qwen3-8b"
        calls_seen = 0

        def _pause_after_two() -> str | None:
            nonlocal calls_seen
            calls_seen += 1
            if calls_seen == 3:
                return "manual_boundary_pause"
            return None

        # First invocation: completes ticket 1, retries ticket 2 once and completes it,
        # then pauses cleanly at the boundary before ticket 3!
        summary1 = run_model_replay(
            run_dir=run_dir,
            model_id="Qwen3-8B",
            endpoint_url=endpoint,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
            pause_check=_pause_after_two,
        )
        assert summary1.status == "paused"
        assert summary1.completed_count == 2
        assert summary1.paused_reason == "manual_boundary_pause"

        # Verify retry-once created both attempt-1 (interrupted) and attempt-2 (completed)
        a1 = parse_strict_json(
            (run_dir / "attempts" / "D-0002-attempt-1.json").read_text(encoding="utf-8")
        )
        a2 = parse_strict_json(
            (run_dir / "attempts" / "D-0002-attempt-2.json").read_text(encoding="utf-8")
        )
        assert a1["status"] == "interrupted"
        assert a2["status"] == "completed"

        # Second invocation: resumes from journal and completes tickets 3 and 4
        summary2 = run_model_replay(
            run_dir=run_dir,
            model_id="Qwen3-8B",
            endpoint_url=endpoint,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert summary2.status == "finished"
        assert summary2.completed_count == 4
        assert summary2.failed_final_count == 0

        # Verify every captured request body matches wire bytes stored in bodies/<sha256>
        store = RunRecordStore(run_dir)
        for req_file in sorted((run_dir / "requests").glob("*.json")):
            req_doc = parse_strict_json(req_file.read_text(encoding="utf-8"))
            wire_req = store.read_body(req_doc["request_body_sha256"])
            assert wire_req in state.received_bodies
            # Nanoseconds stored as decimal strings
            assert isinstance(req_doc["started_ns"], str)
            assert req_doc["started_ns"].isdigit()

        j_state = reconstruct_journal_state(run_dir / "journal.jsonl")
        assert j_state.finished is True
        assert j_state.paused_duration_ns >= 0
        assert any(e["event"] == "ticket_retried" for e in j_state.entries)

        # Flipping a single character in journal.jsonl must fail verify_journal
        journal_path = run_dir / "journal.jsonl"
        lines = journal_path.read_text(encoding="utf-8").splitlines()
        tampered_line = lines[1].replace('"attempt_number":1', '"attempt_number":9')
        lines[1] = tampered_line
        journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(ArtifactError, match="Journal tamper"):
            verify_journal(journal_path)
    finally:
        server.shutdown()
        server.server_close()


def test_repeated_interruption_triggers_server_fault_pause(tmp_path: Path) -> None:
    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:2]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    state = _FakeServerState()
    # Both attempt 1 and attempt 2 of ticket 1 fail -> server_fault pause before ticket 2!
    state.fail_on_request_numbers.update({1, 2})
    server, _, endpoint = _start_fake_sse_server(state)
    try:
        summary = run_model_replay(
            run_dir=tmp_path / "fault-run",
            model_id="Qwen3-8B",
            endpoint_url=endpoint,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert summary.status == "server_fault"
        assert summary.completed_count == 0
        assert summary.failed_final_count == 1
        # Ticket 2 was never started because server_fault paused the run
        assert not (tmp_path / "fault-run" / "attempts" / "D-0002-attempt-1.json").exists()
    finally:
        server.shutdown()
        server.server_close()
