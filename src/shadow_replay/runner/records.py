"""Write-once content-addressed bodies and canonical JSON records (requests/, attempts/)."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from shadow_replay.canonical import canonical_bytes, parse_strict_json, sha256_hex

_HEX64_RE = re.compile(r"\A[0-9a-f]{64}\Z")


class WriteOnceViolationError(RuntimeError):
    """Raised when an existing write-once file would be overwritten or disagrees with its digest."""


class RecordIntegrityError(WriteOnceViolationError):
    """Raised when a stored body or JSON record fails SHA-256 or canonical-byte verification."""


def _fsync_directory(directory: Path) -> None:
    dir_fd = os.open(str(directory), os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def write_exclusive_bytes(path: Path, data: bytes, *, mode: int = 0o444) -> None:
    """Write a brand-new file with O_CREAT | O_EXCL (read-only 0o444) and fsync file + parent."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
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


def _store_content_addressed_bytes(
    directory: Path, raw_bytes: bytes, *, suffix: str = ""
) -> tuple[str, Path]:
    """Store bytes at <directory>/<sha256><suffix>; idempotent if identical, error if divergent."""
    digest = sha256_hex(raw_bytes)
    target = directory / f"{digest}{suffix}"
    if target.exists():
        existing = target.read_bytes()
        if existing != raw_bytes:
            raise RecordIntegrityError(
                f"Content-addressed record collision or corruption at {target}"
            )
        return digest, target
    write_exclusive_bytes(target, raw_bytes, mode=0o444)
    return digest, target


class RunRecordStore:
    """Private content-addressed write-once run directory manager."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.bodies_dir = run_dir / "bodies"
        self.requests_dir = run_dir / "requests"
        self.attempts_dir = run_dir / "attempts"
        for sub in (self.bodies_dir, self.requests_dir, self.attempts_dir):
            sub.mkdir(parents=True, exist_ok=True)

    def store_body(self, raw_bytes: bytes) -> str:
        """Store raw wire bytes under bodies/<sha256> without ever overwriting."""
        digest, _ = _store_content_addressed_bytes(self.bodies_dir, raw_bytes, suffix="")
        return digest

    def read_body(self, digest: str) -> bytes:
        if not _HEX64_RE.fullmatch(digest):
            raise RecordIntegrityError(f"Invalid body digest {digest!r}")
        target = self.bodies_dir / digest
        if not target.is_file():
            raise RecordIntegrityError(f"Missing body for digest {digest}")
        data = target.read_bytes()
        if sha256_hex(data) != digest:
            raise RecordIntegrityError(f"Stored body SHA-256 mismatch for {digest}")
        return data

    def _read_verified_json_record(
        self, directory: Path, digest: str, expected_schema: str
    ) -> dict[str, Any]:
        if not _HEX64_RE.fullmatch(digest):
            raise RecordIntegrityError(f"Invalid record digest {digest!r}")
        target = directory / f"{digest}.json"
        if not target.is_file():
            raise RecordIntegrityError(f"Missing {expected_schema} record: {target}")
        raw_bytes = target.read_bytes()
        if sha256_hex(raw_bytes) != digest:
            raise RecordIntegrityError(
                f"Tampered {expected_schema} record at {target}: SHA-256 mismatch"
            )
        parsed = parse_strict_json(raw_bytes.decode("utf-8"))
        if not isinstance(parsed, dict) or parsed.get("schema") != expected_schema:
            raise RecordIntegrityError(f"Invalid schema in {target}")
        if raw_bytes != canonical_bytes(parsed) + b"\n":
            raise RecordIntegrityError(f"Non-canonical bytes in {target}")
        return parsed

    def read_chat_request(self, digest: str) -> dict[str, Any]:
        """Read and verify requests/<sha256>.json against its filename digest and schema."""
        return self._read_verified_json_record(self.requests_dir, digest, "chat.request.v1")

    def read_attempt_record(self, digest: str) -> dict[str, Any]:
        """Read and verify attempts/<sha256>.json against its filename digest and schema."""
        return self._read_verified_json_record(self.attempts_dir, digest, "replay.attempt.v1")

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
    ) -> tuple[str, Path]:
        record: dict[str, Any] = {
            "attempt_number": attempt_number,
            "chunk_offsets_ns": chunk_offsets_ns,
            "completed_ns": completed_ns,
            "completion_tokens": completion_tokens,
            "error": error,
            "finish_reason": finish_reason,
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
            "version": "1.0.0",
        }
        payload = canonical_bytes(record) + b"\n"
        return _store_content_addressed_bytes(self.requests_dir, payload, suffix=".json")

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
        request_sha256s: list[str],
        tool_events: list[dict[str, Any]],
        final_assistant_text: str,
    ) -> tuple[str, Path]:
        attempt_id = f"{ticket_id}-attempt-{attempt_number}"
        record: dict[str, Any] = {
            "attempt_id": attempt_id,
            "attempt_number": attempt_number,
            "completed_ns": completed_ns,
            "failure_reason": failure_reason,
            "final_assistant_text": final_assistant_text,
            "model_id": model_id,
            "request_ids": request_ids,
            "request_sha256s": request_sha256s,
            "schema": "replay.attempt.v1",
            "started_ns": started_ns,
            "status": status,
            "synthetic": True,
            "ticket_id": ticket_id,
            "tool_events": tool_events,
            "version": "1.0.0",
        }
        payload = canonical_bytes(record) + b"\n"
        return _store_content_addressed_bytes(self.attempts_dir, payload, suffix=".json")
