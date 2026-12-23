#!/usr/bin/env python3
"""Check the loaded runtime and exercise SQLite; retain the local probe database."""

import argparse
import json
import platform
import sqlite3
import sys
import tempfile
from pathlib import Path


def probe(pin: Path) -> dict[str, object]:
    expected = json.loads(pin.read_text())
    if (
        platform.python_version() != expected["python"]
        or expected["python_build_marker"] not in sys.version
    ):
        raise ValueError("interpreter build differs")
    folder = Path(tempfile.mkdtemp(prefix="field-kit-runtime-"))
    database = folder / "probe.db"
    with sqlite3.connect(database, isolation_level=None) as connection:
        options = sorted(row[0] for row in connection.execute("PRAGMA compile_options"))
        source = connection.execute("SELECT sqlite_source_id()").fetchone()[0]
        if sqlite3.sqlite_version != expected["sqlite"] or source != expected["sqlite_source_id"]:
            raise ValueError("loaded SQLite differs")
        if not set(expected["required_compile_options"]).issubset(options):
            raise ValueError("required compile option missing")
        if connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            raise ValueError("WAL unavailable")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("PRAGMA foreign_keys=ON")
        if (
            connection.execute("PRAGMA synchronous").fetchone()[0] != 2
            or connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1
        ):
            raise ValueError("transaction settings differ")
        connection.execute("CREATE VIRTUAL TABLE search USING fts5(text)")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT INTO search VALUES ('synthetic searchable example')")
        connection.execute("COMMIT")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT INTO search VALUES ('rolled back')")
        connection.execute("ROLLBACK")
    with sqlite3.connect(database) as reopened:
        if (
            reopened.execute(
                "SELECT count(*) FROM search WHERE search MATCH 'synthetic'"
            ).fetchone()[0]
            != 1
            or reopened.execute("SELECT count(*) FROM search").fetchone()[0] != 1
        ):
            raise ValueError("WAL persistence or rollback failed")
    return {
        "python": platform.python_version(),
        "build": sys.version,
        "platform": platform.system(),
        "sqlite": sqlite3.sqlite_version,
        "sqlite_source_id": source,
        "compile_options": options,
        "fts5": True,
        "wal": True,
        "commit_reopen": True,
        "rollback": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pin", type=Path, default=Path("toolchain/runtime.json"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        receipt = probe(args.pin)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(receipt, indent=2) + "\n")
        print("PASS")
        return 0
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        print(
            f"FAIL: {error}. Fix: run 'scripts/setup.sh' to install the pinned standalone Python "
            f"runtime matching {args.pin}."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
