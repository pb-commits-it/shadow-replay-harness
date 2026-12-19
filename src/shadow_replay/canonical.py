"""Canonical UTF-8 JSON encoding, SHA-256 digests, and strict JSON parsing."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


class ArtifactError(ValueError):
    """Raised when a serialized record, bundle, or input violates its contract."""


def _reject_duplicate_pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in items:
        if key in out:
            raise ArtifactError(f"duplicate JSON key: {key}")
        out[key] = value
    return out


def _reject_nonfinite(token: str) -> Any:
    raise ArtifactError(f"non-finite JSON constant: {token}")


def canonical_bytes(value: Any) -> bytes:
    """Serialize value as deterministic canonical UTF-8 JSON without NaN/Infinity."""
    _check_finite(value)
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_json_line(value: Any) -> bytes:
    """Serialize value as canonical UTF-8 JSON terminated by a single newline."""
    return canonical_bytes(value) + b"\n"


def _check_finite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ArtifactError("non-finite float in JSON payload")
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ArtifactError("non-string JSON key")
            _check_finite(v)
    elif isinstance(value, list):
        for item in value:
            _check_finite(item)


def sha256_hex(data: bytes) -> str:
    """Return lowercase 64-character hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def canonical_sha256(value: Any) -> str:
    """Return SHA-256 hex digest of value's canonical UTF-8 JSON bytes."""
    return sha256_hex(canonical_bytes(value))


def parse_strict_json(raw: bytes | str) -> Any:
    """Parse JSON while rejecting duplicate object keys and NaN/Infinity."""
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_nonfinite,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArtifactError(f"invalid JSON: {exc}") from exc
