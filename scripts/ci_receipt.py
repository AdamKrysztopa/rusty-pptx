#!/usr/bin/env python3
"""A receipt of the real CI run for a tree, and the gate rule that reads it.

    uv run python scripts/ci_receipt.py                 # the ci run GitHub has for HEAD
    uv run python scripts/ci_receipt.py --commit <sha>
    uv run python scripts/ci_receipt.py --jobs-json run.json --commit <sha>   # a fixture, never evidence

The receipt is target/ci/receipts/<tree-hash>.json: one cell per CI job instance with its conclusion,
the run id and the head SHA GitHub reports for that run, and its provenance ("gh" for the real run,
"fixture" for --jobs-json). A job that .github/workflows/ci.yml does not name, a run with no cells, or a
run whose head is not the commit is exit 2 and no receipt. The last stdout line is the receipt line.

A `ci` evidence key in contracts/task-evidence.toml makes check_task require, for every job it lists:
a clean tracked tree (the receipt is for HEAD only), a "gh" receipt whose head SHA is HEAD, every cell
of the job's matrix in ci.yml present in the receipt, and each green, or red exactly as
contracts/ci-unproven.toml lists it (job, cell, conclusion) with a `due` task other than the one being
gated. Anything the gate cannot decide is a failure that names it.
"""

from __future__ import annotations

import argparse
import itertools
import json
import pathlib
import re
import subprocess
import sys

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ".github/workflows/ci.yml"
LEDGER = "contracts/ci-unproven.toml"
PASS = {"success"}
FAIL = {"failure", "cancelled", "timed_out", "startup_failure", "action_required"}


class ReceiptInvalid(Exception):
    pass


def _bad(message: str) -> ReceiptInvalid:
    return ReceiptInvalid(f"{WORKFLOW}: {message}")


def _cut_comment(text: str) -> str:
    quote = ""
    for i, ch in enumerate(text):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] in " \t"):
            return text[:i].rstrip()
    return text.rstrip()


class _Flow:
    """A YAML flow collection ([a, b] or {k: v}) on one line; nothing it cannot read is guessed."""

    def __init__(self, text: str):
        self.text, self.pos = text, 0

    def parse(self):
        value = self.value()
        self.skip()
        if self.pos != len(self.text):
            raise _bad(f"cannot read the flow collection {self.text!r}")
        return value

    def skip(self):
        while self.pos < len(self.text) and self.text[self.pos] in " \t":
            self.pos += 1

    def value(self, stops=",]}"):
        self.skip()
        if self.pos >= len(self.text):
            raise _bad(f"unclosed flow collection {self.text!r}")
        ch = self.text[self.pos]
        if ch == "[":
            return self.sequence()
        if ch == "{":
            return self.mapping()
        return self.scalar(stops)

    def separator(self, close: str):
        """After an element: a comma (then another element, or the close), or the close itself;
        anything else means a separator is missing."""
        self.skip()
        if self.pos >= len(self.text):
            raise _bad(f"unclosed flow collection {self.text!r}")
        ch = self.text[self.pos]
        if ch == ",":
            self.pos += 1
            self.skip()
            if self.pos < len(self.text) and self.text[self.pos] == ",":
                raise _bad(f"empty element in the flow collection {self.text!r}")
        elif ch != close:
            raise _bad(f"missing ',' in the flow collection {self.text!r}")

    def sequence(self):
        self.pos += 1
        out = []
        while True:
            self.skip()
            if self.pos >= len(self.text):
                raise _bad(f"unclosed flow sequence {self.text!r}")
            if self.text[self.pos] == "]":
                self.pos += 1
                return out
            out.append(self.value())
            self.separator("]")

    def mapping(self):
        self.pos += 1
        out = {}
        while True:
            self.skip()
            if self.pos >= len(self.text):
                raise _bad(f"unclosed flow mapping {self.text!r}")
            if self.text[self.pos] == "}":
                self.pos += 1
                return out
            key = self.scalar(":,}")
            self.skip()
            if self.pos >= len(self.text) or self.text[self.pos] != ":":
                raise _bad(
                    f"the flow mapping key {key!r} has no value in {self.text!r}"
                )
            self.pos += 1
            out[key] = self.value()
            self.separator("}")

    def scalar(self, stops: str):
        self.skip()
        if self.pos < len(self.text) and self.text[self.pos] in "\"'":
            quote = self.text[self.pos]
            end = self.text.find(quote, self.pos + 1)
            if end < 0:
                raise _bad(f"unclosed quote in {self.text!r}")
            got = self.text[self.pos + 1 : end]
            self.pos = end + 1
            return got
        start = self.pos
        while self.pos < len(self.text):
            if self.text.startswith("${{", self.pos):
                end = self.text.find("}}", self.pos)
                if end < 0:
                    raise _bad(f"unclosed expression in {self.text!r}")
                self.pos = end + 2
                continue
            if self.text[self.pos] in stops:
                break
            self.pos += 1
        got = self.text[start : self.pos].strip()
        if not got:
            raise _bad(f"empty element in the flow collection {self.text!r}")
        return got


