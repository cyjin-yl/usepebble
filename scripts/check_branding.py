#!/usr/bin/env python3
"""Check product names and paths; original license/provenance are preserved."""

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
HISTORICAL = {"LICENSE", "CREDITS.md"}
OLD = "air" + "kvm"


def main() -> int:
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    ).decode().split("\0")
    failures = []
    for name in set(paths) - {""}:
        path = ROOT / name
        if not path.is_file() or name in HISTORICAL:
            continue
        if OLD in name.lower():
            failures.append(f"{name}: legacy product path")
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeError:
            continue
        for number, line in enumerate(content.splitlines(), 1):
            if OLD in line.lower():
                failures.append(f"{name}:{number}: legacy product text")
    if failures:
        print("\n".join(sorted(failures)), file=sys.stderr)
        return 1
    print("Pebble branding: source text and filenames passed; historical license and provenance retained.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
