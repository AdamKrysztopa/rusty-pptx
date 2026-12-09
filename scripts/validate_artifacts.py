#!/usr/bin/env python3
"""Validate every .pptx named in an artifact manifest with three independent checkers.

The manifest is a text file with one artifact per line (relative paths resolve against the
manifest's directory; blank lines and `#` lines are ignored). A line is either `candidate`
or `candidate<TAB>oracle`, the latter naming the python-pptx output of the same scenario; a
trailing `<TAB>pages=N` (after an empty oracle field for a lone artifact) states the expected
page count. Each artifact must

  xml          re-parse with lxml in every XML part,
  sdk          open and validate with the Open XML SDK (tools/validator, `dotnet run`),
  libreoffice  convert to PDF headless in a fresh profile and a unique outdir, with a timeout;
               the PDF must be non-empty and have the pages the deck's visible slides give
               (one for a deck without slides), or the `pages=N` the manifest line states.

`--bundle DIR` instead copies the artifacts into DIR with a relative manifest, so one CI
job can hand them to another.

xml and libreoffice are absolute unless --match-oracle is given, which holds a pair to the
oracle's own verdict (for saves of damaged decks, where python-pptx's save is no more valid).
For the SDK, a pair fails only on issues present in the
candidate's file and absent from the oracle's, because upstream itself emits some (negative
c:axId in its chart writer); a lone path is checked against --sdk-baseline.

The run fails when the manifest holds fewer artifacts than --min-count, so an upstream step
that saved nothing cannot pass for a clean run.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import pathlib
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass

from lxml import etree

REPO = pathlib.Path(__file__).resolve().parent.parent
VALIDATOR = REPO / "tools" / "validator"
CHECKS = ("xml", "sdk", "libreoffice")
XML_SUFFIXES = (".xml", ".rels", ".vml")
PAGES_FIELD = "pages="
OFFICE_DOCUMENT = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
NS_PML = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
PDF_TOKEN = re.compile(
    rb"%[^\r\n]*|<<|>>|<[^>]*>|[\[\]()]|/?[^\x00\t\n\f\r ()<>\[\]{}/%]+"
)
PDF_STRING_DELIMITER = re.compile(rb"\\[\s\S]|[()]")
PDF_STREAM_END = re.compile(rb"[\r\n]endstream[\x00\t\n\f\r ]+endobj\b")
PDF_NAME_ESCAPE = re.compile(rb"#([0-9a-fA-F]{2})")


@dataclass(frozen=True)
class Artifact:
    path: pathlib.Path
    oracle: pathlib.Path | None = None
    pages: int | None = None


def read_artifacts(manifest: pathlib.Path) -> list[Artifact]:
    def resolve(text: str) -> pathlib.Path:
        item = pathlib.Path(text.strip())
        return item if item.is_absolute() else manifest.parent / item

    artifacts = []
    for line in manifest.read_text("utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        candidate, *rest = line.split("\t")
        oracle, pages = None, None
        for field in rest:
            if field.startswith(PAGES_FIELD):
                pages = int(field[len(PAGES_FIELD) :])
            elif field.strip():
                oracle = resolve(field)
        artifacts.append(Artifact(resolve(candidate), oracle, pages))
    return artifacts


def read_manifest(path: pathlib.Path) -> list[pathlib.Path]:
    return [artifact.path for artifact in read_artifacts(path)]


def assert_counts(paths: list[pathlib.Path], min_count: int) -> list[str]:
    if len(paths) < max(min_count, 1):
        return [
            f"manifest lists {len(paths)} artifact(s), expected at least {max(min_count, 1)}"
        ]
    return []


def check_xml(path: pathlib.Path) -> list[str]:
    from lxml import etree

    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as error:
        return [f"not a zip: {error}"]
    problems = []
    with archive:
        for info in archive.infolist():
            if not info.filename.lower().endswith(XML_SUFFIXES):
                continue
            try:
                etree.fromstring(archive.read(info))
            except etree.XMLSyntaxError as error:
                problems.append(f"{info.filename}: {error}")
    return problems


TOOL_FAILURE = "VALIDATOR-FAILURE: "


def is_tool_failure(issue: str) -> bool:
    return issue.startswith(TOOL_FAILURE)


def parse_sdk_output(text: str) -> dict[str, list[str]]:
    results = {}
    for line in text.splitlines():
        if not line.startswith("{"):
            continue
        record = json.loads(line)
        results[record["path"]] = [
            TOOL_FAILURE + f"{e['description']}"
            if e["id"] == "open"
            else f"{e['id']} {e.get('part') or ''} {e.get('node') or ''}: {e['description']}".replace(
                "  ", " "
            )
            for e in record["errors"]
        ]
    return results


def sdk_signature(issue: str) -> str:
    return issue.split(": ", 1)[0]


def apply_baseline(
    name: str, issues: list[str], baseline: dict[str, list[str]]
) -> list[str]:
    known = set(baseline.get(name, []))
    return [i for i in issues if is_tool_failure(i) or sdk_signature(i) not in known]


def check_sdk(paths: list[pathlib.Path], timeout: int) -> dict[str, list[str]]:
    if not shutil.which("dotnet"):
        raise RuntimeError("dotnet is not installed")
    with tempfile.TemporaryDirectory(prefix="validator-list-") as scratch:
        listing = pathlib.Path(scratch) / "list.txt"
        listing.write_text("\n".join(str(p.resolve()) for p in paths) + "\n", "utf-8")
        cmd = ["dotnet", "run", "--project", str(VALIDATOR), "-c", "Release"]
        cmd += ["--no-launch-profile", "--", str(listing)]
        done = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
    if done.returncode != 0:
        raise RuntimeError(f"validator exited {done.returncode}: {done.stderr[-500:]}")
    results = parse_sdk_output(done.stdout)
    for path in paths:
        results.setdefault(
            str(path.resolve()), [TOOL_FAILURE + "no result for this file"]
        )
    return results


def soffice_command(
    soffice: str | list[str],
    source: pathlib.Path,
    outdir: pathlib.Path,
    profile: pathlib.Path,
) -> list[str]:
    return [
        *([soffice] if isinstance(soffice, str) else soffice),
        "--headless",
        "--norestore",
        "--nolockcheck",
        f"-env:UserInstallation={profile.resolve().as_uri()}",
        "--convert-to",
        "pdf",
        "--outdir",
        str(outdir),
        str(source),
    ]


def find_soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def pdf_page_count(data: bytes) -> int:
    """Pages of a PDF that keeps its page objects in the file body, as LibreOffice writes it."""
    count = depth = offset = 0
    previous = None
    while (match := PDF_TOKEN.search(data, offset)) is not None:
        token = match[0]
        offset = match.end()
        if token.startswith(b"%"):
            continue
        if token == b"(":
            nesting = 1
            for delimiter in PDF_STRING_DELIMITER.finditer(data, offset):
                nesting += (delimiter[0] == b"(") - (delimiter[0] == b")")
                if nesting == 0:
                    offset = delimiter.end()
                    break
            else:
                raise ValueError("the pdf has an unterminated string")
        elif token == b"stream" and previous == b">>":
            end = PDF_STREAM_END.search(data, offset)
            if end is None:
                raise ValueError("the pdf has an unterminated stream")
            offset = end.end()
        elif token in (b"<<", b"["):
            depth += 1
        elif token in (b">>", b"]"):
            depth -= 1
        elif token.startswith(b"/"):
            token = PDF_NAME_ESCAPE.sub(
                lambda match: bytes.fromhex(match[1].decode()), token
            )
            if previous == b"/Type":
                if token == b"/ObjStm":
                    raise ValueError(
                        "the pdf keeps objects in an object stream; count it with a reader"
                    )
                if depth == 1 and token == b"/Page":
                    count += 1
        previous = token
    return count


def _related(archive: zipfile.ZipFile, source: str) -> dict[str, tuple[str, str]]:
    """rId -> (type, part name) of the internal relationships of `source` ("" for the package)."""
    directory, name = posixpath.split(source)
    rels = (
        posixpath.join(directory, "_rels", f"{name}.rels") if source else "_rels/.rels"
    )
    root = etree.fromstring(archive.read(rels))
    found = {}
    for rel in root.iter(f"{{{NS_RELS}}}Relationship"):
        if rel.get("TargetMode") == "External":
            continue
        target = rel.get("Target")
        if target is None:
            raise ValueError(f"{rels}: relationship {rel.get('Id')!r} has no Target")
        part = (
            target.lstrip("/")
            if target.startswith("/")
            else posixpath.normpath(posixpath.join(directory, target))
        )
        found[rel.get("Id")] = (rel.get("Type"), part)
    return found


def expected_pages(path: pathlib.Path) -> int:
    """Pages LibreOffice prints for a deck: its visible slides, and one blank page for none.

    Raises ValueError for a package whose slide list cannot be followed."""
    try:
        with zipfile.ZipFile(path) as archive:
            (presentation,) = [
                part
                for kind, part in _related(archive, "").values()
                if kind == OFFICE_DOCUMENT
            ]
            rels = _related(archive, presentation)
            tree = etree.fromstring(archive.read(presentation))
            visible = 0
            for entry in tree.iter(f"{{{NS_PML}}}sldId"):
                slide = rels[entry.get(f"{{{NS_R}}}id")][1]
                show = etree.fromstring(archive.read(slide)).get("show")
                visible += show not in ("0", "false")
    except (zipfile.BadZipFile, KeyError, ValueError, etree.XMLSyntaxError) as error:
        raise ValueError(
            f"cannot follow the slide list of {path.name}: {error!r}"
        ) from error
    return max(visible, 1)


def convert_pdf(
    path: pathlib.Path,
    soffice: str | list[str] | None,
    timeout: int,
    root: pathlib.Path,
) -> tuple[pathlib.Path | None, list[str]]:
    """Convert `path` to a PDF under `root`, a directory only this call uses: a fresh profile
    and a fresh outdir, so no run reads another's settings or output."""
    if not soffice:
        return None, [TOOL_FAILURE + "soffice is not installed"]
    outdir = root / "out"
    outdir.mkdir()
    cmd = soffice_command(soffice, path.resolve(), outdir, root / "profile")
    group = {"start_new_session": True} if os.name != "nt" else {}
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **group
        )
    except OSError as error:
        return None, [TOOL_FAILURE + f"soffice did not start: {error}"]
    try:
        proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        proc.communicate()
        return None, [TOOL_FAILURE + f"libreoffice timed out after {timeout}s"]
    pdfs = list(outdir.glob("*.pdf"))
    if proc.returncode not in (0, 1):
        return None, [TOOL_FAILURE + f"libreoffice exited {proc.returncode}"]
    if proc.returncode != 0 or not pdfs:
        return None, [f"no pdf produced (exit {proc.returncode})"]
    return pdfs[0], []


