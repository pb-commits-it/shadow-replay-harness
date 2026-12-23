"""Command-line interface for shadow-replay-harness."""

from __future__ import annotations

import argparse
import json
import shlex
import sys
import tempfile
from pathlib import Path
from typing import Any

from fieldkit.recorded import verify as verify_bundle

from shadow_replay.agent.policy import load_support_policy
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.commitments import (
    is_valid_sha256_hex,
    verify_commitments,
    write_commitments,
)
from shadow_replay.compare import ModelComparisonInput, build_comparison
from shadow_replay.controls import run_and_verify_controls
from shadow_replay.export import (
    build_prereplay_bundle_suite,
    export_run_bundle,
    ticket_score_from_dict,
)
from shadow_replay.labeller import label_ticket_record
from shadow_replay.pilot import run_development_pilot, run_dryrun_pilot_suite
from shadow_replay.runner.guard import (
    HostSafetyGuard,
    ServerLifecycleHooks,
    load_host_guard_config,
    release_gpu_lock,
    run_guarded_cycle,
    try_acquire_gpu_lock,
)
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


def _resolve_weights_sha256(args: argparse.Namespace) -> str | None:
    explicit_sha: str | None = getattr(args, "weights_sha256", None)
    weights_file: str | None = getattr(args, "weights_file", None)
    if explicit_sha is not None and not is_valid_sha256_hex(explicit_sha):
        raise ArtifactError("Invalid --weights-sha256: expected 64 lowercase hex characters")
    file_sha: str | None = None
    if weights_file is not None:
        wf_path = Path(weights_file)
        if not wf_path.is_file():
            raise ArtifactError(f"Missing --weights-file: {wf_path}")
        file_sha = sha256_hex(wf_path.read_bytes())
    if explicit_sha is not None and file_sha is not None and explicit_sha != file_sha:
        raise ArtifactError("--weights-sha256 disagrees with --weights-file SHA-256")
    return explicit_sha or file_sha


def _build_cli_guard(
    args: argparse.Namespace,
    *,
    split: SplitName | None,
) -> HostSafetyGuard:
    max_sec = float(getattr(args, "max_ticket_seconds", 0.0))
    cfg_raw = getattr(args, "guard_config", None)
    cfg_path = Path(cfg_raw) if cfg_raw else None
    config = load_host_guard_config(cfg_path)

    pause_raw = getattr(args, "pause_file", None)
    pause_override = Path(pause_raw) if pause_raw else None
    min_mem_mib_raw = getattr(args, "min_mem_mib", None)
    min_mem_bytes_override = (
        int(min_mem_mib_raw) * 1024 * 1024 if min_mem_mib_raw is not None else None
    )
    if min_mem_bytes_override is not None and min_mem_bytes_override < 0:
        raise ArtifactError("--min-mem-mib must be non-negative")

    req_mem_override: bool | None = None
    if getattr(args, "require_meminfo", False):
        req_mem_override = True
    elif getattr(args, "no_require_meminfo", False):
        req_mem_override = False

    guard = HostSafetyGuard.from_config(
        config,
        measured_max_ticket_seconds=max_sec,
        pause_signal_override=pause_override,
        min_mem_bytes_override=min_mem_bytes_override,
        require_meminfo_override=req_mem_override,
    )
    if split == "held-out" and guard.window_enabled and max_sec <= 0.0:
        raise ArtifactError(
            "Held-out replay with an active maintenance_window requires positive "
            "--max-ticket-seconds from pilot receipt"
        )
    if not guard.enabled:
        print(f"note: {guard.status_message()}", file=sys.stderr)
    return guard


