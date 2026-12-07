#!/usr/bin/env python3
"""Fail when third-party material in the repository lacks its licence.

    uv run python scripts/check_notices.py [--root DIR]

The inventory is declared in LICENSES/SOURCES.toml, one `[[source]]` per origin: `name`,
`kind` (port, copy, vendored, asset, font), `files` (paths or globs), `license_file`, `spdx`,
and for a third-party text the `url` it was copied from and its `sha256`
(`generated = "<script>"` instead for a generated one). An FTL source also names a `notice`,
the shipped file with the attribution that licence asks for. A header that claims a port is covered
only by a source that names the file itself: a glob would cover a port nobody declared.
"""

from __future__ import annotations

import argparse
import hashlib
import pathlib
import re
import subprocess
import sys

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
INVENTORY = "LICENSES/SOURCES.toml"
KINDS = ("port", "copy", "vendored", "asset", "font")
REQUIRED = ("name", "kind", "files", "license_file", "spdx")
PROJECTS = (
    "libxml2|libwebp|libzstd|libpng|libavif|liblzma|lxml|CPython|Pillow|FreeType|HarfBuzz|"
    "XlsxWriter"
)
CLAIM = re.compile(
    r"\bport(?:s|ed)?\s+(?:of|from)\b|\bported\b"
    r"|\b(?:adapted|derived|copied|translated|transcribed)\s+from\b"
    rf"|\bports?\s+(?:the\s+)?(?:{PROJECTS})\b",
    re.IGNORECASE,
)
BASED_ON = re.compile(r"\bbased\s+on\b", re.IGNORECASE)
SOURCE_ROOTS = ("crates", "python", "vendor")
SOURCE_SUFFIXES = (".rs", ".py", ".pyi", ".c", ".h")
FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc", ".woff", ".woff2", ".pfb", ".bdf")
SKIPPED_DIRS = {".git", "target", "dist", "node_modules", "__pycache__"}
# FTL section 2 asks this of a binary's documentation. FTL.TXT itself words it "part of the
# work", so shipping that file does not match.
FREETYPE_CREDIT = "based in part on the work of the FreeType Team"


def repository_files(root: pathlib.Path) -> list[str]:
    if (root / ".git").exists():
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others"]
            + ["--exclude-standard"],
            capture_output=True,
            check=True,
        ).stdout
        names = [n for n in listed.decode("utf-8").split("\0") if n]
        return sorted(n for n in names if (root / n).is_file())
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and not SKIPPED_DIRS.intersection(p.relative_to(root).parts)
    )


def glob_pattern(pattern: str) -> re.Pattern:
    """`**` crosses directories, `*` and `?` stay inside one."""
    out = []
    for token in re.split(r"(\*\*|\*|\?)", pattern):
        out.append({"**": ".*", "*": "[^/]*", "?": "[^/]"}.get(token, re.escape(token)))
    return re.compile("".join(out))


def matching(pattern: str, files: list[str]) -> set[str]:
    regex = glob_pattern(pattern)
    return {f for f in files if regex.fullmatch(f)}


def load_toml(path: pathlib.Path) -> dict:
    return tomllib.loads(path.read_text("utf-8"))


def problems(root: pathlib.Path) -> tuple[list[str], int]:
    if not (root / INVENTORY).is_file():
        return [f"{INVENTORY} does not exist"], 0
    sources = load_toml(root / INVENTORY).get("source", [])
    if not sources:
        return [f"{INVENTORY} declares no [[source]]"], 0
    found: list[str] = []
    files = repository_files(root)

    listed: set[str] = set()
    project = load_toml(root / "pyproject.toml").get("project", {})
    for entry in project.get("license-files", []):
        hits = matching(entry, files)
        if not hits:
            found.append(f"license-files entry {entry!r} matches no file")
        listed |= hits

    covered: set[str] = set()
    named: set[str] = set()
    vendored: set[str] = set()
    licences: set[str] = set()
    for source in sources:
        name = source.get("name", "<unnamed>")
        missing = [key for key in REQUIRED if not source.get(key)]
        if missing:
            found.append(f"{name}: missing {', '.join(missing)}")
            continue
        if source["kind"] not in KINDS:
            found.append(f"{name}: kind is one of {', '.join(KINDS)}")
        for entry in source["files"]:
            hits = matching(entry, files)
            if not hits:
                found.append(f"{name}: {entry} matches no file")
            covered |= hits
            if source["kind"] == "vendored":
                vendored |= hits
            if not set("*?") & set(entry):
                named |= hits
        if re.search(r"\bFTL\b", source["spdx"]):
            notice = source.get("notice")
            if not notice:
                found.append(
                    f"{name}: an FTL source names a notice that carries FreeType's "
                    "attribution (FTL section 2)"
                )
            else:
                licences.add(notice)
                if not (root / notice).is_file():
                    found.append(f"{name}: {notice} does not exist")
                else:
                    if notice not in listed:
                        found.append(f"{notice} is not in license-files")
                    words = " ".join((root / notice).read_text("utf-8").split())
                    if FREETYPE_CREDIT not in words:
                        found.append(
                            f"{name}: {notice} does not say the software is "
                            f"{FREETYPE_CREDIT}"
                        )
        licence = source["license_file"]
        licences.add(licence)
        path = root / licence
        if not path.is_file():
            found.append(f"{name}: {licence} does not exist")
            continue
        if licence not in listed:
            found.append(f"{licence} is not in license-files")
        if licence.startswith("LICENSES/") and not source.get("generated"):
            if not (source.get("url") and source.get("sha256")):
                found.append(
                    f"{name}: a third-party licence file records its url and sha256"
                )
            elif hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
                found.append(f"{name}: {licence} differs from the recorded sha256")

    for name in files:
        if name.startswith("LICENSES/") and name != INVENTORY:
            if name not in licences:
                found.append(f"{name} belongs to no source")
            if name not in listed:
                found.append(f"{name} is not in license-files")

    for name in files:
        top = name.split("/", 1)[0]
        if top in SOURCE_ROOTS and name.endswith(SOURCE_SUFFIXES):
            text = (root / name).read_text("utf-8", errors="replace")
            if CLAIM.search(text) and name not in named | vendored:
                found.append(f"{name} claims a port and no source names it")
            elif BASED_ON.search(text) and name not in covered:
                found.append(f"{name} says 'based on' and no source covers it")
        if name in covered:
            continue
        if "/templates/" in name and top in SOURCE_ROOTS:
            found.append(f"bundled template {name} is covered by no source")
        if top == "vendor":
            found.append(f"vendored file {name} is covered by no source")
        if name.lower().endswith(FONT_SUFFIXES):
            found.append(f"font {name} is covered by no source")

    copies = root / "contracts" / "value-type-copies.txt"
    if copies.is_file():
        for line in copies.read_text("utf-8").splitlines():
            line = line.split("#")[0].strip()
            if line:
                path = f"python/rusty_pptx/{line}"
                if path not in covered:
                    found.append(f"verbatim copy {path} is covered by no source")

    return list(dict.fromkeys(found)), len(sources)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--root", type=pathlib.Path, default=REPO)
    args = parser.parse_args(argv)
    found, count = problems(args.root.resolve())
    for line in found:
        print(line)
    if found:
        print(f"notices: {len(found)} problem(s)")
        return 1
    print(f"notices: {count} sources, all covered")
    return 0


if __name__ == "__main__":
    sys.exit(main())