def convert_and_count(
    path: pathlib.Path,
    soffice: str | list[str] | None,
    timeout: int,
    pages: int | None = None,
) -> tuple[list[str], int | None]:
    """(problems, pages the PDF has or None when there is no readable PDF)."""
    with tempfile.TemporaryDirectory(prefix="lo-") as scratch:
        pdf, problems = convert_pdf(path, soffice, timeout, pathlib.Path(scratch))
        if pdf is None:
            return problems, None
        data = pdf.read_bytes()
    if not data:
        return [TOOL_FAILURE + "the pdf is empty"], None
    if not data.startswith(b"%PDF"):
        return [TOOL_FAILURE + "output is not a pdf"], None
    try:
        got = pdf_page_count(data)
    except ValueError as error:
        return [TOOL_FAILURE + str(error)], None
    try:
        wanted = pages if pages is not None else expected_pages(path)
    except ValueError as error:
        return [str(error)], None
    if got == 0:
        return [f"the pdf has 0 pages, expected {wanted}"], 0
    if got != wanted:
        return [f"the pdf has {got} page(s), expected {wanted}"], got
    return [], got


def check_libreoffice(
    path: pathlib.Path,
    soffice: str | list[str] | None,
    timeout: int,
    pages: int | None = None,
) -> list[str]:
    return convert_and_count(path, soffice, timeout, pages)[0]


