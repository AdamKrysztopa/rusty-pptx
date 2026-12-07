#!/usr/bin/env python3
"""Fetch, pin and screen the external deck corpus (tests/corpus/external).

    uv run python scripts/fetch_external_corpus.py            # download what the manifest lists
    uv run python scripts/fetch_external_corpus.py --verify   # check the hashes, no network
    uv run python scripts/fetch_external_corpus.py --update   # rewrite the manifest from the pins

The decks are untrusted: this process only hashes their bytes. Whatever opens one runs in
scripts/screen_external_deck.py, a child of its own. `--update` needs .venv-oracle.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
CORPUS = REPO / "tests" / "corpus" / "external"
SCREENER = REPO / "scripts" / "screen_external_deck.py"
GITHUB_API = "https://api.github.com"
API = GITHUB_API
RAW = "https://raw.githubusercontent.com"
USER_AGENT = "rusty-pptx-corpus-fetch"
SUFFIXES = (".pptx", ".pptm", ".potx", ".potm", ".ppsx", ".ppsm", ".ppam")
PER_FILE_CAP = 50 * 2**20
TOTAL_CAP = 300 * 2**20
API_REPLY_CAP = 64 * 2**20
SCREEN_TIMEOUT = 60
DOWNLOADS = 8


class CorpusError(Exception):
    pass


@dataclass(frozen=True)
class Source:
    id: str
    repo: str
    commit: str
    roots: tuple[str, ...]
    license: str
    license_path: str
    attribution: str


SOURCES = (
    Source(
        "poi",
        "apache/poi",
        "2e87c6f045a251a5687016b3d1726ff55996195b",
        ("test-data/slideshow",),
        "Apache-2.0",
        "legal/LICENSE",
        "Apache POI. Copyright 2003-2026 The Apache Software Foundation. This product "
        "includes software developed at The Apache Software Foundation "
        "(https://www.apache.org/).",
    ),
    Source(
        "libreoffice",
        "LibreOffice/core",
        "f208a0be42f3ed0b35ffc7b6236d2bc3d59eeb44",
        ("sd/qa/unit",),
        "MPL-2.0",
        "COPYING.MPL",
        "LibreOffice contributors. Subject to the terms of the Mozilla Public License, "
        "v. 2.0 (https://mozilla.org/MPL/2.0/).",
    ),
    Source(
        "open-xml-sdk",
        "dotnet/Open-XML-SDK",
        "431ab05cf160248cc3885a4a766026d4f8243792",
        ("",),
        "MIT",
        "LICENSE",
        "Copyright (c) .NET Foundation and Contributors.",
    ),
)


def get(url: str, cap: int) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in (1, 2, 3):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = response.read(cap + 1)
            break
        except urllib.error.HTTPError as error:
            if error.code < 500 or attempt == 3:
                raise
        except OSError:
            if attempt == 3:
                raise
        time.sleep(attempt)
    if len(data) > cap:
        raise CorpusError(f"{url} is longer than {cap} bytes")
    return data


def api(path: str):
    try:
        return json.loads(get(f"{API}/{path}", API_REPLY_CAP))
    except urllib.error.HTTPError as error:
        limited = error.code in (403, 429)
        if not (limited and API == GITHUB_API and shutil.which("gh")):
            raise
    done = subprocess.run(["gh", "api", path], capture_output=True, check=True)
    return json.loads(done.stdout)


def listing(source: Source) -> list[tuple[str, int, str]]:
    """(path, size, git blob sha1) of every presentation file under the source's roots."""
    found = {}
    for root in source.roots:
        tree_sha, prefix = source.commit, ""
        if root:
            parent, _, name = root.rpartition("/")
            folder = f"/{urllib.parse.quote(parent)}" if parent else ""
            entries = api(f"repos/{source.repo}/contents{folder}?ref={source.commit}")
            shas = [
                e["sha"] for e in entries if e["name"] == name and e["type"] == "dir"
            ]
            if not shas:
                raise CorpusError(f"{source.repo} has no folder {root}")
            tree_sha, prefix = shas[0], f"{root}/"
        tree = api(f"repos/{source.repo}/git/trees/{tree_sha}?recursive=1")
        if tree["truncated"]:
            raise CorpusError(f"{source.repo}: the listing of {root!r} is truncated")
        for entry in tree["tree"]:
            path = prefix + entry["path"]
            plain = entry["type"] == "blob" and entry["mode"] != "120000"
            if plain and path.lower().endswith(SUFFIXES):
                found[path] = (path, entry["size"], entry["sha"])
    if not found:
        raise CorpusError(f"{source.repo}: no presentation files under {source.roots}")
    return [found[path] for path in sorted(found)]


