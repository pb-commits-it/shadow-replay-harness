"""Commit and SHA-256 digest pin for field-kit repository guardrails and CI templates."""

from __future__ import annotations

from pathlib import Path

from shadow_replay.canonical import ArtifactError, sha256_hex

FIELD_KIT_COMMIT = "4442bcdb074bcef642bec380d9415da16ccfd2c4"

INSTALLED_KIT_SHA256: dict[str, str] = {
    ".githooks/commit-msg": ("509f96a4d4b1963f3dc1f30c8fbb005fd62e3227516f6ac65358b0466f660427"),
    ".githooks/pre-commit": ("2eed4a63ffbf0a0516670239573e2c54a58e0be06770f29c89abd2acd07c6811"),
    ".githooks/pre-push": ("a04e113aa70e97a4b0bd6ea690bb51a461a8807a4f2102d73575373e293678e2"),
    ".github/workflows/ci.yml": (
        "abef79a243a4e16aaf080b06c7b50ccdbfff1b976473f6d1ae21c4eb893bb133"
    ),
    ".github/workflows/release.yml": (
        "1ede8181d912a740d25b7eff4902a4089a77d5d026d8276deaca5f7f9a461e41"
    ),
    ".python-version": ("f01d748a75eb195e6fd73201279bfb23f09036ddd360eb3e9ff40ef042acbc8a"),
    "python/fieldkit/binaries.py": (
        "8642cbe834f51ba9e5f3ef4d88e199c96398d022d1a407de3dee5a5b6186e085"
    ),
    "python/fieldkit/local_checks.py": (
        "710fd4184600b638afb764f43a752a180bf78d3da760246b4f58757ce921cb44"
    ),
    "python/fieldkit/name_check.py": (
        "23695ccb9197c4af41c5c5ca689cd4eedcaf3fe7bf39ace08898a468957aea7e"
    ),
    "python/fieldkit/schemas/binaries.v1.json": (
        "c557774f948cc046e97917c0c3c3cdebaddaa683c7c7b3bf6ff7813642da1ad2"
    ),
    "release/trusted-clearance-keys.json": (
        "ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356"
    ),
    "scripts/check_runtime.py": (
        "01ee9d33f8f609e342180a25f82ddeca36371a1d14469705474f84f47708ee1b"
    ),
    "scripts/check_workflows.py": (
        "c3daa5891f77343a5c7793bb9e777e0215c7ace00d410fedbee85103c790f33d"
    ),
    "scripts/ci_history.py": ("f3cfc8f26ff356f773825e077df4d48b1a999431d7fd0bf636d1a6c446c106c9"),
    "scripts/guardrails.py": ("a3b1f9437cd585933d33cd0d80c6c31091f374be2f85ba77aeb52ab4dd7f39b5"),
    "scripts/install-guardrails.sh": (
        "4f7a44813db818d19d81eb76d07ef5ce02732f15ae71e0370b7d398da3297d88"
    ),
    "scripts/install_gitleaks.py": (
        "dac99ea117e2691eb4c1857413f1cd1a9573c61412265fd853e27255086a71bd"
    ),
    "scripts/install_guardrails.py": (
        "4e79477005dd6da9350563d7dc18ed186be8068d845437dc5fa5b3879dd5750c"
    ),
    "scripts/setup-guardrail-tools.sh": (
        "5a4d5895e5c1087894f0d911fa6ec84f4dcb036484fb81ea54a6041e464ed379"
    ),
    "scripts/setup.sh": ("feac2747d0930b6bf2dd0903622314f198d975d69b024a904d6aeca899a22b5b"),
    "toolchain/font-requirements.txt": (
        "ad753a889eacfafa51af93c9e342015aae11da4e58f6d0d30549fe8299c0f535"
    ),
    "toolchain/gitleaks.json": ("9452e200a52f8abc96799343ba8842f787e74cd932f8fd6fb46cc9e6d12dd458"),
    "toolchain/python-downloads.json": (
        "53c71f1d86e288c464607dc813c8bce35ca424df1a8e30b392369cb3eaee8053"
    ),
    "toolchain/runtime-3.13.json": (
        "107129ae58440b1a7982b39c4f19ee2dd131247e6389d302365dbc66ecef0d95"
    ),
    "toolchain/runtime.json": ("8e505594f9c31c20e89b0b0091697d406beeac6e06d1f73c8954c2028c277c3d"),
}


def verify_installed_kit_files(
    repo_root: Path,
    *,
    expected_digests: dict[str, str] | None = None,
) -> dict[str, str]:
    """Verify every installed field-kit guardrail and CI file against its pinned SHA-256."""
    expected = INSTALLED_KIT_SHA256 if expected_digests is None else expected_digests
    root = repo_root.resolve()
    checked: dict[str, str] = {}
    for relative, expected_sha in sorted(expected.items()):
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise ArtifactError(f"missing or non-ordinary installed kit file: {relative}")
        actual_sha = sha256_hex(path.read_bytes())
        if actual_sha != expected_sha:
            raise ArtifactError(
                f"digest mismatch for {relative} (kit {FIELD_KIT_COMMIT}): "
                f"expected {expected_sha}, got {actual_sha}"
            )
        checked[relative] = actual_sha
    return checked