def _scalar(text: str):
    """One block-context value: a flow collection, a quoted string or plain text ('' is null)."""
    text = text.strip()
    if not text:
        return None
    if text[0] in "[{":
        return _Flow(text).parse()
    if text[0] in "\"'":
        if len(text) < 2 or text[-1] != text[0]:
            raise _bad(f"cannot read the quoted value {text!r}")
        return text[1:-1]
    if text[0] in "&*":
        raise _bad(f"anchors and aliases are not read: {text!r}")
    return text


_KEY = re.compile(
    r"""^("[^"]*"|'[^']*'|[^\s:#\[\]{}"'&*!|>-][^:]*?|-[^\s:][^:]*?)\s*:(?:\s+(.*))?$"""
)


class _Block:
    """The subset of YAML a workflow file uses: block mappings and sequences, flow collections,
    quoted and plain scalars, comments and block scalars (their text is not read)."""

    def __init__(self, text: str):
        self.lines = text.splitlines()
        self.pos = 0
        self.at = 0

    def peek(self):
        while self.pos < len(self.lines):
            raw = self.lines[self.pos]
            body = _cut_comment(raw.expandtabs(1))
            if body.strip() and body.strip() != "---":
                self.at = self.pos
                return len(body) - len(body.lstrip()), body.strip()
            self.pos += 1
        return None

    def document(self):
        value = self.node(0)
        if self.peek() is not None:
            raise _bad("the document does not continue here")
        return value

    def node(self, minimum: int):
        got = self.peek()
        if got is None or got[0] < minimum:
            return None
        indent, body = got
        if body == "-" or body.startswith("- "):
            return self.sequence(indent)
        if _KEY.match(body):
            return self.mapping(indent)
        self.pos += 1
        return _scalar(body)

    def mapping(self, indent: int):
        out: dict = {}
        while True:
            got = self.peek()
            if got is None or got[0] < indent:
                return out
            here, body = got
            if here > indent:
                raise _bad(f"line {self.pos + 1}: unexpected indentation")
            if body == "-" or body.startswith("- "):
                return out
            match = _KEY.match(body)
            if not match:
                raise _bad(f"line {self.pos + 1}: cannot read {body!r}")
            key = match.group(1).strip("\"'")
            if key in out:
                raise _bad(f"line {self.pos + 1}: the key {key!r} is given twice")
            rest = (match.group(2) or "").strip()
            self.pos += 1
            if rest[:1] in ("|", ">"):
                self.block_scalar(indent)
                out[key] = ""
            elif rest:
                out[key] = _scalar(rest)
            else:
                nxt = self.peek()
                if (
                    nxt
                    and nxt[0] == indent
                    and (nxt[1] == "-" or nxt[1].startswith("- "))
                ):
                    out[key] = self.sequence(indent)
                else:
                    out[key] = self.node(indent + 1)

    def sequence(self, indent: int):
        out: list = []
        while True:
            got = self.peek()
            if (
                got is None
                or got[0] != indent
                or not (got[1] == "-" or got[1].startswith("- "))
            ):
                if got is not None and got[0] > indent:
                    raise _bad(f"line {self.pos + 1}: unexpected indentation")
                return out
            rest = got[1][1:].lstrip()
            column = indent + (len(got[1]) - len(rest))
            if not rest:
                self.pos += 1
                out.append(self.node(indent + 1))
            elif _KEY.match(rest) and rest[0] not in "[{\"'":
                self.lines[self.pos] = " " * column + rest
                out.append(self.mapping(column))
            elif rest[:1] in ("|", ">"):
                self.pos += 1
                self.block_scalar(indent)
                out.append("")
            else:
                self.pos += 1
                out.append(_scalar(rest))

    def block_scalar(self, indent: int):
        while self.pos < len(self.lines):
            raw = self.lines[self.pos]
            if raw.strip() and len(raw) - len(raw.lstrip()) <= indent:
                return
            self.pos += 1


