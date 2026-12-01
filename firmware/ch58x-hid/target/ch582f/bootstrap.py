#!/usr/bin/env python3
"""Fetch the pinned WCH SDK and SHA256-verified Linux x86-64 toolchain."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "dependencies.json").read_text())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=HERE.parents[1] / ".deps")
    args = parser.parse_args()
    dest = args.dest.resolve()
    dest.mkdir(parents=True, exist_ok=True)
    sdk = dest / "ch583"
    if not sdk.exists():
        subprocess.run(["git", "init", str(sdk)], check=True)
        subprocess.run(["git", "-C", str(sdk), "remote", "add", "origin", LOCK["sdk_repository"]], check=True)
        subprocess.run(["git", "-C", str(sdk), "fetch", "--depth=1", "origin", LOCK["sdk_commit"]], check=True)
        subprocess.run(["git", "-C", str(sdk), "checkout", "--detach", LOCK["sdk_commit"]], check=True)
    commit = subprocess.check_output(["git", "-C", str(sdk), "rev-parse", "HEAD"], text=True).strip()
    if commit != LOCK["sdk_commit"]:
        raise SystemExit("Existing SDK checkout differs from the lock; choose an empty dependency directory.")
    archive = dest / LOCK["toolchain_archive"]
    if not archive.exists():
        temporary = archive.with_suffix(".part")
        with urllib.request.urlopen(LOCK["toolchain_url"], timeout=60) as source, temporary.open("wb") as out:
            while block := source.read(1024 * 1024):
                out.write(block)
        temporary.replace(archive)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != LOCK["toolchain_sha256"]:
        raise SystemExit("Toolchain archive SHA256 mismatch; do not use it.")
    toolchain = dest / LOCK["toolchain_directory"]
    if not toolchain.exists():
        with tarfile.open(archive) as source:
            source.extractall(dest, filter="data")
    print(f"WCH_SDK_ROOT={sdk}")
    print(f"WCH_TOOLCHAIN_DIR={toolchain}")


if __name__ == "__main__":
    main()