def _cmd_commitments(args: argparse.Namespace) -> int:
    out_path = Path(args.commitments_file)
    tickets_dir = Path(args.tickets_dir)
    if args.check:
        doc = verify_commitments(out_path, tickets_dir)
        print(
            json.dumps(
                {
                    "method_sha256": doc["method_sha256"],
                    "pilot_rule_sha256": doc["pilot_rule_sha256"],
                    "policy_sha256": doc["policy"]["sha256"],
                    "status": "ok",
                },
                sort_keys=True,
            )
        )
        return 0

    weights_by_model: dict[str, str] = {}
    for spec_item in args.pin_weights or []:
        if "=" not in spec_item:
            raise ArtifactError(f"Expected MODEL_ID=SHA256 in --pin-weights, got {spec_item!r}")
        m_id, w_sha = spec_item.split("=", 1)
        weights_by_model[m_id] = w_sha

    doc = write_commitments(
        out_path,
        tickets_dir,
        weights_by_model=weights_by_model or None,
    )
    print(
        json.dumps(
            {
                "method_sha256": doc["method_sha256"],
                "pilot_rule_sha256": doc["pilot_rule_sha256"],
                "policy_sha256": doc["policy"]["sha256"],
                "status": "written",
            },
            sort_keys=True,
        )
    )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    tickets_dir = Path(args.tickets_dir)
    sp: SplitName = "development" if args.split == "development" else "held-out"
    tickets, _, _ = load_frozen_split(tickets_dir, sp)
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    guard = _build_cli_guard(args, split=sp)
    weights_sha = _resolve_weights_sha256(args)
    commitments_path = Path(args.commitments_file) if sp == "held-out" else None
    gpu_lock_path = Path(args.gpu_lock_file) if args.gpu_lock_file else None
    lock_fh = try_acquire_gpu_lock(gpu_lock_path) if gpu_lock_path is not None else None
    if gpu_lock_path is not None and lock_fh is None:
        print(
            json.dumps(
                {
                    "completed_count": 0,
                    "failed_final_count": 0,
                    "journal_head_sha256": None,
                    "paused_reason": "gpu_busy",
                    "status": "paused_preflight",
                    "total_tickets": len(tickets),
                },
                sort_keys=True,
            )
        )
        return 2
    try:
        summary = run_model_replay(
            run_dir=Path(args.run_dir),
            model_id=args.model,
            endpoint_url=args.endpoint,
            tickets=tickets,
            dataset_manifest_sha256=manifest_sha,
            weights_sha256=weights_sha,
            server_build=args.server_build,
            pause_check=guard.check_boundary,
            mid_ticket_pause_check=guard.check_mid_ticket,
            commitments_path=commitments_path,
            tickets_dir=tickets_dir if commitments_path is not None else None,
        )
    finally:
        release_gpu_lock(lock_fh)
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


def _cmd_guard(args: argparse.Namespace) -> int:
    if args.check_only:
        guard = _build_cli_guard(args, split=None)
        reason = guard.check_boundary()
        print(
            json.dumps(
                {
                    "clear": reason is None,
                    "enabled": guard.enabled,
                    "message": guard.status_message(),
                    "pause_reason": reason,
                },
                sort_keys=True,
            )
        )
        return 0 if reason is None else 2

    if not args.run_dir or not args.model or not args.endpoint:
        raise ArtifactError("--run-dir, --model, and --endpoint are required unless --check-only")

    tickets_dir = Path(args.tickets_dir)
    sp: SplitName = "development" if args.split == "development" else "held-out"
    guard = _build_cli_guard(args, split=sp)
    weights_sha = _resolve_weights_sha256(args)
    tickets, _, _ = load_frozen_split(tickets_dir, sp)
    manifest_sha = sha256_hex((tickets_dir / "manifest.json").read_bytes())
    commitments_path = Path(args.commitments_file) if sp == "held-out" else None
    has_hooks = bool(args.health_url or args.start_cmd or args.stop_cmd)
    hooks = (
        ServerLifecycleHooks(
            health_url=args.health_url,
            start_argv=tuple(shlex.split(args.start_cmd)) if args.start_cmd else None,
            stop_argv=tuple(shlex.split(args.stop_cmd)) if args.stop_cmd else None,
        )
        if has_hooks
        else None
    )
    gpu_lock_path = Path(args.gpu_lock_file) if args.gpu_lock_file else None
    cycle = run_guarded_cycle(
        guard=guard,
        hooks=hooks,
        gpu_lock_path=gpu_lock_path,
        runner_fn=lambda pause_fn: run_model_replay(
            run_dir=Path(args.run_dir),
            model_id=args.model,
            endpoint_url=args.endpoint,
            tickets=tickets,
            dataset_manifest_sha256=manifest_sha,
            weights_sha256=weights_sha,
            server_build=args.server_build,
            pause_check=pause_fn,
            mid_ticket_pause_check=guard.check_mid_ticket,
            commitments_path=commitments_path,
            tickets_dir=tickets_dir if commitments_path is not None else None,
        ),
    )
    print(
        json.dumps(
            {
                "paused_reason": cycle["paused_reason"],
                "server_started": cycle["server_started"],
                "server_stopped": cycle["server_stopped"],
                "status": cycle["status"],
            },
            sort_keys=True,
        )
    )
    if cycle["status"] in ("paused_preflight", "paused"):
        return 2
    if cycle["status"] == "server_fault":
        return 3
    return 0


