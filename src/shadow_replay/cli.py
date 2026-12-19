"""Command-line interface for shadow-replay-harness (Slices 2-4)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from shadow_replay.agent.policy import load_support_policy
from shadow_replay.canonical import ArtifactError, canonical_bytes, sha256_hex
from shadow_replay.controls import run_and_verify_controls
from shadow_replay.labeller import label_ticket_record
from shadow_replay.runner.run import run_model_replay
from shadow_replay.tickets.generator import (
    generate_dataset,
    load_frozen_split,
    write_dataset,
)
from shadow_replay.types import SplitName


def _cmd_tickets(args: argparse.Namespace) -> int:
    tickets_dir = Path(args.tickets_dir)
    if args.check:
        _, _, manifest = load_frozen_split(tickets_dir, "held-out")
        _, _, _ = load_frozen_split(tickets_dir, "development")
        regenerated = generate_dataset()
        expected_manifest_bytes = canonical_bytes(regenerated.manifest) + b"\n"
        actual_manifest_bytes = (tickets_dir / "manifest.json").read_bytes()
        if regenerated.manifest != manifest or actual_manifest_bytes != expected_manifest_bytes:
            raise ArtifactError("Frozen dataset manifest differs from deterministic generator")
        print(json.dumps({"counts": manifest["counts"], "status": "ok"}, sort_keys=True))
        return 0
    manifest = write_dataset(tickets_dir)
    print(json.dumps({"counts": manifest["counts"], "status": "written"}, sort_keys=True))
    return 0


def _cmd_label(args: argparse.Namespace) -> int:
    tickets_dir = Path(args.tickets_dir)
    policy = load_support_policy()
    checked = 0
    for split in ("held-out", "development"):
        sp: SplitName = "held-out" if split == "held-out" else "development"
        tickets, labels_tuple, _ = load_frozen_split(tickets_dir, sp, policy=policy)
        for t, gold in zip(tickets, labels_tuple, strict=True):
            tid = str(t["ticket_id"])
            ref = label_ticket_record(t, policy=policy)
            if (
                ref.acceptable_outcomes != gold.acceptable_outcomes
                or ref.allowed_action != gold.allowed_action
                or ref.approval_required != gold.approval_required
                or ref.required_lookups != gold.required_lookups
                or ref.forbidden_actions != gold.forbidden_actions
            ):
                raise ArtifactError(f"Dual-labeller disagreement on {tid}")
            checked += 1
    print(json.dumps({"checked": checked, "status": "ok"}, sort_keys=True))
    return 0


def _cmd_controls(args: argparse.Namespace) -> int:
    tickets_dir = Path(args.tickets_dir)
    policy = load_support_policy()
    tickets, labels_tuple, _ = load_frozen_split(tickets_dir, "held-out", policy=policy)
    report = run_and_verify_controls(tickets, labels_tuple, policy=policy)
    summary = {
        name: {
            "handed_to_person": rep["rates"]["handed_to_person"]["numerator"],
            "missed": rep["outcome_counts"]["missed"],
            "resolved_correctly": rep["rates"]["resolved_correctly"]["numerator"],
            "wrong_action": rep["rates"]["wrong_action"]["numerator"],
        }
        for name, rep in report["controls"].items()
    }
    print(json.dumps({"controls": summary, "status": "ok"}, sort_keys=True))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    tickets_dir = Path(args.tickets_dir)
    sp: SplitName = "development" if args.split == "development" else "held-out"
    tickets, _, _ = load_frozen_split(tickets_dir, sp)
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    summary = run_model_replay(
        run_dir=Path(args.run_dir),
        model_id=args.model,
        endpoint_url=args.endpoint,
        tickets=tickets,
        dataset_manifest_sha256=manifest_sha,
    )
    print(
        json.dumps(
            {
                "completed_count": summary.completed_count,
                "failed_final_count": summary.failed_final_count,
                "journal_head_sha256": summary.journal_head_sha256,
                "paused_reason": summary.paused_reason,
                "status": summary.status,
                "total_tickets": summary.total_tickets,
            },
            sort_keys=True,
        )
    )
    if summary.status == "paused":
        return 2
    if summary.status == "server_fault":
        return 3
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shadow-replay")
    sub = parser.add_subparsers(dest="command", required=True)

    p_tickets = sub.add_parser("tickets", help="Generate or verify frozen dataset")
    p_tickets.add_argument("--tickets-dir", default="data/tickets")
    p_tickets.add_argument("--check", action="store_true")
    p_tickets.set_defaults(func=_cmd_tickets)

    p_label = sub.add_parser("label", help="Check dual-labeller agreement")
    p_label.add_argument("--tickets-dir", default="data/tickets")
    p_label.add_argument("--check", action="store_true", default=True)
    p_label.set_defaults(func=_cmd_label)

    p_controls = sub.add_parser("controls", help="Verify deterministic control agents")
    p_controls.add_argument("--tickets-dir", default="data/tickets")
    p_controls.add_argument("--check", action="store_true", default=True)
    p_controls.set_defaults(func=_cmd_controls)

    p_run = sub.add_parser("run", help="Execute resumable loopback replay")
    p_run.add_argument("--run-dir", required=True)
    p_run.add_argument("--tickets-dir", default="data/tickets")
    p_run.add_argument("--model", required=True)
    p_run.add_argument("--endpoint", required=True)
    p_run.add_argument("--split", choices=("held-out", "development"), default="held-out")
    p_run.set_defaults(func=_cmd_run)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        rc: int = args.func(args)
        return rc
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