_JOB_KEY = re.compile(
    r"""^  (?:"([^"\\\t]*)"|'([^'\t]*)'|([A-Za-z0-9_-]+)):(?:$| +(?:#.*)?$)"""
)
_JOBS_LINE = re.compile(r"^jobs:(?:$| +(?:#.*)?$)")


def _significant(lines: list) -> list:
    """(line number, indent) of every line that is neither blank nor a comment."""
    rows = []
    for n, raw in enumerate(lines):
        body = _cut_comment(raw.expandtabs(1))
        if body.strip():
            rows.append((n, len(body) - len(body.lstrip())))
    return rows


def _header_name(line: str) -> str | None:
    """The job a block header line names, None when the line is not exactly one."""
    if "\t" in line:
        return None
    found = _JOB_KEY.match(line)
    return next((g for g in found.groups() if g is not None), None) if found else None


def jobs_block(lines: list):
    """(header line, [(line, job name)] for each header, end line) of the one top-level `jobs:` block
    when it is sound: a single bare `jobs:` header, and every significant line at indent 1 or 2
    inside it a job header, the first at indent 2. None otherwise, so nothing in such a file is
    ever attributed to a job."""
    rows = _significant(lines)
    tops = [(i, n) for i, (n, indent) in enumerate(rows) if indent == 0]
    named = [
        (i, n) for i, n in tops if re.match(r"""jobs\s*:|"jobs"|'jobs'""", lines[n])
    ]
    if len(named) != 1:
        return None
    start, header = named[0]
    if not _JOBS_LINE.match(lines[header]) or "\t" in lines[header]:
        return None
    later = [n for i, n in tops if i > start]
    end = later[0] if later else len(lines)
    inside = [(n, indent) for n, indent in rows[start + 1 :] if n < end]
    if not inside or inside[0][1] != 2:
        return None
    heads = []
    for n, indent in inside:
        if indent in (1, 2):
            name = _header_name(lines[n]) if indent == 2 else None
            if name is None:
                return None
            heads.append((n, name))
    return header, heads, end


def job_of_line(lines: list, index: int) -> str:
    """The job that holds line `index` (0-based), from the raw lines alone. Only a sound `jobs:` block
    (see jobs_block: every line at indent 1 or 2 in it is an exact block header, a plain or
    "double"/'single' quoted key, a colon right after it, then the end of the line or spaces and a #
    comment, no tab) names jobs, and then the last header at or before `index` inside it. Any other
    file or line names no job: naming none is always right, naming a wrong one never is."""
    block = jobs_block(lines)
    if block is None:
        return ""
    header, heads, end = block
    if not header < index < end:
        return ""
    return next((name for n, name in reversed(heads) if n <= index), "")


def parse_workflow(workflow: str) -> dict:
    """The workflow as nested dicts and lists, or ReceiptInvalid naming what could not be read."""
    reader = _Block(workflow)
    try:
        doc = reader.document()
    except RecursionError as exc:
        raise _bad("nested too deeply to read") from exc
    except ReceiptInvalid as exc:
        job = job_of_line(workflow.splitlines(), reader.at)
        detail = re.sub(r"^line \d+: ", "", str(exc).removeprefix(f"{WORKFLOW}: "))
        where = (
            f"job {job}, line {reader.at + 1}: " if job else f"line {reader.at + 1}: "
        )
        raise _bad(where + detail) from exc
    if (
        not isinstance(doc, dict)
        or not isinstance(doc.get("jobs"), dict)
        or not doc["jobs"]
    ):
        raise _bad("no jobs: mapping")
    for key, job in doc["jobs"].items():
        if not isinstance(job, dict):
            raise _bad(f"job {key} is not a mapping")
    return doc["jobs"]


def job_names(workflow: str) -> dict:
    """Job key to the `name:` template of every job in a workflow file (the key when it has none)."""
    out = {}
    for key, job in parse_workflow(workflow).items():
        name = job.get("name")
        if name is not None and not isinstance(name, str):
            raise _bad(f"job {key} has a name this reader cannot read")
        out[key] = name or key
    return out


