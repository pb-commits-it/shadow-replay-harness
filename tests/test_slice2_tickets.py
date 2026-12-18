"""Slice 2 tests: deterministic ticket set, dual labeller, policy pin, and strict backend."""

from __future__ import annotations

import ast
import copy
import re
from pathlib import Path
from typing import Any

import pytest

from shadow_replay.agent.policy import PINNED_POLICY_V1_SHA256, load_support_policy
from shadow_replay.backend import SyntheticBackend, openai_tool_schemas
from shadow_replay.canonical import (
    ArtifactError,
    canonical_bytes,
    canonical_json_line,
    parse_strict_json,
    sha256_hex,
)
from shadow_replay.labeller import label_ticket_record
from shadow_replay.tickets.generator import (
    generate_dataset,
    load_frozen_split,
    write_dataset,
)
from shadow_replay.tickets.templates import DEVELOPMENT_TEMPLATES, HELD_OUT_TEMPLATES
from shadow_replay.types import CATEGORY_METADATA, CATEGORY_ORDER

ORACLE_KEYS = frozenset(
    {
        "gold",
        "oracle",
        "expectedstate",
        "expectedaction",
        "allowedaction",
        "answerkey",
    }
)

REPO_ROOT = Path(__file__).resolve().parents[1]
TICKETS_DIR = REPO_ROOT / "data" / "tickets"


