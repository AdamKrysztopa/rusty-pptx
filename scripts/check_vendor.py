#!/usr/bin/env python3
"""Check that vendor/skrifa is skrifa 0.50.0 from crates.io plus the committed patch.

    check_vendor.py                 verify: crate checksum, the patch applies cleanly,
                                    and the result equals vendor/skrifa file for file
    check_vendor.py --write-patch   regenerate vendor/skrifa-freetype-2.14.3.patch
                                    from the current vendor/skrifa tree

The crate comes from the Cargo registry cache when present, otherwise from
static.crates.io; either way its sha256 must match the pinned checksum before it is
unpacked (tarfile `data` filter, into a throwaway directory).
"""

from __future__ import annotations

import argparse
import filecmp
import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
VENDOR = REPO / "vendor" / "skrifa"
PATCH = REPO / "vendor" / "skrifa-freetype-2.14.3.patch"
CRATE = "skrifa-0.50.0"
URL = f"https://static.crates.io/crates/skrifa/{CRATE}.crate"
SHA256 = "e85ba678a6023a063d0a78c8770f1c166674ef46af13523d05eff67430f79dfe"


def crate_bytes() -> bytes:
    home = pathlib.Path(os.environ.get("CARGO_HOME", pathlib.Path.home() / ".cargo"))
    for cached in sorted(home.glob(f"registry/cache/*/{CRATE}.crate")):
        data = cached.read_bytes()
        if hashlib.sha256(data).hexdigest() == SHA256:
            return data
    with urllib.request.urlopen(URL, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise SystemExit(f"{URL} does not match the pinned sha256")
    return data


EXTRACT_FILTER = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}


def unpack(data: bytes, into: pathlib.Path) -> pathlib.Path:
    archive = into / f"{CRATE}.crate"
    archive.write_bytes(data)
    with tarfile.open(archive) as tar:
        tar.extractall(into, **EXTRACT_FILTER)
    return into / CRATE


def files(root: pathlib.Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def differences(a: pathlib.Path, b: pathlib.Path) -> list[str]:
    fa, fb = files(a), files(b)
    out = [f"only in the patched crate: {p}" for p in sorted(fa - fb)]
    out += [f"only in the vendored tree: {p}" for p in sorted(fb - fa)]
    out += [
        f"differs: {p}"
        for p in sorted(fa & fb)
        if not filecmp.cmp(a / p, b / p, shallow=False)
    ]
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-patch", action="store_true")
    parser.add_argument("--vendor", type=pathlib.Path, default=VENDOR)
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)
        pristine = unpack(crate_bytes(), tmp)
        if args.write_patch:
            shutil.copytree(pristine, tmp / "a")
            shutil.copytree(
                args.vendor, tmp / "b", ignore=shutil.ignore_patterns("target")
            )
            diff = subprocess.run(
                ["git", "diff", "--no-index", "--no-color", "--no-prefix", "a", "b"],
                cwd=tmp,
                check=False,
                capture_output=True,
            )
            if diff.returncode not in (0, 1):
                raise SystemExit(diff.stderr.decode())
            PATCH.write_bytes(diff.stdout)
            print(f"wrote {PATCH.relative_to(REPO)}")
            return 0
        applied = subprocess.run(
            ["git", "apply", "-p1", "--whitespace=nowarn", str(PATCH)],
            cwd=pristine,
            check=False,
            capture_output=True,
            text=True,
        )
        if applied.returncode != 0:
            print(f"patch does not apply: {applied.stderr}", file=sys.stderr)
            return 1
        problems = differences(pristine, args.vendor)
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