def read_matrices(workflow: str) -> dict:
    """Job key to {"axes": {dimension: [values]}, "include": [...], "exclude": [...]}, {} for a job
    without a matrix. A strategy or matrix this reader cannot expand exactly (an expression, a value
    that is not a list of plain values) is a ReceiptInvalid naming the job, never a guess."""
    found: dict = {}
    for key, job in parse_workflow(workflow).items():
        strategy = job.get("strategy")
        if strategy is None:
            found[key] = {}
            continue
        if not isinstance(strategy, dict):
            raise _bad(
                f"job {key} has a strategy this reader cannot expand: {strategy!r}"
            )
        matrix = strategy.get("matrix")
        if matrix is None:
            found[key] = {}
            continue
        if not isinstance(matrix, dict):
            raise _bad(f"job {key} has a matrix this reader cannot expand: {matrix!r}")
        spec: dict = {"axes": {}, "include": [], "exclude": []}
        for dim, value in matrix.items():
            if dim in ("include", "exclude"):
                ok = isinstance(value, list) and all(
                    isinstance(e, dict) and all(isinstance(v, str) for v in e.values())
                    for e in value
                )
                if not ok:
                    raise _bad(
                        f"job {key} has a matrix this reader cannot expand: {dim}: {value!r}"
                    )
                spec[dim] = value
            elif (
                isinstance(value, list)
                and value
                and all(isinstance(v, str) for v in value)
            ):
                if any("${{" in v for v in value):
                    raise _bad(
                        f"job {key} has a matrix this reader cannot expand: {dim}: {value!r}"
                    )
                spec["axes"][dim] = value
            else:
                raise _bad(
                    f"job {key} has a matrix this reader cannot expand: {dim}: {value!r}"
                )
        found[key] = spec
    return found


def _combinations(spec: dict) -> list:
    """GitHub's matrix expansion: the product of the axes, minus every exclude that matches, then
    each include added to the combinations it does not contradict, or standing alone if it fits none."""
    axes = spec["axes"]
    combos = (
        [dict(zip(axes, c)) for c in itertools.product(*axes.values())] if axes else []
    )
    combos = [
        c
        for c in combos
        if not any(all(c.get(k) == v for k, v in ex.items()) for ex in spec["exclude"])
    ]
    original, added = combos, []
    for inc in spec["include"]:
        fits = [
            c for c in original if all(c[k] == v for k, v in inc.items() if k in axes)
        ]
        if fits:
            for c in fits:
                c.update(inc)
        else:
            added.append(dict(inc))
    return original + added


def expected_cells(workflow: str) -> dict:
    """Job key to the name of every cell its matrix makes, as GitHub reports the job."""
    templates = job_names(workflow)
    matrices = read_matrices(workflow)
    out = {}
    for job, template in templates.items():
        spec = matrices.get(job) or {"axes": {}, "include": [], "exclude": []}
        refs = set()
        for ref in re.findall(r"\$\{\{\s*(.*?)\s*\}\}", template):
            named = re.fullmatch(r"matrix\.([A-Za-z0-9_-]+)", ref)
            if not named:
                raise _bad(
                    f"job {job} is named {template!r}; cannot expand the expression {ref!r}"
                )
            refs.add(named.group(1))
        hidden = set(spec["axes"]) - refs
        if hidden:
            raise _bad(
                f"job {job} has matrix dimensions its name does not show "
                f"({sorted(hidden)}); cannot expand its cells"
            )
        if not spec["axes"] and not spec["include"]:
            if refs:
                raise _bad(
                    f"job {job} is named {template!r} but has no matrix to expand it from"
                )
            out[job] = [template]
            continue
        names = []
        for combo in _combinations(spec):
            name = template
            for ref in refs:
                if ref not in combo:
                    raise _bad(
                        f"job {job}: a matrix combination {combo} has no {ref!r}"
                    )
                name = re.sub(
                    r"\$\{\{\s*matrix\." + re.escape(ref) + r"\s*\}\}",
                    lambda _, v=combo[ref]: v,
                    name,
                )
            names.append(name)
        if not names or len(set(names)) != len(names):
            raise _bad(
                f"job {job} makes {len(names)} cell(s) with colliding or no names"
            )
        out[job] = names
    return out


def pattern_of(template: str) -> re.Pattern:
    parts = re.split(r"\$\{\{.*?\}\}", template)
    return re.compile("^" + ".+".join(re.escape(p) for p in parts) + "$")


def job_key(name: str, templates: dict) -> str:
    hits = [k for k, t in templates.items() if pattern_of(t).match(name)]
    if len(hits) != 1:
        raise ReceiptInvalid(
            f"CI job {name!r} matches {len(hits)} jobs of {WORKFLOW} ({hits}); "
            "the workflow changed under the receipt reader"
        )
    return hits[0]


