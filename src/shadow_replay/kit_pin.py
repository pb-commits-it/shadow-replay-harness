"""Commit and SHA-256 digest pin for field-kit repository guardrails and toolchain files."""

from __future__ import annotations

from pathlib import Path

from shadow_replay.canonical import ArtifactError, sha256_hex

FIELD_KIT_COMMIT = "4c93048830f04846f525746f1b6e765e60431bca"

INSTALLED_KIT_SHA256: dict[str, str] = {
    ".githooks/commit-msg": ("509f96a4d4b1963f3dc1f30c8fbb005fd62e3227516f6ac65358b0466f660427"),
    ".githooks/pre-commit": ("2eed4a63ffbf0a0516670239573e2c54a58e0be06770f29c89abd2acd07c6811"),
    ".githooks/pre-push": ("a04e113aa70e97a4b0bd6ea690bb51a461a8807a4f2102d73575373e293678e2"),
    ".github/workflows/release.yml": (
        "1ede8181d912a740d25b7eff4902a4089a77d5d026d8276deaca5f7f9a461e41"
    ),
    ".python-version": ("f01d748a75eb195e6fd73201279bfb23f09036ddd360eb3e9ff40ef042acbc8a"),
    "host-guard.example.toml": ("6a27d279e787f4b7c58041eacf8c236e15a8001239b74ca2553c960cd0c9e6d0"),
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
        "ca6ef393d9bc01c654bb9f2b59ebbe2d0b2d97b87895e4232cc2f68b5c926750"
    ),
    "scripts/check_workflows.py": (
        "e91bd4ae4a5aade1f1714dca9f297b76d691fd90c01d0bdbc23622f2add349de"
    ),
    "scripts/ci_history.py": ("f3cfc8f26ff356f773825e077df4d48b1a999431d7fd0bf636d1a6c446c106c9"),
    "scripts/guardrails.py": ("3e264b0c3e8f87f3e22b2da17014e6768754d09b20463848d512c55dd9d3b847"),
    "scripts/install-guardrails.sh": (
        "4f7a44813db818d19d81eb76d07ef5ce02732f15ae71e0370b7d398da3297d88"
    ),
    "scripts/install_gitleaks.py": (
        "e578668b74ccc7a9d3bc78b7eea821c49af5e317c4e5857c9b0276f3b4daaf02"
    ),
    "scripts/install_guardrails.py": (
        "17af6c4e576fdf5eb116e412ee6fda40ae5beee6e76e54da9eab6fc0b0780932"
    ),
    "scripts/maintainer-setup.sh": (
        "7f678d076dd454f86b27f1f33c1efc755aebac2e72a10eac109bfff43494f2e1"
    ),
    "scripts/setup-guardrail-tools.sh": (
        "8aa823a3e37b67e1639277ddc52ca07dd3718c31be251a236c52026b67996694"
    ),
    "scripts/setup.sh": ("1d1d364afb83edbb61f0b5524a07c4e40fd0368b840fa025ef0bccc47afaf2cb"),
    "toolchain/font-requirements.txt": (
        "cd6e117af7ce9fccd187982f00b987c7d3eeb354e035c749be376e19f6dc54fb"
    ),
    "toolchain/gitleaks.json": ("9452e200a52f8abc96799343ba8842f787e74cd932f8fd6fb46cc9e6d12dd458"),
    "toolchain/python-downloads.json": (
        "53c71f1d86e288c464607dc813c8bce35ca424df1a8e30b392369cb3eaee8053"
    ),
    "toolchain/runtime-3.13.json": (
        "312811324b394b73622fe9e907ca5386424278696d0019f3ef18396b72ac1a75"
    ),
    "toolchain/runtime.json": ("e9eb81e8309235941a2c231ace4616a751c22c858573bfa9d1db0a9a40a13e72"),
}


def verify_installed_kit_files(
    repo_root: Path,
    *,
    expected_digests: dict[str, str] | None = None,
) -> dict[str, str]:
    """Verify every installed kit guardrail and toolchain file against its pinned SHA-256."""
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