def bundle(artifacts: list[Artifact], out: pathlib.Path) -> tuple[int, list[str]]:
    """Copy artifacts under `out` with unique names and a manifest of relative paths.

    Returns (pairs bundled, problems). An artifact with any missing file is bundled
    with none of its files.
    """
    out.mkdir(parents=True, exist_ok=True)
    lines, problems = [], []
    for index, artifact in enumerate(artifacts):
        sources = [("", artifact.path)]
        if artifact.oracle is not None:
            sources.append(("oracle-", artifact.oracle))
        absent = [src for _, src in sources if not src.is_file()]
        if absent:
            problems += [f"{src}: file does not exist" for src in absent]
            continue
        names = []
        for prefix, source in sources:
            name = f"{index:04d}-{prefix}{source.name}"
            shutil.copyfile(source, out / name)
            names.append(name)
        if artifact.pages is not None:
            if artifact.oracle is None:
                names.append("")
            names.append(f"{PAGES_FIELD}{artifact.pages}")
        lines.append("\t".join(names))
    (out / "manifest.txt").write_text("".join(f"{line}\n" for line in lines), "utf-8")
    return len(lines), problems


def new_sdk_issues(issues: list[str], oracle_issues: list[str]) -> list[str]:
    """Candidate issues the oracle's artifact lacks, plus every tool failure on either side."""
    known = collections.Counter(
        sdk_signature(i) for i in oracle_issues if not is_tool_failure(i)
    )
    failures = [i for i in issues if is_tool_failure(i)]
    failures += [f"oracle file: {i}" for i in oracle_issues if is_tool_failure(i)]
    fresh = []
    for issue in issues:
        if is_tool_failure(issue):
            continue
        if known[sdk_signature(issue)] > 0:
            known[sdk_signature(issue)] -= 1
        else:
            fresh.append(issue)
    return failures + fresh


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest", type=pathlib.Path)
    ap.add_argument("--min-count", type=int, default=1)
    ap.add_argument(
        "--only", action="append", choices=CHECKS, help="run only these checks"
    )
    ap.add_argument(
        "--timeout", type=int, default=180, help="seconds per external tool run"
    )
    ap.add_argument(
        "--sdk-baseline",
        type=pathlib.Path,
        help="JSON {file name: [issue signatures]} of Open XML SDK issues already present in the source",
    )
    ap.add_argument(
        "--write-sdk-baseline",
        type=pathlib.Path,
        help="record every SDK issue found as the baseline and exit 0",
    )
    ap.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="LibreOffice conversions run side by side, each in its own profile",
    )
    ap.add_argument(
        "--match-oracle",
        action="store_true",
        help="a pair passes xml and libreoffice where the oracle's artifact has the same problem",
    )
    ap.add_argument(
        "--report",
        type=pathlib.Path,
        help="write what each check found, per artifact, as JSON",
    )
    ap.add_argument(
        "--bundle",
        type=pathlib.Path,
        metavar="DIR",
        help="copy the artifacts and a relative manifest into DIR instead of validating",
    )
    args = ap.parse_args(argv)
    checks = args.only or list(CHECKS)

    if not args.manifest.is_file():
        print(
            f"manifest {args.manifest} does not exist: nothing was saved",
            file=sys.stderr,
        )
        return 1
    artifacts = read_artifacts(args.manifest)
    paths = [a.path for a in artifacts]
    problems: dict[str, list[str]] = {}

    def record(path, kind, items):
        problems.setdefault(str(path), []).extend(f"{kind}: {item}" for item in items)

    count_problems = assert_counts(paths, args.min_count)
    if count_problems:
        print("\n".join(count_problems), file=sys.stderr)
        return 1

    if args.bundle:
        bundled, missing = bundle(artifacts, args.bundle)
        if missing:
            print("\n".join(missing), file=sys.stderr)
        print(f"bundled {bundled} of {len(artifacts)} artifact(s) into {args.bundle}")
        return 1 if missing else 0

    present = []
    for artifact in artifacts:
        if not artifact.path.is_file():
            record(artifact.path, "manifest", ["file does not exist"])
        elif artifact.oracle is not None and not artifact.oracle.is_file():
            record(
                artifact.path,
                "manifest",
                [f"oracle artifact missing: {artifact.oracle}"],
            )
        else:
            present.append(artifact)
    present_paths = [a.path for a in present]

    done = {kind: 0 for kind in checks}
    oracle_of = {a.path: a.oracle for a in present}
    report: dict[str, dict] = {
        str(a.path): {
            "oracle": str(a.oracle) if a.oracle else None,
            "xml": None,
            "sdk": None,
            "libreoffice": None,
            "tolerated": {"xml": [], "libreoffice": []},
        }
        for a in present
    }
    if "xml" in checks:
        for path in present_paths:
            found = check_xml(path)
            raw = found
            if args.match_oracle and oracle_of[path] is not None:
                found = [i for i in found if i not in check_xml(oracle_of[path])]
            record(path, "xml", found)
            report[str(path)]["xml"] = found
            report[str(path)]["tolerated"]["xml"] += [i for i in raw if i not in found]
            done["xml"] += 1
    if "sdk" in checks and present:
        try:
            sdk_inputs = list(
                dict.fromkeys(
                    p for a in present for p in (a.path, a.oracle) if p is not None
                )
            )
            results = check_sdk(sdk_inputs, args.timeout * max(len(sdk_inputs), 1))
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            print(f"sdk validator failed to run: {error}", file=sys.stderr)
            return 1
        if args.write_sdk_baseline:
            broken = [
                str(p)
                for p in present_paths
                if any(map(is_tool_failure, results[str(p.resolve())]))
            ]
            if broken:
                print("validator failed on: " + ", ".join(broken), file=sys.stderr)
                return 1
            recorded = {
                p.name: sorted({sdk_signature(i) for i in results[str(p.resolve())]})
                for p in present_paths
                if results[str(p.resolve())]
            }
            args.write_sdk_baseline.write_text(
                json.dumps(recorded, indent=1, sort_keys=True) + "\n", "utf-8"
            )
            print(
                f"recorded SDK issues for {len(recorded)} of {len(present)} artifact(s)"
            )
            return 0
        baseline = (
            json.loads(args.sdk_baseline.read_text("utf-8"))
            if args.sdk_baseline
            else {}
        )
        for artifact in present:
            issues = results[str(artifact.path.resolve())]
            if artifact.oracle is not None:
                fresh = new_sdk_issues(issues, results[str(artifact.oracle.resolve())])
            else:
                fresh = apply_baseline(artifact.path.name, issues, baseline)
            record(artifact.path, "sdk", fresh)
            report[str(artifact.path)]["sdk"] = {
                "issues": issues,
                "oracle_issues": results[str(artifact.oracle.resolve())]
                if artifact.oracle
                else None,
                "new": fresh,
            }
            done["sdk"] += 1
    if "libreoffice" in checks:
        soffice = find_soffice()
        oracles: dict[tuple, list[str]] = {}

        def verdict(pair):
            return convert_and_count(pair[0], soffice, args.timeout, pair[1])[0]

        def convert(artifact):
            found, got = convert_and_count(
                artifact.path, soffice, args.timeout, artifact.pages
            )
            if args.match_oracle and artifact.oracle is not None:
                theirs = oracles[artifact.oracle, artifact.pages]
                known = {
                    i.replace(artifact.oracle.name, "<deck>")
                    for i in theirs
                    if not is_tool_failure(i)
                }
                kept = [
                    i
                    for i in found
                    if is_tool_failure(i)
                    or i.replace(artifact.path.name, "<deck>") not in known
                ]
                kept += [f"oracle file: {i}" for i in theirs if is_tool_failure(i)]
                report[str(artifact.path)]["tolerated"]["libreoffice"] += [
                    i for i in found if i not in kept
                ]
                found = kept
            return found, got

        with concurrent.futures.ThreadPoolExecutor(max(args.jobs, 1)) as pool:
            if args.match_oracle:
                pairs = list(
                    dict.fromkeys(
                        (a.oracle, a.pages) for a in present if a.oracle is not None
                    )
                )
                # once per pair: hundreds of artifacts can name one large source deck
                oracles.update(zip(pairs, pool.map(verdict, pairs)))
            converted = pool.map(convert, present)
            for artifact, (found, got) in zip(present, converted):
                record(artifact.path, "libreoffice", found)
                report[str(artifact.path)]["libreoffice"] = {
                    "pages": got,
                    "problems": found,
                }
                done["libreoffice"] += 1

    if args.report:
        args.report.write_text(json.dumps(report, indent=1) + "\n", "utf-8")
    summary = ", ".join(f"{kind} {n}" for kind, n in done.items())
    print(f"{len(paths)} artifact(s) listed; checked: {summary}")
    bad = {p: items for p, items in problems.items() if items}
    for path, items in bad.items():
        print(f"FAIL {path}", file=sys.stderr)
        for item in items[:20]:
            print(f"  {item}", file=sys.stderr)
    if bad:
        print(f"{len(bad)} of {len(paths)} artifact(s) failed", file=sys.stderr)
        return 1
    if any(n == 0 for n in done.values()):
        print("a validator checked zero artifacts", file=sys.stderr)
        return 1
    print("all artifacts valid")
    return 0


if __name__ == "__main__":
    sys.exit(main())
