"""Hash-chained append-only replay journal (replay.journal.v1) for pause/resume."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shadow_replay.canonical import (
    ArtifactError,
    canonical_json_line,
    canonical_sha256,
    parse_strict_json,
)

GENESIS_PREV_SHA256 = "0" * 64


@dataclass(frozen=True)
class ReplayedJournalState:
    """Deterministic run state reconstructed by verifying journal.jsonl."""

    entries: tuple[dict[str, Any], ...]
    head_sha256: str
    completed_tickets: dict[str, str]  # ticket_id -> attempt_id
    failed_final_tickets: dict[str, str]  # ticket_id -> attempt_id (after retry)
    attempt_counts: dict[str, int]  # ticket_id -> attempts recorded
    paused: bool
    finished: bool
    paused_duration_ns: int
    pause_events: tuple[dict[str, Any], ...]


def verify_journal(journal_path: Path) -> tuple[dict[str, Any], ...]:
    """Read and cryptographically verify every hash-chained line of journal.jsonl."""
    if not journal_path.exists():
        return ()
    raw_lines = journal_path.read_text(encoding="utf-8").splitlines()
    entries: list[dict[str, Any]] = []
    expected_prev = GENESIS_PREV_SHA256

    for idx, line in enumerate(raw_lines):
        if not line.strip():
            raise ArtifactError(f"Blank line in journal at line {idx + 1}")
        obj = parse_strict_json(line)
        if not isinstance(obj, dict) or obj.get("schema") != "replay.journal.v1":
            raise ArtifactError(f"Invalid journal schema at line {idx + 1}")
        if obj.get("seq") != idx:
            raise ArtifactError(
                f"Journal sequence mismatch at line {idx + 1}: got {obj.get('seq')}"
            )
        if obj.get("prev_sha256") != expected_prev:
            raise ArtifactError(f"Journal prev_sha256 chain break at seq {idx}")

        claimed_sha = obj.get("entry_sha256")
        if not isinstance(claimed_sha, str) or len(claimed_sha) != 64:
            raise ArtifactError(f"Invalid entry_sha256 at seq {idx}")

        unsigned = {k: v for k, v in obj.items() if k != "entry_sha256"}
        computed_sha = canonical_sha256(unsigned)
        if computed_sha != claimed_sha:
            raise ArtifactError(
                f"Journal tamper detected at seq {idx}: expected {computed_sha}, got {claimed_sha}"
            )
        expected_prev = claimed_sha
        entries.append(obj)

    return tuple(entries)


def reconstruct_journal_state(journal_path: Path) -> ReplayedJournalState:
    """Verify journal.jsonl and reconstruct completed/interrupted/paused state."""
    entries = verify_journal(journal_path)
    completed: dict[str, str] = {}
    failed_final: dict[str, str] = {}
    attempt_counts: dict[str, int] = {}
    paused = False
    finished = False
    pause_started_ns: int | None = None
    paused_duration_ns = 0
    pause_events: list[dict[str, Any]] = []

    for entry in entries:
        ev = str(entry["event"])
        payload = entry.get("payload", {})
        ts_ns = int(str(entry["timestamp_ns"]))

        if ev == "ticket_started":
            tid = str(payload["ticket_id"])
            attempt_counts[tid] = int(payload["attempt_number"])
        elif ev == "ticket_completed":
            tid = str(payload["ticket_id"])
            completed[tid] = str(payload["attempt_id"])
            failed_final.pop(tid, None)
        elif ev == "ticket_failed_final":
            tid = str(payload["ticket_id"])
            failed_final[tid] = str(payload["attempt_id"])
        elif ev in ("run_paused", "server_fault"):
            if not paused:
                paused = True
                pause_started_ns = ts_ns
            pause_events.append(
                {
                    "event": ev,
                    "reason": payload.get("reason"),
                    "seq": entry["seq"],
                    "timestamp_ns": str(ts_ns),
                }
            )
        elif ev == "run_resumed":
            if paused and pause_started_ns is not None and ts_ns >= pause_started_ns:
                paused_duration_ns += ts_ns - pause_started_ns
            paused = False
            pause_started_ns = None
            pause_events.append(
                {
                    "event": ev,
                    "reason": payload.get("reason"),
                    "seq": entry["seq"],
                    "timestamp_ns": str(ts_ns),
                }
            )
        elif ev == "run_finished":
            finished = True
            paused = False

    head_sha = entries[-1]["entry_sha256"] if entries else GENESIS_PREV_SHA256
    return ReplayedJournalState(
        entries=entries,
        head_sha256=head_sha,
        completed_tickets=completed,
        failed_final_tickets=failed_final,
        attempt_counts=attempt_counts,
        paused=paused,
        finished=finished,
        paused_duration_ns=paused_duration_ns,
        pause_events=tuple(pause_events),
    )


class ReplayJournal:
    """Append-only fsynced hash-chained journal writer."""

    def __init__(self, journal_path: Path) -> None:
        self.path = journal_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        state = reconstruct_journal_state(self.path)
        self._seq = len(state.entries)
        self._prev_sha256 = state.head_sha256

    @property
    def seq(self) -> int:
        return self._seq

    @property
    def head_sha256(self) -> str:
        return self._prev_sha256

    def append(
        self,
        event: str,
        payload: dict[str, Any],
        *,
        timestamp_ns: str | None = None,
    ) -> dict[str, Any]:
        ts = timestamp_ns if timestamp_ns is not None else str(time.time_ns())
        unsigned: dict[str, Any] = {
            "event": event,
            "payload": payload,
            "prev_sha256": self._prev_sha256,
            "schema": "replay.journal.v1",
            "seq": self._seq,
            "timestamp_ns": ts,
            "version": "1.0.0",
        }
        entry_sha = canonical_sha256(unsigned)
        signed = {**unsigned, "entry_sha256": entry_sha}
        line_bytes = canonical_json_line(signed)

        fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, line_bytes)
            os.fsync(fd)
        finally:
            os.close(fd)

        dir_fd = os.open(str(self.path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

        self._seq += 1
        self._prev_sha256 = entry_sha
        return signed
