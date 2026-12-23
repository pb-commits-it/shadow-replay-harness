"""Regression tests for local host-guard configuration and setup Git identity isolation."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from shadow_replay.cli import main as cli_main

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_fake_bin(
    bin_dir: Path,
    *,
    uv_version: str = "0.10.10",
    node_version: str = "v24.8.0",
    npm_version: str = "11.6.0",
) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    log_path = bin_dir / "invocations.jsonl"
    for tool in ("git", "uname", "dirname", "cut", "cat", "printf", "sed", "pwd", "sh", "tr"):
        found = shutil.which(tool)
        if found and not (bin_dir / tool).exists():
            (bin_dir / tool).symlink_to(found)
    (bin_dir / "python3").symlink_to(sys.executable)

    uv_script = bin_dir / "uv"
    uv_script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"log = {str(log_path)!r}\n"
        "with open(log, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'tool': 'uv', 'argv': sys.argv[1:]}) + '\\n')\n"
        "if sys.argv[1:] == ['--version']:\n"
        f"    print('uv {uv_version}')\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    uv_script.chmod(0o755)

    node_script = bin_dir / "node"
    node_script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "if sys.argv[1:] == ['--version']:\n"
        f"    print({node_version!r})\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    node_script.chmod(0o755)

    npm_script = bin_dir / "npm"
    npm_script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"log = {str(log_path)!r}\n"
        "with open(log, 'a', encoding='utf-8') as fh:\n"
        "    fh.write(json.dumps({'tool': 'npm', 'argv': sys.argv[1:]}) + '\\n')\n"
        "if sys.argv[1:] == ['--version']:\n"
        f"    print({npm_version!r})\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    npm_script.chmod(0o755)
    return log_path


def _sandbox_repo(tmp_path: Path) -> Path:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run(
        ["git", "init", "-b", "main"], cwd=sandbox, env=env, check=True, capture_output=True
    )
    for rel in (
        ".node-version",
        ".python-version",
        "scripts/setup.sh",
        "scripts/setup-guardrail-tools.sh",
        "scripts/install-guardrails.sh",
        "scripts/install_guardrails.py",
        "scripts/guardrails.py",
        ".githooks/pre-commit",
        ".githooks/commit-msg",
        ".githooks/pre-push",
        "python/fieldkit/name_check.py",
        "python/fieldkit/local_checks.py",
        "python/fieldkit/binaries.py",
        "python/fieldkit/schemas/binaries.v1.json",
        "toolchain/font-requirements.txt",
        "toolchain/runtime.json",
        "toolchain/runtime-3.13.json",
    ):
        src = REPO_ROOT / rel
        if src.exists():
            dst = sandbox / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    (sandbox / "scripts/install_gitleaks.py").write_text(
        "#!/usr/bin/env python3\nprint('PASS')\n", encoding="utf-8"
    )
    (sandbox / "scripts/check_runtime.py").write_text(
        "#!/usr/bin/env python3\nprint('PASS')\n", encoding="utf-8"
    )
    return sandbox


def test_setup_preserves_stranger_git_identity_and_accepts_uv_range(tmp_path: Path) -> None:
    sandbox = _sandbox_repo(tmp_path)
    bin_dir = tmp_path / "bin"
    log_path = _make_fake_bin(bin_dir, uv_version="0.10.10")
    env = {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path / "home"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "NODE_ENV": "production",
    }
    res = subprocess.run(
        ["sh", str(sandbox / "scripts/setup.sh"), "fullstack"],
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr

    local_cfg = subprocess.run(
        ["git", "-C", str(sandbox), "config", "--local", "--list"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.lower()
    assert "user.name=" not in local_cfg
    assert "user.email=" not in local_cfg
    assert "core.hookspath=" not in local_cfg

    calls = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    npm_ci = [c for c in calls if c["tool"] == "npm" and c["argv"][:1] == ["ci"]]
    assert npm_ci and "--include=dev" in npm_ci[0]["argv"]

    # Out-of-range uv prints cause + fix
    bad_bin = tmp_path / "bad-bin"
    _make_fake_bin(bad_bin, uv_version="0.8.4")
    bad_res = subprocess.run(
        ["sh", str(sandbox / "scripts/setup.sh"), "python"],
        cwd=sandbox,
        env={**env, "PATH": str(bad_bin)},
        capture_output=True,
        text=True,
    )
    out = bad_res.stdout + bad_res.stderr
    assert bad_res.returncode != 0 and "FAIL:" in out and "Fix:" in out and "0.8.4" in out
    assert (REPO_ROOT / "scripts/maintainer-setup.sh").is_file()


def test_host_guard_local_toml_absent_is_disabled_with_message_and_present_is_enforced(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from shadow_replay.runner.guard import HostSafetyGuard, load_host_guard_config

    example_path = REPO_ROOT / "host-guard.example.toml"
    assert example_path.is_file(), "host-guard.example.toml missing"
    raw_example = example_path.read_text(encoding="utf-8")
    parsed = tomllib.loads(raw_example)
    assert parsed["guard"]["enabled"] is False
    assert parsed["maintenance_window"]["start"] == "HH:MM"
    assert parsed["maintenance_window"]["end"] == "HH:MM"
    assert parsed["maintenance_window"]["timezone"] == "Area/Location"
    assert not re.search(r"\b\d{1,2}:\d{2}\b", raw_example)
    assert "host-guard.local.toml" in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")

    # 1. Absent host-guard.local.toml -> disabled with clear message
    absent_cfg = load_host_guard_config(root=tmp_path)
    assert absent_cfg.enabled is False
    assert absent_cfg.disabled_reason is not None and "disabled" in absent_cfg.disabled_reason
    absent_guard = HostSafetyGuard.from_config(
        absent_cfg,
        now_fn=lambda: dt.datetime(2026, 6, 15, 13, 30, tzinfo=dt.UTC),
        mem_available_fn=lambda: 1024,
        measured_max_ticket_seconds=600.0,
    )
    assert "disabled" in absent_guard.status_message()
    assert absent_guard.check_boundary() is None
    assert absent_guard.check_mid_ticket() is None

    # CLI `shadow-replay guard --check-only` without host-guard.local.toml reports disabled message
    orig_cwd = Path.cwd()
    try:
        os.chdir(tmp_path)
        rc = cli_main(["guard", "--check-only"])
    finally:
        os.chdir(orig_cwd)
    assert rc == 0
    cli_payload = json.loads(capsys.readouterr().out)
    assert cli_payload["clear"] is True
    assert cli_payload["enabled"] is False
    assert "disabled" in cli_payload["message"]

    # 2. Present host-guard.local.toml -> enforced (synthetic window 13:15-14:45 Europe/London)
    local_cfg_path = tmp_path / "host-guard.local.toml"
    pause_path = tmp_path / "pause.signal"
    local_cfg_path.write_text(
        "[guard]\n"
        "enabled = true\n"
        f"pause_signal_file = {str(pause_path)!r}\n"
        "min_mem_available_mib = 4096\n\n"
        "[maintenance_window]\n"
        "enabled = true\n"
        'timezone = "Europe/London"\n'
        'start = "13:15"\n'
        'end = "14:45"\n',
        encoding="utf-8",
    )
    present_cfg = load_host_guard_config(root=tmp_path)
    assert present_cfg.enabled is True
    tz = ZoneInfo("Europe/London")

    active_guard = HostSafetyGuard.from_config(
        present_cfg,
        now_fn=lambda: dt.datetime(2026, 6, 15, 13, 30, tzinfo=tz),
        mem_available_fn=lambda: 8192 * 1024 * 1024,
    )
    assert active_guard.check_boundary() == "maintenance_window"
    assert active_guard.check_mid_ticket() == "maintenance_window"

    margin_guard = HostSafetyGuard.from_config(
        present_cfg,
        now_fn=lambda: dt.datetime(2026, 6, 15, 13, 14, 30, tzinfo=tz),
        mem_available_fn=lambda: 8192 * 1024 * 1024,
        measured_max_ticket_seconds=60.0,
    )
    assert margin_guard.check_boundary() == "maintenance_window"
    assert margin_guard.check_mid_ticket() is None

    low_mem_guard = HostSafetyGuard.from_config(
        present_cfg,
        now_fn=lambda: dt.datetime(2026, 6, 15, 10, 0, tzinfo=tz),
        mem_available_fn=lambda: 2048 * 1024 * 1024,
    )
    assert low_mem_guard.check_boundary() == "low_memory"

    pause_path.write_text("pause\n", encoding="utf-8")
    sig_guard = HostSafetyGuard.from_config(
        present_cfg,
        now_fn=lambda: dt.datetime(2026, 6, 15, 10, 0, tzinfo=tz),
        mem_available_fn=lambda: 8192 * 1024 * 1024,
    )
    assert sig_guard.check_boundary() == "pause_signal"


def test_public_tree_contains_zero_private_schedule_literals() -> None:
    guard_src = (REPO_ROOT / "src/shadow_replay/runner/guard.py").read_text(encoding="utf-8")
    assert "ZoneInfo(" not in guard_src.split("def load_host_guard_config", 1)[0]
    assert "MIN_MEM_AVAILABLE_BYTES" not in guard_src

    for rel in (
        "README.md",
        "docs/architecture.md",
        "docs/adr/004-three-model-comparison-and-commitments.md",
        "src/shadow_replay/cli.py",
        "src/shadow_replay/runner/guard.py",
        "src/shadow_replay/runner/run.py",
        "tests/test_slice7_pilot_guard.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert not re.search(r"\b0[0-5]:\d{2}[–-]0[0-5]:\d{2}\b", text), (
            f"Hardcoded overnight schedule range found in {rel}"
        )
        assert "America/" not in text, f"North American IANA timezone found in {rel}"
