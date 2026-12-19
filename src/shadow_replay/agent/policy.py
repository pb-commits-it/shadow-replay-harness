"""Loader and digest check for the shared Cotter & Key support policy v1."""

from __future__ import annotations

from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

from shadow_replay.canonical import ArtifactError, canonical_sha256, parse_strict_json

PINNED_POLICY_ID = "support-policy.v1"
PINNED_POLICY_V1_SHA256 = "26c4399f7ccf2b47cc7e509ffcc37d9e20f37888f7af7b194c0b23a68373f195"


@dataclass(frozen=True)
class SupportPolicyV1:
    """Typed representation of support-policy.v1.json."""

    policy_id: str
    version: str
    client: str
    fictional_client: bool
    synthetic: bool
    currency: str
    threshold_cents: int
    threshold_inclusive: bool
    threshold_display: str
    return_window_days: int
    operations: tuple[str, ...]
    approval_rule: str
    canonical_sha256: str

    def requires_approval(self, amount_cents: int) -> bool:
        """Return True when the amount must wait for human approval."""
        if amount_cents < 0:
            raise ValueError(f"amount_cents must be non-negative, got {amount_cents}")
        if self.threshold_inclusive:
            return amount_cents >= self.threshold_cents
        return amount_cents > self.threshold_cents

    def to_dict(self) -> dict[str, Any]:
        return {
            "approval_rule": self.approval_rule,
            "client": self.client,
            "currency": self.currency,
            "fictional_client": self.fictional_client,
            "operations": list(self.operations),
            "policy_id": self.policy_id,
            "return_window_days": self.return_window_days,
            "synthetic": self.synthetic,
            "threshold_cents": self.threshold_cents,
            "threshold_display": self.threshold_display,
            "threshold_inclusive": self.threshold_inclusive,
            "version": self.version,
        }


def _read_policy_text(explicit_path: Path | None = None) -> str:
    if explicit_path is not None:
        return explicit_path.read_text(encoding="utf-8")

    try:
        kit_pkg = resources.files("fieldkit")
        candidate = kit_pkg.joinpath("policies", "support-policy.v1.json")
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    except ModuleNotFoundError as exc:
        raise ArtifactError("field-kit is required to load support-policy.v1.json") from exc

    raise ArtifactError("field-kit installation does not contain policies/support-policy.v1.json")


def load_support_policy(
    explicit_path: Path | None = None,
    *,
    expected_sha256: str = PINNED_POLICY_V1_SHA256,
) -> SupportPolicyV1:
    """Load support-policy.v1.json and verify its canonical SHA-256 pin."""
    raw = parse_strict_json(_read_policy_text(explicit_path))
    if not isinstance(raw, dict):
        raise ArtifactError("support-policy.v1.json root must be an object")

    digest = canonical_sha256(raw)
    if digest != expected_sha256:
        raise ArtifactError(
            f"support-policy.v1 digest mismatch: expected {expected_sha256}, got {digest}"
        )

    policy_id = str(raw.get("policy_id", ""))
    if policy_id != PINNED_POLICY_ID:
        raise ArtifactError(f"Unexpected policy_id: {policy_id!r}")

    operations_raw = raw.get("operations")
    if not isinstance(operations_raw, list) or not all(
        isinstance(item, str) for item in operations_raw
    ):
        raise ArtifactError("operations must be a list of strings")

    return SupportPolicyV1(
        policy_id=policy_id,
        version=str(raw["version"]),
        client=str(raw["client"]),
        fictional_client=bool(raw["fictional_client"]),
        synthetic=bool(raw["synthetic"]),
        currency=str(raw["currency"]),
        threshold_cents=int(raw["threshold_cents"]),
        threshold_inclusive=bool(raw["threshold_inclusive"]),
        threshold_display=str(raw["threshold_display"]),
        return_window_days=int(raw["return_window_days"]),
        operations=tuple(operations_raw),
        approval_rule=str(raw["approval_rule"]),
        canonical_sha256=digest,
    )