def status_of(conclusion: str | None) -> str:
    if conclusion in PASS:
        return "pass"
    if conclusion in FAIL:
        return "fail"
    return "unproven"


def build_receipt(
    tree: str, commit: str, run: dict, jobs: list, templates: dict, *, provenance: str
) -> dict:
    if provenance not in ("gh", "fixture"):
        raise ValueError(f"provenance is gh or fixture, not {provenance!r}")
    head_sha = run.get("headSha")
    if provenance == "gh" and (not head_sha or not run.get("databaseId")):
        raise ReceiptInvalid("a real run is recorded with its id and its head SHA")
    cells = [
        {
            "job": job_key(j["name"], templates),
            "cell": j["name"],
            "status": status_of(j.get("conclusion")),
            "conclusion": j.get("conclusion") or j.get("status"),
            "url": j.get("url", ""),
        }
        for j in jobs
    ]
    if not cells:
        raise ReceiptInvalid("the run has no jobs: an empty receipt proves nothing")
    return {
        "tree": tree,
        "commit": commit,
        "head_sha": head_sha,
        "provenance": provenance,
        "run": run.get("databaseId"),
        "cells": cells,
    }


def receipt_line(receipt: dict) -> str:
    cells = receipt["cells"]
    count = lambda s: sum(1 for c in cells if c["status"] == s)
    fixture = " [fixture: not evidence]" if receipt.get("provenance") != "gh" else ""
    return (
        f"ci {receipt['tree'][:12]} run {receipt['run']}: {count('pass')}/{len(cells)} cells pass, "
        f"{count('fail')} fail, {count('unproven')} unproven{fixture}"
    )


def receipt_path(root: pathlib.Path, tree: str) -> pathlib.Path:
    return root / "target" / "ci" / "receipts" / f"{tree}.json"


def tree_of(root: pathlib.Path, commit: str = "HEAD") -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "rev-parse", f"{commit}^{{tree}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise ReceiptInvalid(f"git rev-parse {commit}^{{tree}}: {done.stderr.strip()}")
    return done.stdout.strip()


def commit_of(root: pathlib.Path, commit: str = "HEAD") -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "rev-parse", commit],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise ReceiptInvalid(f"git rev-parse {commit}: {done.stderr.strip()}")
    return done.stdout.strip()


def dirty_files(root: pathlib.Path) -> list:
    done = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise ReceiptInvalid(f"git status: {done.stderr.strip()}")
    return [ln[3:] for ln in done.stdout.splitlines() if ln.strip()]


def load_ledger(root: pathlib.Path) -> list:
    path = root / LEDGER
    entries = (
        tomllib.loads(path.read_text("utf-8")).get("unproven", [])
        if path.is_file()
        else []
    )
    seen = set()
    for e in entries:
        if (
            set(e) != {"job", "cell", "conclusion", "reason", "due"}
            or not re.fullmatch(r"T\d{2}[a-z]?", e["due"])
            or e["conclusion"] not in FAIL
        ):
            raise ReceiptInvalid(
                f"{LEDGER}: an entry needs job, cell, conclusion (one of {sorted(FAIL)}), "
                f"reason, due (a task id): {e}"
            )
        if (e["job"], e["cell"]) in seen:
            raise ReceiptInvalid(f"{LEDGER}: {e['job']} / {e['cell']} is listed twice")
        seen.add((e["job"], e["cell"]))
    return entries


