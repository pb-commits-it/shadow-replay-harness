#!/usr/bin/env python3
"""Install a digest-pinned scanner into this checkout only."""

import hashlib
import io
import json
import platform
import tarfile
import urllib.request
from pathlib import Path


def main() -> int:
    try:
        root = Path(__file__).resolve().parents[1]
        pins = json.loads((root / "toolchain/gitleaks.json").read_text())
        target = {("Linux", "x86_64"): "linux_x64", ("Darwin", "arm64"): "darwin_arm64"}[
            (platform.system(), platform.machine())
        ]
        filename = f"gitleaks_{pins['version']}_{target}.tar.gz"
        data = urllib.request.urlopen(
            f"https://github.com/gitleaks/gitleaks/releases/download/v{pins['version']}/{filename}"
        ).read()
        if hashlib.sha256(data).hexdigest() != pins["sha256"][filename]:
            raise ValueError("scanner checksum differs")
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            member = archive.getmember("gitleaks")
            if not member.isfile():
                raise ValueError("invalid scanner archive")
            stream = archive.extractfile(member)
            if stream is None:
                raise ValueError("missing scanner")
            binary = stream.read()
        output = root / ".toolchain/bin/gitleaks"
        output.parent.mkdir(parents=True, exist_ok=True)
        if output.exists() and output.read_bytes() != binary:
            raise ValueError("existing scanner differs")
        if not output.exists():
            output.write_bytes(binary)
        output.chmod(0o755)
        print("PASS")
        return 0
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        print(
            f"FAIL: could not install pinned gitleaks scanner ({error}). "
            "Fix: check network access to github.com/gitleaks/gitleaks and verify toolchain/gitleaks.json."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