def _cmd_pilot(args: argparse.Namespace) -> int:
    tickets_dir = Path(args.tickets_dir)
    commitments_path = Path(args.commitments_file)
    gpu_lock_path = Path(args.gpu_lock_file) if args.gpu_lock_file else None
    if args.dry_run:
        suite = run_dryrun_pilot_suite(
            pilot_root=Path(args.pilot_dir),
            tickets_dir=tickets_dir,
            commitments_path=commitments_path,
            gpu_lock_path=gpu_lock_path,
        )
        print(json.dumps(suite, sort_keys=True))
        if any(m["status"] in ("paused", "paused_preflight") for m in suite["models"]):
            return 2
        return 0

    if not args.model or not args.endpoint:
        raise ArtifactError("--model and --endpoint are required unless --dry-run is set")
    guard = _build_cli_guard(args, split="development")
    weights_sha = _resolve_weights_sha256(args)
    has_hooks = bool(args.health_url or args.start_cmd or args.stop_cmd)
    hooks = (
        ServerLifecycleHooks(
            health_url=args.health_url,
            start_argv=tuple(shlex.split(args.start_cmd)) if args.start_cmd else None,
            stop_argv=tuple(shlex.split(args.stop_cmd)) if args.stop_cmd else None,
        )
        if has_hooks
        else None
    )
    receipt = run_development_pilot(
        pilot_dir=Path(args.pilot_dir),
        tickets_dir=tickets_dir,
        model_id=args.model,
        endpoint_url=args.endpoint,
        commitments_path=commitments_path,
        weights_sha256=weights_sha,
        guard=guard,
        hooks=hooks,
        gpu_lock_path=gpu_lock_path,
    )
    print(json.dumps(receipt, sort_keys=True))
    if receipt["status"] in ("paused", "paused_preflight"):
        return 2
    if receipt["status"] in ("not_run", "error"):
        return 3
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    bundle_dir, verified = export_run_bundle(
        run_dir=Path(args.run_dir),
        tickets_dir=Path(args.tickets_dir),
        bundles_root=Path(args.bundles_root),
        recorded=bool(args.recorded),
        source_commit=args.source_commit,
        build_commit=args.build_commit,
        recorded_at=args.recorded_at,
    )
    print(
        json.dumps(
            {
                "bundle_dir": str(bundle_dir),
                "manifest_sha256": verified.manifest_sha256,
                "schema": verified.manifest["schema"],
                "status": "ok",
            },
            sort_keys=True,
        )
    )
    return 0