def gate(root: pathlib.Path, jobs: list, task: str, owner: str) -> tuple:
    """check_task's "ci" step. For HEAD: tracked files match it, the receipt is a real run's whose
    head SHA is HEAD, and every cell of each job's matrix in ci.yml is in it and green, or red as
    the ledger lists it (job, cell, conclusion) with a `due` that is not this task."""
    try:
        dirty = dirty_files(root)
        if dirty:
            shown = ", ".join(dirty[:5]) + (", ..." if len(dirty) > 5 else "")
            return False, (
                f"{len(dirty)} tracked file(s) differ from HEAD ({shown}): CI evidence is for "
                "HEAD only; commit or revert them"
            )
        tree, commit = tree_of(root), commit_of(root)
        path = receipt_path(root, tree)
        if not path.is_file():
            return False, (
                f"no CI receipt for tree {tree[:12]}: CI has not run on this tree; push it to a "
                "branch CI builds, then run scripts/ci_receipt.py"
            )
        receipt = json.loads(path.read_text("utf-8"))
        if receipt.get("tree") != tree or not receipt.get("cells"):
            return (
                False,
                f"{path.name} is not a receipt for tree {tree[:12]} with cells",
            )
        if receipt.get("provenance") != "gh":
            return False, (
                f"{path.name}: provenance is {receipt.get('provenance')!r}, not 'gh': a "
                "--jobs-json receipt is a fixture and proves nothing about a CI run"
            )
        for field in ("head_sha", "run"):
            if not receipt.get(field):
                return False, f"{path.name}: the receipt has no {field}"
        if receipt["head_sha"] != commit:
            return False, (
                f"the run's head {receipt['head_sha'][:12]} is not the gated commit "
                f"{commit[:12]}: CI has not run on this commit"
            )
        expected = expected_cells((root / WORKFLOW).read_text("utf-8"))
        ledger = {(e["job"], e["cell"]): e for e in load_ledger(root)}
    except (ReceiptInvalid, OSError) as exc:
        return False, str(exc)
    problems, listed = [], []
    for job in jobs:
        if job not in expected:
            problems.append(f"{job}: not a job of {WORKFLOW}")
            continue
        mine = [c for c in receipt["cells"] if c["job"] == job]
        for name in expected[job]:
            if not any(c["cell"] == name for c in mine):
                problems.append(f"{name}: missing from the receipt")
        for cell in mine:
            name = cell["cell"]
            if name not in expected[job]:
                problems.append(f"{name}: not a cell of the {job} matrix in {WORKFLOW}")
                continue
            entry = ledger.get((job, name))
            if cell["status"] == "pass":
                if entry is not None:
                    problems.append(
                        f"{name}: green but listed in {LEDGER}; delete the entry"
                    )
            elif entry is None:
                problems.append(f"{name}: {cell['conclusion']}, not in {LEDGER}")
            elif entry["due"] in (task, owner):
                problems.append(f"{name}: {cell['conclusion']}, due at {entry['due']}")
            elif entry["conclusion"] != cell["conclusion"]:
                problems.append(
                    f"{name}: {cell['conclusion']}, listed as {entry['conclusion']} in {LEDGER}"
                )
            else:
                listed.append(f"{name} (due {entry['due']})")
    if problems:
        return False, "; ".join(problems)
    note = f"; unproven, listed: {', '.join(listed)}" if listed else ""
    return True, f"{receipt_line(receipt)}{note}"


def gh(*args: str) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if done.returncode:
        raise ReceiptInvalid(f"gh {' '.join(args)}: {done.stderr.strip()}")
    return done.stdout


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--commit", default="HEAD")
    ap.add_argument("--root", default=str(REPO))
    ap.add_argument(
        "--jobs-json",
        help="a saved `gh run view --json jobs` instead of asking GitHub: the receipt is a "
        "fixture and no gate accepts it",
    )
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root)
    try:
        templates = job_names((root / WORKFLOW).read_text("utf-8"))
        tree = tree_of(root, args.commit)
        commit = subprocess.run(
            ["git", "-C", str(root), "rev-parse", args.commit],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        provenance = "fixture" if args.jobs_json else "gh"
        if args.jobs_json:
            data = json.loads(pathlib.Path(args.jobs_json).read_text("utf-8"))
            run, jobs = data.get("run", {}), data["jobs"]
        else:
            runs = json.loads(
                gh(
                    "run",
                    "list",
                    "--workflow",
                    "ci.yml",
                    "--commit",
                    commit,
                    "--json",
                    "databaseId,status,conclusion,headSha",
                    "--limit",
                    "5",
                )
            )
            done = [r for r in runs if r["status"] == "completed"]
            if not done:
                raise ReceiptInvalid(f"no completed ci run for commit {commit[:12]}")
            run = done[0]
            if run.get("headSha") != commit:
                raise ReceiptInvalid(
                    f"run {run['databaseId']} was built from head {str(run.get('headSha'))[:12]}, "
                    f"not commit {commit[:12]}"
                )
            jobs = json.loads(
                gh("run", "view", str(run["databaseId"]), "--json", "jobs")
            )["jobs"]
        receipt = build_receipt(
            tree, commit, run, jobs, templates, provenance=provenance
        )
    except (ReceiptInvalid, OSError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"ci-receipt invalid: {exc}", file=sys.stderr)
        return 2
    path = receipt_path(root, tree)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(receipt, indent=1) + "\n", "utf-8")
    print(receipt_line(receipt))
    return 1 if any(c["status"] == "fail" for c in receipt["cells"]) else 0


if __name__ == "__main__":
    sys.exit(main())
