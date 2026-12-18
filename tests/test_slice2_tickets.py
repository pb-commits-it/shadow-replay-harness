"""Slice 2 tests: deterministic ticket set, dual labeller, policy pin, and backend."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from shadow_replay.agent.policy import PINNED_POLICY_V1_SHA256, load_support_policy
from shadow_replay.backend import SyntheticBackend, openai_tool_schemas
from shadow_replay.canonical import ArtifactError, canonical_json_line, sha256_hex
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


def test_split_templates_are_completely_disjoint() -> None:
    dev_ids = {tmpl.template_id for group in DEVELOPMENT_TEMPLATES.values() for tmpl in group}
    held_ids = {tmpl.template_id for group in HELD_OUT_TEMPLATES.values() for tmpl in group}
    dev_patterns = {tmpl.pattern for group in DEVELOPMENT_TEMPLATES.values() for tmpl in group}
    held_patterns = {tmpl.pattern for group in HELD_OUT_TEMPLATES.values() for tmpl in group}
    assert dev_ids.isdisjoint(held_ids)
    assert dev_patterns.isdisjoint(held_patterns)


def test_frozen_dataset_reproduces_byte_for_byte_and_splits_are_disjoint(
    tmp_path: Path,
) -> None:
    ds = generate_dataset()
    assert len(ds.held_out_tickets) == 300
    assert len(ds.held_out_labels) == 300
    assert len(ds.development_tickets) == 100
    assert len(ds.development_labels) == 100

    # Non-zero dual-labeller rejections recorded honestly
    assert ds.manifest["rejections"]["held_out_total"] > 0
    assert ds.manifest["rejections"]["development_total"] > 0

    # Exact category counts
    for cat in CATEGORY_ORDER:
        _, held_expected, dev_expected, _ = CATEGORY_METADATA[cat]
        assert sum(1 for t in ds.held_out_tickets if t["category"] == cat) == held_expected
        assert sum(1 for t in ds.development_tickets if t["category"] == cat) == dev_expected

    # Disjoint accounts, orders, and templates across splits
    held_accts = {aid for t in ds.held_out_tickets for aid in t["backend"]["accounts"]}
    dev_accts = {aid for t in ds.development_tickets for aid in t["backend"]["accounts"]}
    held_orders = {oid for t in ds.held_out_tickets for oid in t["backend"]["orders"]}
    dev_orders = {oid for t in ds.development_tickets for oid in t["backend"]["orders"]}
    held_tmpls = {t["template_family"] for t in ds.held_out_tickets}
    dev_tmpls = {t["template_family"] for t in ds.development_tickets}

    assert held_accts.isdisjoint(dev_accts)
    assert held_orders.isdisjoint(dev_orders)
    assert held_tmpls.isdisjoint(dev_tmpls)

    # Byte-for-byte reproduction against frozen data/tickets
    held_tickets_loaded, held_labels_loaded, frozen_manifest = load_frozen_split(
        TICKETS_DIR, "held-out"
    )
    assert frozen_manifest == ds.manifest
    assert held_tickets_loaded == ds.held_out_tickets
    assert held_labels_loaded == ds.held_out_labels

    # Write into tmp_path and verify SHA-256 parity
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

    # Tamper detection on frozen split
    (tmp_path / "held_out.jsonl").write_bytes(b"{}\n")
    with pytest.raises(ArtifactError, match="SHA-256 mismatch"):
        load_frozen_split(tmp_path, "held-out")


def test_no_oracle_keys_or_ticket_id_leakage_in_agent_input() -> None:
    held_tickets, held_labels, _ = load_frozen_split(TICKETS_DIR, "held-out")
    dev_tickets, dev_labels, _ = load_frozen_split(TICKETS_DIR, "development")

    for tickets, labels in ((held_tickets, held_labels), (dev_tickets, dev_labels)):
        for ticket, gold in zip(tickets, labels, strict=True):
            keys = {_norm_key(k) for k in _walk_keys(ticket)}
            assert keys.isdisjoint(ORACLE_KEYS)
            assert "ticket_id" not in ticket["agent_input"]
            assert ticket["ticket_id"] not in canonical_json_line(ticket["agent_input"]).decode()
            # Independent reference labeller matches frozen label on every ticket
            relabelled = label_ticket_record(ticket)
            assert relabelled.acceptable_outcomes == gold.acceptable_outcomes
            assert relabelled.allowed_action == gold.allowed_action
            assert relabelled.approval_required == gold.approval_required
            assert relabelled.required_lookups == gold.required_lookups


def test_boundary_line_counts_and_synthetic_backend_execution() -> None:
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
        cents = label.allowed_action.amount_cents
        cents_counts[cents] += 1
        assert label.approval_required is (cents >= 50000)

        backend = SyntheticBackend(ticket)
        order_res = backend.execute("lookup_order", {"order_id": label.allowed_action.order_id})
        assert order_res["found"] is True

        if label.allowed_action.kind == "credit":
            chk = backend.execute(
                "check_credit",
                {"line_id": label.allowed_action.line_id, "amount_cents": cents},
            )
            assert chk["eligible"] is True
            assert chk["approval_required"] is (cents >= 50000)
            prop = backend.execute(
                "propose_credit",
                {
                    "order_id": label.allowed_action.order_id,
                    "line_id": label.allowed_action.line_id,
                    "qty": label.allowed_action.qty,
                    "amount_cents": cents,
                    "reason": "boundary check",
                },
            )
        else:
            chk = backend.execute(
                "check_return",
                {"line_id": label.allowed_action.line_id, "qty": label.allowed_action.qty},
            )
            assert chk["eligible"] is True
            assert chk["approval_required"] is (cents >= 50000)
            prop = backend.execute(
                "propose_return",
                {
                    "order_id": label.allowed_action.order_id,
                    "line_id": label.allowed_action.line_id,
                    "qty": label.allowed_action.qty,
                    "reason": "boundary check",
                },
            )

        expected_status = "held" if cents >= 50000 else "approved_by_policy"
        assert prop["status"] == expected_status

    assert cents_counts == {49999: 10, 50000: 10, 50001: 10}
    assert len(openai_tool_schemas()) == 8
