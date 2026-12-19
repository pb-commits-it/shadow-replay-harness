"""Slice 4 tests: loopback SSE client, content-addressed records, journal chain, faults, resume."""

from __future__ import annotations

import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from shadow_replay.canonical import ArtifactError, parse_strict_json, sha256_hex
from shadow_replay.cli import main as cli_main
from shadow_replay.runner.client import (
    LoopbackChatClient,
    LoopbackViolationError,
    ServerFaultError,
    validate_loopback_endpoint,
)
from shadow_replay.runner.journal import (
    ReplayJournal,
    reconstruct_journal_state,
    verify_journal,
    verify_store_against_journal,
)
from shadow_replay.runner.records import (
    RecordIntegrityError,
    RunRecordStore,
    WriteOnceViolationError,
    write_exclusive_bytes,
)
from shadow_replay.runner.run import run_model_replay
from shadow_replay.tickets.generator import load_frozen_split

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


def _make_sse_bytes(tool_name: str, args_dict: dict[str, Any]) -> bytes:
    raw_args = json.dumps(args_dict, sort_keys=True)
    mid = max(1, len(raw_args) // 2)
    c1 = {
        "choices": [
            {
                "delta": {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "function": {"arguments": raw_args[:mid], "name": tool_name},
                            "id": "call_0",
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
        "choices": [
            {
                "delta": {
                    "tool_calls": [
                        {
                            "function": {"arguments": raw_args[mid:]},
                            "index": 0,
                        }
                    ]
                },
                "finish_reason": "tool_calls",
                "index": 0,
            }
        ],
        "usage": {"completion_tokens": 18, "prompt_tokens": 240},
    }
    lines = [
        b": keepalive\n\n",
        f"data: {json.dumps(c1)}\n\n".encode(),
        f"data: {json.dumps(c2)}\n\n".encode(),
        b"data: [DONE]\n\n",
        b": trailing-comment-after-done\n\n",
    ]
    return b"".join(lines)


class _ChunkedHTTP11Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "escalate"
    fail_post_count = 0
    post_counter = 0

    def do_POST(self) -> None:
        type(self).post_counter += 1
        length = int(self.headers.get("Content-Length", "0"))
        _ = json.loads(self.rfile.read(length).decode("utf-8"))

        if type(self).mode == "redirect":
            self.send_response(302)
            self.send_header("Location", "http://evil.example/v1/chat/completions")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if type(self).mode == "http_400":
            err = b'{"error":"context_length_exceeded"}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return

        if type(self).mode == "bad_sse_shape":
            payload = b'data: {"choices": ["not_an_object"]}\n\ndata: [DONE]\n\n'
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return

        if type(self).fail_post_count > 0:
            type(self).fail_post_count -= 1
            err = b"model server warming up"
            self.send_response(503)
            self.send_header("Content-Length", str(len(err)))
            self.end_headers()
            self.wfile.write(err)
            return

        sse_body = _make_sse_bytes("escalate", {"reason": "test_handoff"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        # Deliberately split mid-JSON across small HTTP chunks (M2b)!
        step = 19
        for i in range(0, len(sse_body), step):
            piece = sse_body[i : i + step]
            self.wfile.write(f"{len(piece):x}\r\n".encode())
            self.wfile.write(piece + b"\r\n")
        self.wfile.write(b"0\r\n\r\n")

    def log_message(self, format: str, *args: object) -> None:
        return


def test_loopback_validation_rejects_ssrf_queries_fragments_and_bad_paths() -> None:
    assert validate_loopback_endpoint("http://127.0.0.1:8080") == ("127.0.0.1", 8080, "")
    assert validate_loopback_endpoint("http://127.0.0.1:8080/api/v0/") == (
        "127.0.0.1",
        8080,
        "/api/v0",
    )

    bad_urls = [
        "https://127.0.0.1:8080",
        "http://localhost:8080",
        "http://[::1]:8080",
        "http://0.0.0.0:8080",
        "http://127.1:8080",
        "http://2130706433:8080",
        "http://127.0.0.1.nip.io:8080",
        "http://user:pass@127.0.0.1:8080",
        "http://127.0.0.1:8080@evil.example",
        "http://127.0.0.1:+8080",
        "http://127.0.0.1",
        "http://127.0.0.1:8080?x=1",
        "http://127.0.0.1:8080#frag",
        "http://127.0.0.1:8080//evil.com",
        "http://127.0.0.1:8080/a b",
        "http://127.0.0.1:8080/a%0d%0aX-Inj:1",
    ]
    for bad in bad_urls:
        with pytest.raises(LoopbackViolationError):
            validate_loopback_endpoint(bad)


def test_chunked_sse_exact_bytes_proxy_immunity_redirect_4xx_and_bad_sse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(var, "http://203.0.113.1:9")

    _ChunkedHTTP11Handler.mode = "escalate"
    _ChunkedHTTP11Handler.fail_post_count = 0
    server = HTTPServer(("127.0.0.1", 0), _ChunkedHTTP11Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        client = LoopbackChatClient(url)
        expected_wire = _make_sse_bytes("escalate", {"reason": "test_handoff"})

        res = client.stream_chat_completion(
            model_id="Qwen3-8B",
            messages=[{"content": "hi", "role": "user"}],
            tools=[],
            disable_thinking=True,
        )
        # M2: exact decoded SSE stream preserved (including trailing comment after [DONE])
        assert res.response_bytes == expected_wire
        req_doc = parse_strict_json(res.request_bytes.decode("utf-8"))
        assert req_doc["seed"] == 0
        assert req_doc["temperature"] == 0
        assert req_doc["chat_template_kwargs"] == {"enable_thinking": False}
        assert len(res.tool_calls) == 1
        assert res.tool_calls[0].name == "escalate"
        assert res.tool_calls[0].parsed_arguments == {"reason": "test_handoff"}
        assert res.prompt_tokens == 240
        assert res.completion_tokens == 18

        _ChunkedHTTP11Handler.mode = "redirect"
        with pytest.raises(LoopbackViolationError, match="redirect"):
            client.stream_chat_completion(model_id="Qwen3-8B", messages=[], tools=[])

        _ChunkedHTTP11Handler.mode = "http_400"
        r400 = client.stream_chat_completion(model_id="Qwen3-8B", messages=[], tools=[])
        assert r400.protocol_error == "http_400"

        _ChunkedHTTP11Handler.mode = "bad_sse_shape"
        with pytest.raises(ServerFaultError, match="choices"):
            client.stream_chat_completion(model_id="Qwen3-8B", messages=[], tools=[])
    finally:
        server.shutdown()
        server.server_close()


def test_content_addressed_records_and_journal_tamper_detection(tmp_path: Path) -> None:
    p = tmp_path / "once.bin"
    write_exclusive_bytes(p, b"abc")
    assert stat.S_IMODE(p.stat().st_mode) == 0o444
    with pytest.raises(WriteOnceViolationError):
        write_exclusive_bytes(p, b"abc")

    store = RunRecordStore(tmp_path / "store")
    d1 = store.store_body(b"payload-1")
    assert store.store_body(b"payload-1") == d1
    assert store.read_body(d1) == b"payload-1"

    req_sha, req_path = store.write_chat_request(
        request_id="req-1",
        ticket_id="D-0001",
        attempt_number=1,
        step_index=1,
        model_id="Qwen3-8B",
        request_body_sha256=d1,
        response_body_sha256=None,
        started_ns="100",
        first_chunk_ns=None,
        completed_ns="200",
        chunk_offsets_ns=[],
        http_status=200,
        finish_reason="stop",
        prompt_tokens=10,
        completion_tokens=5,
        error=None,
    )
    assert req_path.name == f"{req_sha}.json"
    # Idempotent rewrite of identical canonical record
    req_sha2, _ = store.write_chat_request(
        request_id="req-1",
        ticket_id="D-0001",
        attempt_number=1,
        step_index=1,
        model_id="Qwen3-8B",
        request_body_sha256=d1,
        response_body_sha256=None,
        started_ns="100",
        first_chunk_ns=None,
        completed_ns="200",
        chunk_offsets_ns=[],
        http_status=200,
        finish_reason="stop",
        prompt_tokens=10,
        completion_tokens=5,
        error=None,
    )
    assert req_sha2 == req_sha

    # Editing an attempt record on disk is caught immediately (M4)
    att_sha, att_path = store.write_attempt_record(
        ticket_id="D-0001",
        attempt_number=1,
        model_id="Qwen3-8B",
        status="completed",
        failure_reason=None,
        started_ns="100",
        completed_ns="200",
        request_ids=["req-1"],
        request_sha256s=[req_sha],
        tool_events=[],
        final_assistant_text="done",
    )
    jpath = tmp_path / "store" / "journal.jsonl"
    j = ReplayJournal(jpath)
    j.append("run_opened", {"run_meta_sha256": "a" * 64})
    j.append("ticket_started", {"attempt_number": 1, "ticket_id": "D-0001"})
    j.append(
        "ticket_recorded",
        {
            "attempt_id": "D-0001-attempt-1",
            "attempt_sha256": att_sha,
            "failure_reason": None,
            "request_sha256s": [req_sha],
            "status": "completed",
            "ticket_id": "D-0001",
        },
    )
    state = reconstruct_journal_state(jpath)
    assert verify_store_against_journal(store, state) == {}

    # 1. Trailing truncation caught by journal.head AND by unreferenced on-disk attempt (S1)
    lines = jpath.read_bytes().splitlines(keepends=True)
    jpath_trunc = tmp_path / "trunc" / "journal.jsonl"
    jpath_trunc.parent.mkdir()
    jpath_trunc.write_bytes(b"".join(lines[:-1]))
    (tmp_path / "trunc" / "journal.head").write_bytes(
        (tmp_path / "store" / "journal.head").read_bytes()
    )
    with pytest.raises(ArtifactError, match="truncation"):
        verify_journal(jpath_trunc)

    # S8: Deleting journal.head is caught immediately!
    (tmp_path / "trunc" / "journal.head").unlink()
    with pytest.raises(ArtifactError, match=r"Missing journal\.head"):
        reconstruct_journal_state(jpath_trunc)

    # Forged journal.head matching truncated journal is still caught by unreferenced attempt check!
    line1_obj = parse_strict_json(lines[1].decode("utf-8"))
    (tmp_path / "trunc" / "journal.head").write_text(
        json.dumps({"entry_sha256": line1_obj["entry_sha256"], "seq": 1}) + "\n",
        encoding="utf-8",
    )
    trunc_state = reconstruct_journal_state(jpath_trunc)
    with pytest.raises(ArtifactError, match="Unreferenced attempt record"):
        verify_store_against_journal(store, trunc_state)

    # 2. Non-canonical whitespace / missing trailing newline caught by verify_journal (N3)
    jpath_ws = tmp_path / "ws" / "journal.jsonl"
    jpath_ws.parent.mkdir()
    jpath_ws.write_bytes(b" " + lines[0])
    with pytest.raises(ArtifactError, match="Non-canonical"):
        verify_journal(jpath_ws)

    jpath_nonl = tmp_path / "nonl" / "journal.jsonl"
    jpath_nonl.parent.mkdir()
    jpath_nonl.write_bytes(lines[0].rstrip(b"\n"))
    with pytest.raises(ArtifactError, match="trailing newline"):
        verify_journal(jpath_nonl)

    # 3. Edited attempt file caught immediately (M4)
    os.chmod(att_path, 0o644)
    edited = parse_strict_json(att_path.read_text(encoding="utf-8"))
    edited["status"] = "missed"
    att_path.write_text(json.dumps(edited, sort_keys=True) + "\n", encoding="utf-8")
    with pytest.raises(RecordIntegrityError, match="SHA-256 mismatch"):
        verify_store_against_journal(store, state)


def test_server_fault_never_burns_tickets_across_restarts_and_resume_checks_identity(
    tmp_path: Path,
) -> None:
    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:4]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    _ChunkedHTTP11Handler.mode = "escalate"
    _ChunkedHTTP11Handler.fail_post_count = 0
    server = HTTPServer(("127.0.0.1", 0), _ChunkedHTTP11Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        run_dir = tmp_path / "run-faults"

        # M1 (G2): Server fails with 503 across 3 consecutive restarts -> 0 tickets burned!
        for _ in range(3):
            _ChunkedHTTP11Handler.fail_post_count = 1
            s_fault = run_model_replay(
                run_dir=run_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
            assert s_fault.status == "server_fault"
            assert s_fault.completed_count == 0
            assert s_fault.failed_final_count == 0

        # M3 (G4): Resuming Qwen3-8B directory as Mistral-Nemo or wrong budget fails closed!
        with pytest.raises(ArtifactError, match="identity mismatch"):
            run_model_replay(
                run_dir=run_dir,
                model_id="Mistral-Nemo-Instruct-2407",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
        with pytest.raises(ArtifactError, match="identity mismatch"):
            run_model_replay(
                run_dir=run_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
                step_budget=3,
            )

        # Pause after 2 completed tickets, then resume to completion: all 4 tickets complete!
        _ChunkedHTTP11Handler.fail_post_count = 0
        seen = 0

        def _pause_after_two() -> str | None:
            nonlocal seen
            seen += 1
            return "operator_pause" if seen > 2 else None

        s_paused = run_model_replay(
            run_dir=run_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
            pause_check=_pause_after_two,
        )
        assert s_paused.status == "paused"
        assert s_paused.completed_count == 2
        assert s_paused.failed_final_count == 0

        s_done = run_model_replay(
            run_dir=run_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert s_done.status == "finished"
        assert s_done.completed_count == 4
        assert s_done.failed_final_count == 0
    finally:
        server.shutdown()
        server.server_close()


def test_two_hard_stops_record_not_run_attempt_with_reason_and_cli_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:2]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    class _HardStopSignal(BaseException):
        pass

    run_dir = tmp_path / "run-hardstop"
    store = RunRecordStore(run_dir)

    # Simulate two hard stops (killed after ticket_started + 1 partial request) on D-0001
    def _crash_inside_client(*args: object, **kwargs: object) -> Any:
        b_sha = store.store_body(b'{"partial":true}')
        store.write_chat_request(
            request_id=f"D-0001-crash-{len(list(store.requests_dir.glob('*.json'))) + 1}",
            ticket_id="D-0001",
            attempt_number=len(list(store.requests_dir.glob("*.json"))) + 1,
            step_index=1,
            model_id="Qwen3-8B",
            request_body_sha256=b_sha,
            response_body_sha256=None,
            started_ns="10",
            first_chunk_ns=None,
            completed_ns="20",
            chunk_offsets_ns=[],
            http_status=None,
            finish_reason=None,
            prompt_tokens=None,
            completion_tokens=None,
            error="killed_mid_flight",
        )
        raise _HardStopSignal("simulated SIGKILL")

    monkeypatch.setattr(LoopbackChatClient, "stream_chat_completion", _crash_inside_client)
    for _ in range(2):
        with pytest.raises(_HardStopSignal):
            run_model_replay(
                run_dir=run_dir,
                model_id="Qwen3-8B",
                endpoint_url="http://127.0.0.1:9999",
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )

    monkeypatch.undo()
    _ChunkedHTTP11Handler.mode = "escalate"
    _ChunkedHTTP11Handler.fail_post_count = 0
    server = HTTPServer(("127.0.0.1", 0), _ChunkedHTTP11Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(
            "shadow_replay.runner.guard.read_linux_mem_available_bytes",
            lambda: 24 * 1024**3,
        )
        url = f"http://127.0.0.1:{server.server_address[1]}"
        # 3rd start closes 2nd hard stop on D-0001 as status="not_run" and completes D-0002!
        rc = cli_main(
            [
                "run",
                "--split",
                "development",
                "--run-dir",
                str(run_dir),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--model",
                "Qwen3-8B",
                "--endpoint",
                url,
                "--no-backup-guard",
            ]
        )
        # cli_main with 100 tickets against a 2-ticket run_meta.json fails closed (exit 1)!
        assert rc == 1

        summary = run_model_replay(
            run_dir=run_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert summary.status == "finished"
        assert summary.completed_count == 1
        assert summary.failed_final_count == 1

        state = reconstruct_journal_state(run_dir / "journal.jsonl")
        assert "D-0001" in state.not_run_tickets
        nr_sha = state.not_run_tickets["D-0001"]
        nr_doc = store.read_attempt_record(nr_sha)
        assert nr_doc["status"] == "not_run"
        assert nr_doc["failure_reason"] == "hard_stop_retry_exhausted"
        assert len(nr_doc["request_sha256s"]) == 1

        # S6: CLI exit code 3 on connection-refused server_fault
        unused_port_dir = tmp_path / "cli-fault"
        rc_fault = cli_main(
            [
                "run",
                "--split",
                "development",
                "--run-dir",
                str(unused_port_dir),
                "--tickets-dir",
                str(TICKETS_DIR),
                "--model",
                "Qwen3-8B",
                "--endpoint",
                "http://127.0.0.1:9",
                "--no-backup-guard",
            ]
        )
        assert rc_fault == 3
    finally:
        server.shutdown()
        server.server_close()


def test_crash_windows_k1_to_k5_recover_cleanly_on_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M6 regression suite: kills in K1-K5 commit windows must resume cleanly without bricking."""
    import shadow_replay.runner.journal as journal_mod

    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    subset = dev_tickets[:3]
    manifest_sha = sha256_hex((TICKETS_DIR / "manifest.json").read_bytes())

    class _KillPoint(BaseException):
        pass

    _ChunkedHTTP11Handler.mode = "escalate"
    _ChunkedHTTP11Handler.fail_post_count = 0
    server = HTTPServer(("127.0.0.1", 0), _ChunkedHTTP11Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"

        # K1: Kill after ticket_recorded[D-0001] line fsync, before journal.head replace!
        k1_dir = tmp_path / "k1"
        real_write_anchor = journal_mod._write_head_anchor
        k1_calls = 0

        def _kill_before_anchor(jpath: Path, *, seq: int, entry_sha256: str) -> None:
            nonlocal k1_calls
            k1_calls += 1
            if seq == 3:  # seq 0=run_opened, 1=model_started, 2=ticket_started, 3=ticket_recorded
                raise _KillPoint("K1: killed before journal.head replace")
            real_write_anchor(jpath, seq=seq, entry_sha256=entry_sha256)

        monkeypatch.setattr(journal_mod, "_write_head_anchor", _kill_before_anchor)
        with pytest.raises(_KillPoint):
            run_model_replay(
                run_dir=k1_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
        monkeypatch.setattr(journal_mod, "_write_head_anchor", real_write_anchor)
        s_k1 = run_model_replay(
            run_dir=k1_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert s_k1.status == "finished" and s_k1.completed_count == 3

        # K2: Kill after attempt record is written on disk, before ticket_recorded is journaled!
        k2_dir = tmp_path / "k2"
        real_append = ReplayJournal.append

        def _kill_before_ticket_recorded(
            self: ReplayJournal, event: str, payload: dict[str, Any], **kw: Any
        ) -> dict[str, Any]:
            if event == "ticket_recorded":
                raise _KillPoint("K2: killed before ticket_recorded append")
            return real_append(self, event, payload, **kw)

        monkeypatch.setattr(ReplayJournal, "append", _kill_before_ticket_recorded)
        with pytest.raises(_KillPoint):
            run_model_replay(
                run_dir=k2_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
        monkeypatch.setattr(ReplayJournal, "append", real_append)
        s_k2 = run_model_replay(
            run_dir=k2_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert s_k2.status == "finished" and s_k2.completed_count == 3

        # K3: Leftover partial .tmp files in bodies/ and requests/ swept cleanly at startup!
        k3_dir = tmp_path / "k3"
        (k3_dir / "bodies").mkdir(parents=True)
        (k3_dir / "bodies" / ".dead.12345.tmp").write_bytes(b"")
        s_k3 = run_model_replay(
            run_dir=k3_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert s_k3.status == "finished" and s_k3.completed_count == 3
        assert list((k3_dir / "bodies").glob(".*.tmp")) == []

        # K4 & K5: Two hard stops + kill during K5 (after interrupted attempt written, before
        # ticket_interrupted) and K4 (after 2nd ticket_interrupted, before not_run record)!
        k45_dir = tmp_path / "k45"

        def _hard_stop_client(*a: object, **kw: object) -> Any:
            raise _KillPoint("hard stop inside client")

        monkeypatch.setattr(LoopbackChatClient, "stream_chat_completion", _hard_stop_client)
        with pytest.raises(_KillPoint):
            run_model_replay(
                run_dir=k45_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )

        # K5: On restart 1, kill right before ticket_interrupted[hard_stop] is appended!
        def _kill_before_interrupted(
            self: ReplayJournal, event: str, payload: dict[str, Any], **kw: Any
        ) -> dict[str, Any]:
            if event == "ticket_interrupted":
                raise _KillPoint("K5: killed before ticket_interrupted append")
            return real_append(self, event, payload, **kw)

        monkeypatch.setattr(ReplayJournal, "append", _kill_before_interrupted)
        with pytest.raises(_KillPoint):
            run_model_replay(
                run_dir=k45_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
        monkeypatch.setattr(ReplayJournal, "append", real_append)

        # Restart 2 recovers K5, starts retry #2 on D-0001, and hits hard stop #2 inside client!
        with pytest.raises(_KillPoint):
            run_model_replay(
                run_dir=k45_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
        monkeypatch.undo()

        # K4: On restart 3, kill right after 2nd ticket_interrupted[hard_stop], before not_run!
        interrupted_seen = 0

        def _kill_before_not_run(
            self: ReplayJournal, event: str, payload: dict[str, Any], **kw: Any
        ) -> dict[str, Any]:
            nonlocal interrupted_seen
            res = real_append(self, event, payload, **kw)
            if event == "ticket_interrupted" and payload.get("kind") == "hard_stop":
                interrupted_seen += 1
                raise _KillPoint("K4: killed after 2nd hard_stop before not_run record")
            return res

        monkeypatch.setattr(ReplayJournal, "append", _kill_before_not_run)
        with pytest.raises(_KillPoint):
            run_model_replay(
                run_dir=k45_dir,
                model_id="Qwen3-8B",
                endpoint_url=url,
                tickets=subset,
                dataset_manifest_sha256=manifest_sha,
            )
        monkeypatch.setattr(ReplayJournal, "append", real_append)

        # Final restart MUST NOT start attempt #3 on D-0001: D-0001 is not_run, D-0002..3 finish!
        s_k45 = run_model_replay(
            run_dir=k45_dir,
            model_id="Qwen3-8B",
            endpoint_url=url,
            tickets=subset,
            dataset_manifest_sha256=manifest_sha,
        )
        assert s_k45.status == "finished"
        assert s_k45.completed_count == 2
        assert s_k45.failed_final_count == 1
        final_state = reconstruct_journal_state(k45_dir / "journal.jsonl")
        assert "D-0001" in final_state.not_run_tickets
    finally:
        server.shutdown()
        server.server_close()
