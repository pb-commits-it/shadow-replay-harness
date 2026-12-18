"""Write-once content-addressed bodies and durable request/attempt records."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from shadow_replay.canonical import canonical_bytes, sha256_hex


class WriteOnceViolationError(RuntimeError):
    """Raised when an existing record or mismatched body would be overwritten."""


def _fsync_directory(directory: Path) -> None:
    dir_fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def write_exclusive_bytes(path: Path, data: bytes) -> None:
    """Write a brand-new file with O_CREAT | O_EXCL and fsync file + parent directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as exc:
        raise WriteOnceViolationError(f"Write-once record already exists: {path}") from exc
    try:
        view = memoryview(data)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    _fsync_directory(path.parent)


class RunRecordStore:
    """Private write-once run directory manager (bodies/, requests/, attempts/)."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.bodies_dir = run_dir / "bodies"
        self.requests_dir = run_dir / "requests"
        self.attempts_dir = run_dir / "attempts"
        for sub in (self.bodies_dir, self.requests_dir, self.attempts_dir):
            sub.mkdir(parents=True, exist_ok=True)

    def store_body(self, raw_bytes: bytes) -> str:
        """Store raw wire bytes under bodies/<sha256> without ever overwriting."""
        digest = sha256_hex(raw_bytes)
        target = self.bodies_dir / digest
        if target.exists():
            existing = target.read_bytes()
            if existing != raw_bytes:
                raise WriteOnceViolationError(
                    f"Content-addressed body collision/corruption at {target}"
                )
            return digest
        write_exclusive_bytes(target, raw_bytes)
        return digest

    def read_body(self, digest: str) -> bytes:
        target = self.bodies_dir / digest
        data = target.read_bytes()
        if sha256_hex(data) != digest:
            raise WriteOnceViolationError(f"Stored body SHA-256 mismatch for {digest}")
        return data

    def write_chat_request(
        self,
        *,
        request_id: str,
        ticket_id: str,
        attempt_number: int,
        step_index: int,
        model_id: str,
        request_body_sha256: str,
        response_body_sha256: str | None,
        started_ns: str,
        first_chunk_ns: str | None,
        completed_ns: str,
        chunk_offsets_ns: list[str],
        http_status: int | None,
        finish_reason: str | None,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        error: str | None,
    ) -> Path:
        record: dict[str, Any] = {
            "attempt_number": attempt_number,
            "chunk_offsets_ns": chunk_offsets_ns,
            "completed_ns": completed_ns,
            "completion_tokens": completion_tokens,
            "error": error,
            "first_chunk_ns": first_chunk_ns,
            "http_status": http_status,
            "model_id": model_id,
            "prompt_tokens": prompt_tokens,
            "request_body_sha256": request_body_sha256,
            "request_id": request_id,
            "response_body_sha256": response_body_sha256,
            "schema": "chat.request.v1",
            "started_ns": started_ns,
            "step_index": step_index,
            "synthetic": True,
            "ticket_id": ticket_id,
            "finish_reason": finish_reason,
            "version": "1.0.0",
        }
        out_path = self.requests_dir / f"{request_id}.json"
        write_exclusive_bytes(out_path, canonical_bytes(record) + b"\n")
        return out_path

    def write_attempt_record(
        self,
        *,
        ticket_id: str,
        attempt_number: int,
        model_id: str,
        status: str,
        failure_reason: str | None,
        started_ns: str,
        completed_ns: str,
        request_ids: list[str],
        tool_events: list[dict[str, Any]],
        final_assistant_text: str,
    ) -> Path:
        attempt_id = f"{ticket_id}-attempt-{attempt_number}"
        record: dict[str, Any] = {
            "attempt_id": attempt_id,
            "attempt_number": attempt_number,
            "completed_ns": completed_ns,
            "failure_reason": failure_reason,
            "final_assistant_text": final_assistant_text,
            "model_id": model_id,
            "request_ids": request_ids,
            "schema": "replay.attempt.v1",
            "started_ns": started_ns,
            "status": status,
            "synthetic": True,
            "ticket_id": ticket_id,
            "tool_events": tool_events,
            "version": "1.0.0",
        }
        out_path = self.attempts_dir / f"{attempt_id}.json"
        write_exclusive_bytes(out_path, canonical_bytes(record) + b"\n")
        return out_path