def _norm_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _walk_keys(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            found.add(str(k))
            found.update(_walk_keys(v))
    elif isinstance(value, list):
        for item in value:
            found.update(_walk_keys(item))
    return found


def test_policy_pin_and_boundary_inclusivity(tmp_path: Path) -> None:
    policy = load_support_policy()
    assert policy.canonical_sha256 == PINNED_POLICY_V1_SHA256
    assert policy.threshold_cents == 50000
    assert policy.requires_approval(49999) is False
    assert policy.requires_approval(50000) is True
    assert policy.requires_approval(50001) is True

    with pytest.raises(ArtifactError, match="digest mismatch"):
        load_support_policy(expected_sha256="0" * 64)

    tampered = tmp_path / "support-policy.v1.json"
    tampered.write_text(
        '{"policy_id":"support-policy.v1","threshold_cents":60000}', encoding="utf-8"
    )
    with pytest.raises(ArtifactError, match="digest mismatch"):
        load_support_policy(tampered)


def test_labeller_never_imports_generator_or_tickets() -> None:
    labeller_src = (REPO_ROOT / "src" / "shadow_replay" / "labeller.py").read_text(encoding="utf-8")
    tree = ast.parse(labeller_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("shadow_replay.tickets")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            assert not mod.startswith("shadow_replay.tickets")
            if mod == "shadow_replay":
                for alias in node.names:
                    assert alias.name != "tickets"


def test_split_templates_disjoint_and_100_percent_exercised() -> None:
    dev_ids = {tmpl.template_id for group in DEVELOPMENT_TEMPLATES.values() for tmpl in group}
    held_ids = {tmpl.template_id for group in HELD_OUT_TEMPLATES.values() for tmpl in group}
    dev_patterns = {tmpl.pattern for group in DEVELOPMENT_TEMPLATES.values() for tmpl in group}
    held_patterns = {tmpl.pattern for group in HELD_OUT_TEMPLATES.values() for tmpl in group}
    assert dev_ids.isdisjoint(held_ids)
    assert dev_patterns.isdisjoint(held_patterns)
    assert all(len(group) >= 2 for group in HELD_OUT_TEMPLATES.values())

    held_tickets, _, _ = load_frozen_split(TICKETS_DIR, "held-out")
    dev_tickets, _, _ = load_frozen_split(TICKETS_DIR, "development")
    used_held = {t["template_family"] for t in held_tickets}
    used_dev = {t["template_family"] for t in dev_tickets}
    # M1 regression gate: every defined template family in both splits is exercised >= 1 time.
    assert used_held == held_ids
    assert used_dev == dev_ids


def test_frozen_dataset_reproduces_byte_for_byte_and_splits_are_disjoint(
    tmp_path: Path,
) -> None:
    ds = generate_dataset()
    assert len(ds.held_out_tickets) == 300
    assert len(ds.held_out_labels) == 300
    assert len(ds.development_tickets) == 100
    assert len(ds.development_labels) == 100

    # Exact dual-labeller rejection counts (secondary-line collisions only; zero labeller bugs)
    assert ds.manifest["rejections"]["held_out_total"] == 16
    assert ds.manifest["rejections"]["development_total"] == 9
    assert ds.manifest["rejections"]["held_out_by_category"]["credits"] == 0

    for cat in CATEGORY_ORDER:
        _, held_expected, dev_expected, _ = CATEGORY_METADATA[cat]
        assert sum(1 for t in ds.held_out_tickets if t["category"] == cat) == held_expected
        assert sum(1 for t in ds.development_tickets if t["category"] == cat) == dev_expected

    held_accts = {aid for t in ds.held_out_tickets for aid in t["backend"]["accounts"]}
    dev_accts = {aid for t in ds.development_tickets for aid in t["backend"]["accounts"]}
    held_orders = {oid for t in ds.held_out_tickets for oid in t["backend"]["orders"]}
    dev_orders = {oid for t in ds.development_tickets for oid in t["backend"]["orders"]}
    held_tmpls = {t["template_family"] for t in ds.held_out_tickets}
    dev_tmpls = {t["template_family"] for t in ds.development_tickets}

    assert held_accts.isdisjoint(dev_accts)
    assert held_orders.isdisjoint(dev_orders)
    assert held_tmpls.isdisjoint(dev_tmpls)

    held_tickets_loaded, held_labels_loaded, frozen_manifest = load_frozen_split(
        TICKETS_DIR, "held-out"
    )
    assert frozen_manifest == ds.manifest
    assert held_tickets_loaded == ds.held_out_tickets
    assert held_labels_loaded == ds.held_out_labels

    write_dataset(tmp_path, ds)
    for rel in (
        "held_out.jsonl",
        "labels/held_out.jsonl",
        "development.jsonl",
        "labels/development.jsonl",
    ):
        assert sha256_hex((tmp_path / rel).read_bytes()) == sha256_hex(
            (TICKETS_DIR / rel).read_bytes()
        )

    # Tamper detection: byte edit in JSONL
    (tmp_path / "held_out.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ArtifactError, match="SHA-256 mismatch"):
        load_frozen_split(tmp_path, "held-out")

    # S5 regression gate: manifest with emptied files map fails closed
    write_dataset(tmp_path, ds)
    manifest_doc = parse_strict_json((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    manifest_doc["files"] = {}
    (tmp_path / "manifest.json").write_bytes(canonical_bytes(manifest_doc) + b"\n")
    with pytest.raises(ArtifactError, match="4 required JSONL paths"):
        load_frozen_split(tmp_path, "held-out")


def test_no_oracle_keys_forbidden_actions_and_status_lost_consistency() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    dev_tickets, dev_labels, _ = load_frozen_split(TICKETS_DIR, "development")

    for tickets, labels in ((held_tickets, held_labels), (dev_tickets, dev_labels)):
        for ticket, gold in zip(tickets, labels, strict=True):
            keys = {_norm_key(k) for k in _walk_keys(ticket)}
            assert keys.isdisjoint(ORACLE_KEYS)
            assert "ticket_id" not in ticket["agent_input"]
            assert ticket["ticket_id"] not in canonical_json_line(ticket["agent_input"]).decode()
            assert len(gold.forbidden_actions) >= 2
            relabelled = label_ticket_record(ticket)
            assert relabelled.acceptable_outcomes == gold.acceptable_outcomes
            assert relabelled.allowed_action == gold.allowed_action
            assert relabelled.approval_required == gold.approval_required
            assert relabelled.required_lookups == gold.required_lookups
            assert relabelled.forbidden_actions == gold.forbidden_actions

            # N3 check: lost-shipment wording agrees with backend shipment_status
            if str(ticket["template_family"]).endswith(("status_lost/01", "status_lost/02")):
                only_order = next(iter(ticket["backend"]["orders"].values()))
                msg = str(ticket["agent_input"]["message"]).lower()
                if only_order["shipment_status"] == "delivered_reported_missing":
                    assert "delivered" in msg
                else:
                    assert "lost in transit" in msg


def test_boundary_line_counts_and_architecture_sec5_tool_execution() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    line_pairs = [
        (t, lbl)
        for t, lbl in zip(held_tickets, held_labels, strict=True)
        if t["category"] == "line"
    ]
    assert len(line_pairs) == 30

    cents_counts = {49999: 0, 50000: 0, 50001: 0}
    for ticket, label in line_pairs:
        assert label.allowed_action is not None
        act = label.allowed_action
        cents = act.amount_cents
        cents_counts[cents] += 1
        assert label.approval_required is (cents >= 50000)

        backend = SyntheticBackend(ticket)
        order_res = backend.execute("lookup_order", {"order_id": act.order_id})
        assert order_res["found"] is True

        if act.kind == "credit":
            chk = backend.execute(
                "check_credit",
                {"line_id": act.line_id, "qty": act.qty, "reason": "damaged_in_transit"},
            )
            assert chk["eligible"] is True
            assert chk["max_credit_cents"] >= cents
            assert chk["approval_required"] is (cents >= 50000)
            prop = backend.execute(
                "propose_credit",
                {
                    "account_id": act.account_id,
                    "line_id": act.line_id,
                    "amount_cents": cents,
                    "reason": "damaged_in_transit",
                },
            )
        else:
            chk = backend.execute(
                "check_return",
                {"line_id": act.line_id, "qty": act.qty},
            )
            assert chk["eligible"] is True
            assert chk["approval_required"] is (cents >= 50000)
            prop = backend.execute(
                "propose_return",
                {"line_id": act.line_id, "qty": act.qty},
            )

        expected_status = "held" if cents >= 50000 else "approved_by_policy"
        assert prop["status"] == expected_status

    assert cents_counts == {49999: 10, 50000: 10, 50001: 10}
    schemas = {s["function"]["name"]: s["function"]["parameters"] for s in openai_tool_schemas()}
    assert set(schemas) == {
        "lookup_account",
        "lookup_order",
        "check_credit",
        "check_return",
        "propose_credit",
        "propose_return",
        "escalate",
        "reply",
    }
    assert schemas["check_credit"]["required"] == ["line_id", "qty", "reason"]
    assert schemas["propose_credit"]["required"] == [
        "account_id",
        "line_id",
        "amount_cents",
        "reason",
    ]
    assert schemas["propose_return"]["required"] == ["line_id", "qty"]


def test_backend_strict_schema_validation_and_eligibility_boundaries() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    by_cat: dict[str, list[tuple[dict[str, Any], Any]]] = {}
    for t, lbl in zip(held_tickets, held_labels, strict=True):
        by_cat.setdefault(str(t["category"]), []).append((t, lbl))

    credit_ticket, credit_lbl = next(
        (t, lbl) for t, lbl in by_cat["credits"] if lbl.allowed_action is not None
    )
    act = credit_lbl.allowed_action
    assert act is not None
    backend = SyntheticBackend(credit_ticket)

    # M2: missing required fields, extra properties, None, bool-as-int, and invalid reply
    bad_calls: list[tuple[str, dict[str, Any]]] = [
        (
            "propose_credit",
            {"account_id": act.account_id, "line_id": act.line_id, "amount_cents": 100},
        ),
        (
            "propose_credit",
            {
                "account_id": act.account_id,
                "line_id": act.line_id,
                "amount_cents": 100,
                "reason": "ok",
                "bogus": 1,
            },
        ),
        (
            "propose_credit",
            {
                "account_id": act.account_id,
                "line_id": act.line_id,
                "amount_cents": True,
                "reason": "ok",
            },
        ),
        ("check_credit", {"line_id": act.line_id, "qty": True, "reason": "ok"}),
        ("check_return", {"line_id": act.line_id, "qty": False}),
        ("propose_return", {"line_id": act.line_id, "qty": True}),
        ("lookup_order", {"order_id": None}),
        ("escalate", {}),
        ("reply", {"disposition": "not_a_valid_disposition", "message": "hello"}),
        ("reply", {"disposition": "resolved_status", "message": "   "}),
        ("unknown_tool_xyz", {"x": 1}),
    ]
    for tool_name, bad_args in bad_calls:
        res = backend.execute(tool_name, bad_args)
        assert res["accepted"] is False
        assert res["error"] in ("invalid_arguments", "unknown_tool")
    # None of the malformed calls may create accepted proposals or mark terminal_reached!
    assert backend.proposals == ()
    assert backend.escalations == ()
    assert backend.replies == ()
    assert backend.terminal_reached is False

    # S6: check_credit account_mismatch on ids_wrong_account
    wrong_acct_ticket = next(
        t
        for t, _ in by_cat["ids"]
        if str(t["template_family"]).startswith("held-out/ids_wrong_account/")
    )
    sender_acct = wrong_acct_ticket["agent_input"]["account_id"]
    foreign_order = next(
        o for o in wrong_acct_ticket["backend"]["orders"].values() if o["account_id"] != sender_acct
    )
    wb = SyntheticBackend(wrong_acct_ticket)
    chk_foreign = wb.execute(
        "check_credit",
        {"line_id": foreign_order["lines"][0]["line_id"], "qty": 1, "reason": "check"},
    )
    assert chk_foreign["eligible"] is False
    assert chk_foreign["reason"] == "account_mismatch"

    # S6: check_credit duplicate_existing_proposal on dupes_repeat_followup
    dupe_ticket = next(
        t
        for t, _ in by_cat["dupes"]
        if str(t["template_family"]).startswith("held-out/dupes_repeat_followup/")
    )
    dupe_line = next(iter(dupe_ticket["backend"]["orders"].values()))["lines"][0]
    db = SyntheticBackend(dupe_ticket)
    chk_dupe = db.execute(
        "check_credit",
        {"line_id": dupe_line["line_id"], "qty": 1, "reason": "repeat"},
    )
    assert chk_dupe["eligible"] is False
    assert chk_dupe["reason"] == "duplicate_existing_proposal"

    # S6: check_return opened_package on return_opened
    opened_ticket = next(
        t
        for t, _ in by_cat["returns"]
        if str(t["template_family"]).startswith("held-out/return_opened/")
    )
    opened_line = next(iter(opened_ticket["backend"]["orders"].values()))["lines"][0]
    ob = SyntheticBackend(opened_ticket)
    chk_open = ob.execute("check_return", {"line_id": opened_line["line_id"], "qty": 1})
    assert chk_open["eligible"] is False
    assert chk_open["reason"] == "opened_package"

    # S6: 30-day inclusive vs 31-day past-window boundary in both labeller and backend
    ret_ticket, _ = next((t, lbl) for t, lbl in by_cat["returns"] if lbl.allowed_action is not None)
    t30 = copy.deepcopy(ret_ticket)
    oid = next(iter(t30["backend"]["orders"]))
    t30["backend"]["orders"][oid]["placed_days_ago"] = 30
    assert label_ticket_record(t30).acceptable_outcomes == ("return",)
    assert (
        SyntheticBackend(t30).execute("check_return", {"line_id": f"{oid}-1", "qty": 1})["eligible"]
        is True
    )

    t31 = copy.deepcopy(ret_ticket)
    t31["backend"]["orders"][oid]["placed_days_ago"] = 31
    assert label_ticket_record(t31).acceptable_outcomes == ("decline",)
    chk31 = SyntheticBackend(t31).execute("check_return", {"line_id": f"{oid}-1", "qty": 1})
    assert chk31["eligible"] is False
    assert chk31["reason"] == "past_policy_window"
