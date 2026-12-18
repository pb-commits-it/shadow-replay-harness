"""Hash-chained append-only replay journal (replay.journal.v1, architecture §3)."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_json_line,
    canonical_sha256,
    parse_strict_json,
)
from shadow_replay.runner.records import RecordIntegrityError, RunRecordStore

GENESIS_PREV_SHA256 = "0" * 64
ALLOWED_JOURNAL_EVENTS: frozenset[str] = frozenset(
    {
        "run_opened",
        "model_started",
        "ticket_started",
        "ticket_recorded",
        "ticket_interrupted",
        "paused",
        "resumed",
        "model_finished",
        "run_closed",
    }
)


@dataclass(frozen=True)
class ReplayedJournalState:
    """Deterministic run state reconstructed by verifying journal.jsonl."""

    entries: tuple[dict[str, Any], ...]
    head_sha256: str
    run_meta_sha256: str | None
    completed_tickets: dict[str, str]  # ticket_id -> attempt_sha256
    not_run_tickets: dict[str, str]  # ticket_id -> attempt_sha256 (after 2 hard stops)
    attempt_counts: dict[str, int]  # ticket_id -> highest attempt_number started
    hard_stop_counts: dict[str, int]  # ticket_id -> hard-stop count
    open_tickets: dict[str, int]  # ticket_id -> unclosed attempt_number (hard stop)
    open_ticket_started_ns: dict[str, str]  # ticket_id -> timestamp_ns of open ticket_started
    last_interrupted_reqs: dict[str, tuple[str, ...]]  # ticket_id -> request_sha256s
    referenced_attempt_shas: frozenset[str]
    referenced_request_shas: frozenset[str]
    paused: bool
    finished: bool
    paused_duration_ns: int
    pause_events: tuple[dict[str, Any], ...]

    @property
    def failed_final_tickets(self) -> dict[str, str]:
        return self.not_run_tickets


def _head_anchor_path(journal_path: Path) -> Path:
    return journal_path.parent / "journal.head"


def _write_head_anchor(journal_path: Path, *, seq: int, entry_sha256: str) -> None:
    anchor = _head_anchor_path(journal_path)
    tmp = journal_path.parent / f".journal.head.{os.getpid()}.tmp"
    payload = canonical_bytes({"entry_sha256": entry_sha256, "seq": seq}) + b"\n"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(payload)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(str(tmp), str(anchor))
    dir_fd = os.open(str(journal_path.parent), os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def verify_journal(journal_path: Path) -> tuple[dict[str, Any], ...]:
    """Read and cryptographically verify every canonical JSON line of journal.jsonl."""
    anchor = _head_anchor_path(journal_path)
    if not journal_path.exists():
        if anchor.is_file():
            anchor_doc = parse_strict_json(anchor.read_text(encoding="utf-8"))
            if (
                isinstance(anchor_doc, dict)
                and anchor_doc.get("seq") == -1
                and anchor_doc.get("entry_sha256") == GENESIS_PREV_SHA256
            ):
                return ()
            raise ArtifactError("Missing journal.jsonl while journal.head anchor exists")
        return ()

    raw_bytes = journal_path.read_bytes()
    if not raw_bytes:
        raise ArtifactError("Empty journal.jsonl file")
    if not raw_bytes.endswith(b"\n"):
        raise ArtifactError("Journal missing trailing newline (truncated)")

    raw_lines = raw_bytes[:-1].split(b"\n")
    entries: list[dict[str, Any]] = []
    expected_prev = GENESIS_PREV_SHA256

    for idx, line_bytes in enumerate(raw_lines):
        if not line_bytes:
            raise ArtifactError(f"Blank line in journal at line {idx + 1}")
        try:
            line_str = line_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ArtifactError(f"Non-UTF-8 journal bytes at line {idx + 1}") from exc

        obj = parse_strict_json(line_str)
        if not isinstance(obj, dict) or obj.get("schema") != "replay.journal.v1":
            raise ArtifactError(f"Invalid journal schema at line {idx + 1}")
        if line_bytes + b"\n" != canonical_json_line(obj):
            raise ArtifactError(f"Non-canonical formatting in journal at line {idx + 1}")
        if obj.get("event") not in ALLOWED_JOURNAL_EVENTS:
            raise ArtifactError(f"Unsupported journal event {obj.get('event')!r} at seq {idx}")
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

    if not anchor.is_file():
        raise ArtifactError("Missing journal.head anchor for non-empty journal.jsonl")

    anchor_doc = parse_strict_json(anchor.read_text(encoding="utf-8"))
    if not isinstance(anchor_doc, dict):
        raise ArtifactError("Invalid journal.head anchor document")
    anchor_seq = anchor_doc.get("seq")
    anchor_sha = anchor_doc.get("entry_sha256")
    if (
        isinstance(anchor_seq, bool)
        or not isinstance(anchor_seq, int)
        or not isinstance(anchor_sha, str)
    ):
        raise ArtifactError("Malformed seq or entry_sha256 in journal.head")

    last_seq = len(entries) - 1
    if anchor_seq == last_seq and anchor_sha == expected_prev:
        pass
    elif anchor_seq == last_seq - 1:
        # K1 crash window: line fsynced to journal.jsonl just before journal.head replace.
        prior_expected = (
            GENESIS_PREV_SHA256 if anchor_seq == -1 else str(entries[anchor_seq]["entry_sha256"])
        )
        if anchor_sha != prior_expected:
            raise ArtifactError("Journal head lag-1 digest mismatch")
    else:
        raise ArtifactError("Journal trailing truncation detected against journal.head")

    return tuple(entries)


def reconstruct_journal_state(journal_path: Path) -> ReplayedJournalState:
    """Verify journal.jsonl and reconstruct completed/not_run/open/paused state."""
    entries = verify_journal(journal_path)
    run_meta_sha256: str | None = None
    completed: dict[str, str] = {}
    not_run: dict[str, str] = {}
    attempt_counts: dict[str, int] = {}
    hard_stop_counts: dict[str, int] = {}
    open_tickets: dict[str, int] = {}
    open_started_ns: dict[str, str] = {}
    last_interrupted_reqs: dict[str, tuple[str, ...]] = {}
    ref_attempts: set[str] = set()
    ref_requests: set[str] = set()
    paused = False
    finished = False
    pause_started_ns: int | None = None
    paused_duration_ns = 0
    pause_events: list[dict[str, Any]] = []

    for entry in entries:
        ev = str(entry["event"])
        payload = entry.get("payload", {})
        if not isinstance(payload, dict):
            raise ArtifactError(f"Journal payload at seq {entry['seq']} must be an object")
        ts_ns = int(str(entry["timestamp_ns"]))

        if ev == "run_opened":
            rm = payload.get("run_meta_sha256")
            if isinstance(rm, str) and len(rm) == 64:
                run_meta_sha256 = rm
        elif ev == "ticket_started":
            tid = str(payload["ticket_id"])
            att_num = int(payload["attempt_number"])
            attempt_counts[tid] = max(attempt_counts.get(tid, 0), att_num)
            open_tickets[tid] = att_num
            open_started_ns[tid] = str(ts_ns)
        elif ev == "ticket_interrupted":
            tid = str(payload["ticket_id"])
            open_tickets.pop(tid, None)
            open_started_ns.pop(tid, None)
            if payload.get("kind") == "hard_stop":
                hard_stop_counts[tid] = hard_stop_counts.get(tid, 0) + 1
            att_sha = payload.get("attempt_sha256")
            if isinstance(att_sha, str) and len(att_sha) == 64:
                ref_attempts.add(att_sha)
            r_list: list[str] = []
            for r_sha in payload.get("request_sha256s", []):
                if isinstance(r_sha, str) and len(r_sha) == 64:
                    ref_requests.add(r_sha)
                    r_list.append(r_sha)
            last_interrupted_reqs[tid] = tuple(r_list)
        elif ev == "ticket_recorded":
            tid = str(payload["ticket_id"])
            open_tickets.pop(tid, None)
            open_started_ns.pop(tid, None)
            att_sha = str(payload["attempt_sha256"])
            ref_attempts.add(att_sha)
            for r_sha in payload.get("request_sha256s", []):
                if isinstance(r_sha, str) and len(r_sha) == 64:
                    ref_requests.add(r_sha)
            rec_status = str(payload.get("status", "completed"))
            if rec_status == "not_run":
                not_run[tid] = att_sha
            else:
                completed[tid] = att_sha
                not_run.pop(tid, None)
        elif ev == "paused":
            if not paused:
                paused = True
                pause_started_ns = ts_ns
            pause_events.append(
                {
                    "event": ev,
                    "reason": payload.get("reason"),
                    "seq": entry["seq"],
                    "server_fault": bool(payload.get("server_fault", False)),
                    "timestamp_ns": str(ts_ns),
                }
            )
        elif ev == "resumed":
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
        elif ev == "run_closed":
            finished = True
            paused = False

    head_sha = entries[-1]["entry_sha256"] if entries else GENESIS_PREV_SHA256
    return ReplayedJournalState(
        entries=entries,
        head_sha256=head_sha,
        run_meta_sha256=run_meta_sha256,
        completed_tickets=completed,
        not_run_tickets=not_run,
        attempt_counts=attempt_counts,
        hard_stop_counts=hard_stop_counts,
        open_tickets=open_tickets,
        open_ticket_started_ns=open_started_ns,
        last_interrupted_reqs=last_interrupted_reqs,
        referenced_attempt_shas=frozenset(ref_attempts),
        referenced_request_shas=frozenset(ref_requests),
        paused=paused,
        finished=finished,
        paused_duration_ns=paused_duration_ns,
        pause_events=tuple(pause_events),
    )


def verify_store_against_journal(
    store: RunRecordStore,
    state: ReplayedJournalState,
    *,
    orphaned_attempts_out: dict[str, tuple[str, dict[str, Any]]] | None = None,
) -> dict[tuple[str, int], list[tuple[str, str]]]:
    """Verify every on-disk attempt and request record matches its digest and journal chain.

    Returns orphaned request records `{(ticket_id, attempt_number): [(request_id, req_sha), ...]}`
    belonging to unclosed `ticket_started` entries (hard stops). When `orphaned_attempts_out` is
    provided, crash-window attempt records matching an open `ticket_started` (or a pending 2nd
    hard-stop `not_run` close) are returned in `orphaned_attempts_out` for journal recovery.
    """
    disk_attempt_files = sorted(store.attempts_dir.glob("*.json"))
    disk_attempt_shas = {p.stem for p in disk_attempt_files}

    if not state.referenced_attempt_shas.issubset(disk_attempt_shas):
        missing = sorted(state.referenced_attempt_shas - disk_attempt_shas)
        raise RecordIntegrityError(f"Missing journal-referenced attempt record(s): {missing[:3]}")

    attempt_req_shas: set[str] = set()
    for att_sha in sorted(state.referenced_attempt_shas):
        att_doc = store.read_attempt_record(att_sha)
        for r_sha in att_doc.get("request_sha256s", []):
            if not isinstance(r_sha, str) or len(r_sha) != 64:
                raise RecordIntegrityError(f"Invalid request_sha256 in attempt {att_sha}")
            attempt_req_shas.add(r_sha)

    unreferenced_attempts = sorted(disk_attempt_shas - state.referenced_attempt_shas)
    for att_sha in unreferenced_attempts:
        att_doc = store.read_attempt_record(att_sha)
        a_tid = str(att_doc["ticket_id"])
        a_num = int(att_doc["attempt_number"])
        a_status = str(att_doc["status"])
        matches_open = state.open_tickets.get(a_tid) == a_num
        matches_pending_not_run = (
            a_status == "not_run"
            and state.hard_stop_counts.get(a_tid, 0) >= 2
            and a_tid not in state.completed_tickets
            and a_tid not in state.not_run_tickets
        )
        if (
            orphaned_attempts_out is None
            or a_tid in orphaned_attempts_out
            or not (matches_open or matches_pending_not_run)
        ):
            raise ArtifactError(
                f"Unreferenced attempt record(s) on disk (journal truncated): {[att_sha]}"
            )
        orphaned_attempts_out[a_tid] = (att_sha, att_doc)
        for r_sha in att_doc.get("request_sha256s", []):
            if not isinstance(r_sha, str) or len(r_sha) != 64:
                raise RecordIntegrityError(f"Invalid request_sha256 in orphan attempt {att_sha}")
            attempt_req_shas.add(r_sha)

    expected_req_shas = state.referenced_request_shas | attempt_req_shas
    disk_req_files = sorted(store.requests_dir.glob("*.json"))
    disk_req_shas = {p.stem for p in disk_req_files}
    if not expected_req_shas.issubset(disk_req_shas):
        missing_reqs = sorted(expected_req_shas - disk_req_shas)
        raise RecordIntegrityError(
            f"Missing journal-referenced request record(s): {missing_reqs[:3]}"
        )

    orphaned_by_attempt: dict[tuple[str, int], list[tuple[int, str, str]]] = {}
    for req_sha in sorted(disk_req_shas):
        req_doc = store.read_chat_request(req_sha)
        # Also verify referenced bodies exist and match their SHA-256
        _ = store.read_body(str(req_doc["request_body_sha256"]))
        resp_sha = req_doc.get("response_body_sha256")
        if isinstance(resp_sha, str):
            _ = store.read_body(resp_sha)

        if req_sha not in expected_req_shas:
            r_tid = str(req_doc["ticket_id"])
            r_att = int(req_doc["attempt_number"])
            if state.open_tickets.get(r_tid) != r_att:
                raise ArtifactError(
                    f"Unreferenced request record {req_sha} for ({r_tid}, attempt {r_att}) "
                    "with no matching open ticket_started (journal truncated)"
                )
            orphaned_by_attempt.setdefault((r_tid, r_att), []).append(
                (int(req_doc["step_index"]), str(req_doc["request_id"]), req_sha)
            )

    sorted_orphans: dict[tuple[str, int], list[tuple[str, str]]] = {}
    for key, items in orphaned_by_attempt.items():
        items.sort(key=lambda t: t[0])
        sorted_orphans[key] = [(req_id, req_sha) for _, req_id, req_sha in items]
    return sorted_orphans


class ReplayJournal:
    """Append-only fsynced hash-chained journal writer."""

    def __init__(self, journal_path: Path) -> None:
        self.path = journal_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        state = reconstruct_journal_state(self.path)
        self._seq = len(state.entries)
        self._prev_sha256 = state.head_sha256
        if self._seq > 0:
            _write_head_anchor(self.path, seq=self._seq - 1, entry_sha256=self._prev_sha256)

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
        if event not in ALLOWED_JOURNAL_EVENTS:
            raise ValueError(f"Unsupported journal event: {event!r}")
        if self._seq == 0 and not _head_anchor_path(self.path).exists():
            _write_head_anchor(self.path, seq=-1, entry_sha256=GENESIS_PREV_SHA256)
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
            view = memoryview(line_bytes)
            written = 0
            while written < len(view):
                written += os.write(fd, view[written:])
            os.fsync(fd)
        finally:
            os.close(fd)

        dir_fd = os.open(str(self.path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

        current_seq = self._seq
        self._seq += 1
        self._prev_sha256 = entry_sha
        _write_head_anchor(self.path, seq=current_seq, entry_sha256=entry_sha)
        return signed