def local_path(corpus: pathlib.Path, source: str, path: str) -> pathlib.Path:
    parts = path.split("/")
    unsafe = any(
        part in ("", ".", "..") or set(part) & set("\\:\0") for part in [source, *parts]
    )
    if unsafe or "/" in source or not path.lower().endswith(SUFFIXES):
        raise CorpusError(f"refusing the path {source!r} / {path!r}")
    return corpus.joinpath(source, *parts)


def sha256_of(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def write_atomic(target: pathlib.Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    partial.write_bytes(data)
    os.replace(partial, target)


def in_parallel(job, items: list) -> list[str]:
    """Every failure, not only the first one."""
    failures = []
    with concurrent.futures.ThreadPoolExecutor(DOWNLOADS) as pool:
        running = {pool.submit(job, item): item for item in items}
        for done in concurrent.futures.as_completed(running):
            try:
                done.result()
            except (CorpusError, OSError) as error:
                failures.append(f"{running[done]['id']}: {error}")
    return sorted(failures)


def screen(path: pathlib.Path, python: pathlib.Path) -> dict:
    """`producer`, `traits` and `screen` of one deck, from a watched child."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from tests import child_watch

    verdict = child_watch.run(
        [str(python), "-I", str(SCREENER), str(path)], SCREEN_TIMEOUT
    )
    report: dict = {}
    for line in verdict.stdout.splitlines():
        if line.startswith("{") and line.endswith("}"):
            report.update(json.loads(line))
    if verdict.kind == "hang":
        report["screen"] = {"result": "timeout"}
    elif verdict.kind == "memory":
        report["screen"] = {"result": "memory"}
    elif verdict.kind == "crash":
        report["screen"] = {
            "result": "python_pptx_error",
            "exception": "Crash",
            "message": f"killed by signal {-verdict.code}",
        }
    elif verdict.kind != "ok" or "screen" not in report:
        raise CorpusError(
            f"the screener failed on {path.name} ({verdict.kind}): {verdict.stderr[-800:]}"
        )
    report.setdefault("producer", "unknown")
    if "traits" not in report:
        report.update(traits=[], traits_unread=True)
    return report


def toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        clean = value.encode("utf-8", "replace").decode("utf-8")
        return json.dumps(clean, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, list):
        return "[" + ", ".join(map(toml_value, value)) + "]"
    inner = ", ".join(f"{key} = {toml_value(item)}" for key, item in value.items())
    return "{ " + inner + " }"


def manifest_text(files: list[dict], skipped: list[dict]) -> str:
    lines = [
        "# Generated by scripts/fetch_external_corpus.py --update; do not edit by hand.\n"
    ]

    def table(header: str, row: dict) -> None:
        lines.append(f"\n{header}\n")
        lines.extend(f"{key} = {toml_value(value)}\n" for key, value in row.items())

    for source in SOURCES:
        blob = f"https://github.com/{source.repo}/blob/{source.commit}"
        table(
            f"[sources.{source.id}]",
            {
                "repo": source.repo,
                "commit": source.commit,
                "license": source.license,
                "license_url": f"{blob}/{source.license_path}",
                "attribution": source.attribution,
            },
        )
    for row in files:
        table("[[file]]", row)
    for row in skipped:
        table("[[skipped]]", row)
    return "".join(lines)


def over_cap(size: int, total: int) -> str | None:
    if size > PER_FILE_CAP:
        return f"over the per-file cap of {PER_FILE_CAP} bytes"
    if total + size > TOTAL_CAP:
        return f"over the total cap of {TOTAL_CAP} bytes"
    return None


def update(corpus: pathlib.Path, python: pathlib.Path) -> int:
    files, skipped, blobs, total = [], [], {}, 0
    for source in SOURCES:
        for path, size, blob in listing(source):
            row = {
                "id": f"{source.id}/{path}",
                "source": source.id,
                "repo": source.repo,
                "commit": source.commit,
                "path": path,
                "url": f"{RAW}/{source.repo}/{source.commit}/{urllib.parse.quote(path)}",
            }
            reason = over_cap(size, total)
            if reason:
                skipped.append({**row, "size": size, "reason": reason})
                continue
            total += size
            blobs[row["id"]] = blob
            files.append({**row, "sha256": "", "size": size, "license": source.license})

    def download(row: dict) -> None:
        target = local_path(corpus, row["source"], row["path"])
        data = target.read_bytes() if target.is_file() else None
        if data is None or blob_sha(data) != blobs[row["id"]]:
            data = get(row["url"], row["size"])
            if blob_sha(data) != blobs[row["id"]]:
                raise CorpusError("the download is not the blob of the pinned commit")
            write_atomic(target, data)
        row["sha256"] = hashlib.sha256(data).hexdigest()

    failures = in_parallel(download, files)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    for number, row in enumerate(files, 1):
        report = screen(local_path(corpus, row["source"], row["path"]), python)
        row.update(report)
        if number % 100 == 0:
            print(f"screened {number}/{len(files)}", flush=True)
    write_atomic(
        corpus / "manifest.toml", manifest_text(files, skipped).encode("utf-8")
    )
    print(f"{len(files)} files, {total} bytes, {len(skipped)} skipped")
    return 0


def load(corpus: pathlib.Path) -> dict:
    manifest = corpus / "manifest.toml"
    if not manifest.is_file():
        raise CorpusError(f"{manifest} is missing")
    return tomllib.loads(manifest.read_text("utf-8"))


def matches(target: pathlib.Path, row: dict) -> bool:
    return target.is_file() and sha256_of(target) == row["sha256"]


def fetch(corpus: pathlib.Path) -> int:
    rows = load(corpus).get("file", [])
    wanted = [
        row
        for row in rows
        if not matches(local_path(corpus, row["source"], row["path"]), row)
    ]

    def download(row: dict) -> None:
        data = get(row["url"], row["size"])
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise CorpusError("sha256 of the download differs from the manifest")
        write_atomic(local_path(corpus, row["source"], row["path"]), data)

    failures = in_parallel(download, wanted)
    if failures:
        print("\n".join(failures), file=sys.stderr)
        return 1
    print(f"downloaded {len(wanted)} of {len(rows)} files")
    return 0


def verify(corpus: pathlib.Path) -> list[str]:
    manifest = load(corpus)
    rows = manifest.get("file", [])
    if not rows:
        return ["the manifest lists no files"]
    problems, listed = [], set()
    for row in rows:
        target = local_path(corpus, row["source"], row["path"])
        listed.add(target)
        if not target.is_file():
            problems.append(f"missing: {row['id']}")
        elif not matches(target, row):
            problems.append(f"modified: {row['id']}")
    for source in manifest["sources"]:
        for found in sorted((corpus / source).rglob("*")):
            if found.is_file() and found not in listed and found.name != ".DS_Store":
                problems.append(f"unlisted: {found.relative_to(corpus).as_posix()}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--update", action="store_true")
    parser.add_argument("--root", type=pathlib.Path, default=CORPUS)
    args = parser.parse_args(argv)
    corpus = args.root.resolve()
    try:
        if args.update:
            sys.path.insert(0, str(REPO / "scripts"))
            import oracle_envs

            python = oracle_envs.venv_python(oracle_envs.ORACLE_VENV)
            return update(corpus, python)
        if args.verify:
            problems = verify(corpus)
            for problem in problems:
                print(problem, file=sys.stderr)
            if problems:
                print(f"{len(problems)} corpus problem(s)", file=sys.stderr)
                return 1
            print("the external corpus matches the manifest")
            return 0
        return fetch(corpus)
    except CorpusError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