def _cmd_prereplay_suite(args: argparse.Namespace) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        index = build_prereplay_bundle_suite(
            tickets_dir=Path(args.tickets_dir),
            bundles_root=Path(args.bundles_root),
            comparisons_dir=Path(args.comparisons_dir),
            scratch_runs_root=Path(tmp),
            source_commit=args.source_commit,
            build_commit=args.build_commit,
        )
    print(
        json.dumps(
            {"status": "written", "subject_models": len(index["subject_models"])},
            sort_keys=True,
        )
    )
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    bundles_root = Path(args.bundles_root)
    latest_path = bundles_root / "latest.json"
    if not latest_path.is_file():
        raise ArtifactError(f"Missing bundles index: {latest_path}")
    latest = parse_strict_json(latest_path.read_text(encoding="utf-8"))
    if not isinstance(latest, dict) or latest.get("schema") != "support.bundles-index.v1":
        raise ArtifactError("Invalid bundles/latest.json schema")

    verified_by_sha: dict[str, Any] = {}
    for sub_dir in sorted(p for p in bundles_root.iterdir() if p.is_dir()):
        if sub_dir.name.startswith(".staging-"):
            raise ArtifactError(f"Leftover unverified staging directory in bundles: {sub_dir}")
        m_path = sub_dir / "manifest.json"
        if not m_path.is_file():
            raise ArtifactError(f"Bundle directory missing manifest.json: {sub_dir}")
        verified = verify_bundle(m_path)
        if verified.manifest_sha256 != sub_dir.name:
            raise ArtifactError(
                f"Bundle dir {sub_dir.name} != manifest sha256 {verified.manifest_sha256}"
            )
        verified_by_sha[verified.manifest_sha256] = verified.manifest

    if not verified_by_sha:
        raise ArtifactError("No bundles found to verify")

    # S6: Bind bundles/latest.json entries to their verified manifests and comparison file!
    subj_entries = latest.get("subject_models")
    if not isinstance(subj_entries, list) or len(subj_entries) != 3:
        raise ArtifactError("bundles/latest.json must list all 3 subject_models")
    any_recorded = False
    for entry in subj_entries:
        sha = str(entry["manifest_sha256"])
        if sha not in verified_by_sha:
            raise ArtifactError(f"bundles/latest.json references missing bundle {sha}")
        m_doc = verified_by_sha[sha]
        if m_doc["payload"]["model_card"]["variant"] != entry["model_id"]:
            raise ArtifactError(
                f"Model swap in bundles/latest.json: claimed {entry['model_id']!r}, "
                f"manifest has {m_doc['payload']['model_card']['variant']!r}"
            )
        if bool(m_doc["labels"]["recorded"]) != bool(entry["recorded"]):
            raise ArtifactError("bundles/latest.json recorded flag disagrees with manifest")
        if m_doc["schema"] != entry["schema"]:
            raise ArtifactError("bundles/latest.json schema disagrees with manifest")
        if bool(entry["recorded"]):
            any_recorded = True

    if bool(latest.get("recorded_runs_present")) != any_recorded:
        raise ArtifactError("bundles/latest.json recorded_runs_present disagrees with manifests")

    wt = latest["walkthrough"]
    wt_sha = str(wt["manifest_sha256"])
    if wt_sha not in verified_by_sha:
        raise ArtifactError("bundles/latest.json walkthrough references missing bundle")
    wt_doc = verified_by_sha[wt_sha]
    if (
        bool(wt_doc["labels"]["recorded"]) != bool(wt["recorded"])
        or wt_doc["schema"] != wt["schema"]
    ):
        raise ArtifactError("bundles/latest.json walkthrough metadata disagrees with manifest")

    comp_meta = latest.get("comparison")
    if not isinstance(comp_meta, dict) or not isinstance(comp_meta.get("path"), str):
        raise ArtifactError("bundles/latest.json missing required comparison metadata")
    comp_candidate = bundles_root.parent / comp_meta["path"]
    if not comp_candidate.is_file():
        raise ArtifactError(
            f"Missing comparison file referenced by bundles/latest.json: {comp_candidate}"
        )
    comp_bytes = comp_candidate.read_bytes()
    if sha256_hex(comp_bytes) != comp_meta.get("sha256"):
        raise ArtifactError("bundles/latest.json comparison.sha256 mismatch")
    comp_doc = parse_strict_json(comp_bytes.decode("utf-8"))
    if bool(comp_doc.get("recorded")) != bool(comp_meta.get("recorded")):
        raise ArtifactError("bundles/latest.json comparison.recorded mismatch")

    print(
        json.dumps(
            {"bundles_verified": len(verified_by_sha), "status": "ok"},
            sort_keys=True,
        )
    )
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    bundles_root = Path(args.bundles_root)
    comp_path = Path(args.comparison_file)
    latest = parse_strict_json((bundles_root / "latest.json").read_text(encoding="utf-8"))

    comp_inputs: list[ModelComparisonInput] = []
    all_recorded = True
    for entry in latest["subject_models"]:
        m_id = str(entry["model_id"])
        m_sha = str(entry["manifest_sha256"])
        verified = verify_bundle(bundles_root / m_sha / "manifest.json")
        if verified.manifest["payload"]["model_card"]["variant"] != m_id:
            raise ArtifactError(
                f"Model swap in latest.json: {m_id!r} != "
                f"{verified.manifest['payload']['model_card']['variant']!r}"
            )
        is_rec = bool(verified.manifest["labels"]["recorded"])
        if (
            bool(entry.get("recorded")) != is_rec
            or entry.get("schema") != verified.manifest["schema"]
        ):
            raise ArtifactError("bundles/latest.json entry disagrees with verified manifest")
        if not is_rec:
            all_recorded = False
        raw_idx = parse_strict_json(
            verified.read(verified.manifest["evaluation"]["raw"]["file"]).decode("utf-8")
        )
        scores_doc = parse_strict_json(verified.read(raw_idx["scores"]["file"]).decode("utf-8"))
        scores = tuple(ticket_score_from_dict(s) for s in scores_doc["items"])
        not_run_cnt = int(verified.manifest["evaluation"]["aggregates"]["not_run"])
        if not_run_cnt == len(scores):
            status = "not_run"
            out_err = verified.manifest["payload"]["output"].get("error")
            reason: str | None = (
                str(out_err)
                if isinstance(out_err, str) and out_err
                else "Awaiting execution on one 12 GB RTX 5070."
            )
        elif is_rec:
            status = "recorded"
            reason = None
        else:
            status = "example"
            reason = None
        comp_inputs.append(
            ModelComparisonInput(
                model_id=m_id,
                bundle_sha256=m_sha,
                status=status,
                scores=scores,
                not_run_reason=reason,
            )
        )

    recomputed = build_comparison(tuple(comp_inputs), recorded=all_recorded)
    if args.check:
        actual_bytes = comp_path.read_bytes()
        actual = parse_strict_json(actual_bytes.decode("utf-8"))
        if actual != recomputed:
            raise ArtifactError("Paired comparison artifact does not match bundles")
        comp_meta = latest.get("comparison")
        if isinstance(comp_meta, dict) and sha256_hex(actual_bytes) != comp_meta.get("sha256"):
            raise ArtifactError("bundles/latest.json comparison.sha256 does not match file")
        print(
            json.dumps(
                {"recorded": recomputed["recorded"], "status": "ok"},
                sort_keys=True,
            )
        )
        return 0

    comp_path.parent.mkdir(parents=True, exist_ok=True)
    comp_path.write_bytes(canonical_bytes(recomputed) + b"\n")
    print(json.dumps({"recorded": recomputed["recorded"], "status": "written"}, sort_keys=True))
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

    p_commit = sub.add_parser("commitments", help="Write or verify pre-replay commitments")
    p_commit.add_argument("--commitments-file", default="commitments/pre-replay.json")
    p_commit.add_argument("--tickets-dir", default="data/tickets")
    p_commit.add_argument("--pin-weights", action="append", help="Pin MODEL_ID=SHA256")
    p_commit.add_argument("--check", action="store_true")
    p_commit.set_defaults(func=_cmd_commitments)

    p_run = sub.add_parser("run", help="Execute resumable loopback replay")
    p_run.add_argument("--run-dir", required=True)
    p_run.add_argument("--tickets-dir", default="data/tickets")
    p_run.add_argument("--commitments-file", default="commitments/pre-replay.json")
    p_run.add_argument("--model", required=True)
    p_run.add_argument("--endpoint", required=True)
    p_run.add_argument("--split", choices=("held-out", "development"), default="held-out")
    p_run.add_argument("--weights-sha256")
    p_run.add_argument("--weights-file")
    p_run.add_argument("--server-build")
    p_run.add_argument("--guard-config")
    p_run.add_argument("--pause-file")
    p_run.add_argument("--min-mem-mib", type=int)
    p_run.add_argument("--gpu-lock-file")
    p_run.add_argument("--max-ticket-seconds", type=float, default=0.0)
    p_run.add_argument("--require-meminfo", action="store_true")
    p_run.add_argument("--no-require-meminfo", action="store_true")
    p_run.set_defaults(func=_cmd_run)

    p_guard = sub.add_parser("guard", help="Check or supervise guarded replay execution")
    p_guard.add_argument("--check-only", action="store_true")
    p_guard.add_argument("--run-dir")
    p_guard.add_argument("--tickets-dir", default="data/tickets")
    p_guard.add_argument("--commitments-file", default="commitments/pre-replay.json")
    p_guard.add_argument("--model")
    p_guard.add_argument("--endpoint")
    p_guard.add_argument("--split", choices=("held-out", "development"), default="held-out")
    p_guard.add_argument("--weights-sha256")
    p_guard.add_argument("--weights-file")
    p_guard.add_argument("--server-build")
    p_guard.add_argument("--guard-config")
    p_guard.add_argument("--pause-file")
    p_guard.add_argument("--min-mem-mib", type=int)
    p_guard.add_argument("--gpu-lock-file")
    p_guard.add_argument("--max-ticket-seconds", type=float, default=0.0)
    p_guard.add_argument("--require-meminfo", action="store_true")
    p_guard.add_argument("--no-require-meminfo", action="store_true")
    p_guard.add_argument("--health-url")
    p_guard.add_argument("--start-cmd")
    p_guard.add_argument("--stop-cmd")
    p_guard.set_defaults(func=_cmd_guard)

    p_pilot = sub.add_parser("pilot", help="Run 10-ticket development split pilot")
    p_pilot.add_argument("--pilot-dir", required=True)
    p_pilot.add_argument("--tickets-dir", default="data/tickets")
    p_pilot.add_argument("--commitments-file", default="commitments/pre-replay.json")
    p_pilot.add_argument("--model")
    p_pilot.add_argument("--endpoint")
    p_pilot.add_argument("--weights-sha256")
    p_pilot.add_argument("--weights-file")
    p_pilot.add_argument("--guard-config")
    p_pilot.add_argument("--pause-file")
    p_pilot.add_argument("--min-mem-mib", type=int)
    p_pilot.add_argument("--gpu-lock-file")
    p_pilot.add_argument("--max-ticket-seconds", type=float, default=0.0)
    p_pilot.add_argument("--dry-run", action="store_true")
    p_pilot.add_argument("--require-meminfo", action="store_true")
    p_pilot.add_argument("--no-require-meminfo", action="store_true")
    p_pilot.add_argument("--health-url")
    p_pilot.add_argument("--start-cmd")
    p_pilot.add_argument("--stop-cmd")
    p_pilot.set_defaults(func=_cmd_pilot)

    p_export = sub.add_parser("export", help="Export run to content-addressed bundle")
    p_export.add_argument("--run-dir", required=True)
    p_export.add_argument("--tickets-dir", default="data/tickets")
    p_export.add_argument("--bundles-root", default="bundles")
    p_export.add_argument("--recorded", action="store_true")
    p_export.add_argument("--recorded-at")
    p_export.add_argument("--source-commit", default="0" * 40)
    p_export.add_argument("--build-commit", default="0" * 40)
    p_export.set_defaults(func=_cmd_export)

    p_suite = sub.add_parser("prereplay-suite", help="Build pre-replay example bundles")
    p_suite.add_argument("--tickets-dir", default="data/tickets")
    p_suite.add_argument("--bundles-root", default="bundles")
    p_suite.add_argument("--comparisons-dir", default="comparisons")
    p_suite.add_argument("--source-commit", default="0" * 40)
    p_suite.add_argument("--build-commit", default="0" * 40)
    p_suite.set_defaults(func=_cmd_prereplay_suite)

    p_verify = sub.add_parser("verify", help="Verify all exported bundles")
    p_verify.add_argument("--bundles-root", default="bundles")
    p_verify.set_defaults(func=_cmd_verify)

    p_comp = sub.add_parser("compare", help="Compute or verify 3-model comparison")
    p_comp.add_argument("--bundles-root", default="bundles")
    p_comp.add_argument("--comparison-file", default="comparisons/latest.json")
    p_comp.add_argument("--check", action="store_true")
    p_comp.set_defaults(func=_cmd_compare)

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
