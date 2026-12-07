#!/usr/bin/env python3
"""Generate docs/divergences.md from contracts/divergences/DIV-nnn.toml (ruling R40).

    uv run python scripts/gen_divergences.py                 # write docs/divergences.md
    uv run python scripts/gen_divergences.py --check         # every file valid and the doc current
    uv run python scripts/gen_divergences.py --check-merge [REV REV]
                                                             # a merge kept every divergence file

One file per divergence, so git merges the register: two branches that add entries add
different files, and an edit to the same entry is an ordinary conflict a human resolves.
Each file holds top-level keys, no table header:
  id           DIV-nnn, equal to the file name
  title        heading text
  input_class  R28 class: supported (1), synthetic (2) or safety (3)
  owner_task   task that owns the entry (T<nn> or T<nn><letter>)
  approval     "pending" or a list of { note = "approved", owner = "<who>", date = "YYYY-MM-DD" }
  due          task by which a pending approval or test is settled; required when either is pending
  delta        the expected difference (rendered as Behaviour)
  scope        inputs and environments it applies to
  refs         executable tests that pin it (a lib test path includes its module), each
                 { kind = "pytest", lane = "<lane>", node = "tests/<file>.py::<name>" } or
                 { kind = "cargo", package = "<crate>", target = "lib" | "test:<name>", path = "<mod>::<fn>" }
  pending_test required exactly when refs is empty: "pending (owner T<nn>) ..."
  test_note    optional, only with refs: the Test line's own prose, kept verbatim and rendered as
               the Test line when it says more than the refs do (a CI job, a runner)
  status_note  optional: a pre-register entry's own Status sentence, kept verbatim and rendered
               as `Status note`

The merge check has one rule: every file present in either parent exists in the merge, unless
the other parent deleted it since the merge base and this one did not modify it. File content
is git's job.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import subprocess
import sys

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
REGISTER_DIR = pathlib.Path("contracts/divergences")
DOC = pathlib.Path("docs/divergences.md")
INTRO = (
    "This register lists every intentional or unavoidable difference between rusty_pptx and python-pptx 1.0.2.\n"
    "Each entry names the test that pins the difference and remains open until that test passes."
)
FILE = re.compile(r"^(DIV-\d{3})\.toml$")
LANES = ("standard", "wheel", "hooks", "validity")
CLASSES = {
    "supported": "1, supported input and ordinary public failures",
    "synthetic": "2, synthetic corruption",
    "safety": "3, crashes, hangs, resource-limit bypasses and state corruption",
}
TASK = re.compile(r"^T\d\d[a-z]?$")
DIV_ID = re.compile(r"^DIV-\d{3}$")
DATE = re.compile(r"^\d{4}-\d\d-\d\d$")
NODE = re.compile(r"^tests/[\w./-]+\.py::\S+$")
RUST_PATH = re.compile(r"^[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*$")
CARGO_TARGET = re.compile(r"^(lib|test:[\w-]+)$")
PENDING = re.compile(r"^pending \(owner T\d\d[a-z]?\)")
REQUIRED = (
    "id",
    "title",
    "input_class",
    "owner_task",
    "approval",
    "delta",
    "scope",
    "refs",
)
OPTIONAL = ("due", "pending_test", "status_note", "test_note")
REF_KEYS = {
    "pytest": {"kind", "lane", "node"},
    "cargo": {"kind", "package", "target", "path"},
}


class RegisterError(Exception):
    pass


def _check_ref(ident: str, ref) -> None:
    if not isinstance(ref, dict) or ref.get("kind") not in REF_KEYS:
        raise RegisterError(
            f'{ident}: a ref needs kind = "pytest" or "cargo", got {ref!r}'
        )
    keys = REF_KEYS[ref["kind"]]
    if set(ref) != keys:
        raise RegisterError(
            f"{ident}: {ref['kind']} ref needs exactly {sorted(keys)}, got {sorted(ref)}"
        )
    if ref["kind"] == "pytest":
        if ref["lane"] not in LANES:
            raise RegisterError(f"{ident}: unknown lane {ref['lane']!r}")
        if not NODE.match(ref["node"]):
            raise RegisterError(f"{ident}: not a pytest node id: {ref['node']!r}")
    else:
        if not CARGO_TARGET.match(ref["target"]):
            raise RegisterError(
                f"{ident}: cargo target must be lib or test:<name>, got {ref['target']!r}"
            )
        if not RUST_PATH.match(ref["path"]) or (
            ref["target"] == "lib" and "::" not in ref["path"]
        ):
            raise RegisterError(f"{ident}: not a full Rust test path: {ref['path']!r}")


def validate_entry(entry: dict) -> None:
    ident = entry.get("id", "<no id>")
    if not DIV_ID.match(str(ident)):
        raise RegisterError(f"bad divergence id {ident!r}")
    missing = [k for k in REQUIRED if k not in entry]
    unknown = sorted(set(entry) - set(REQUIRED) - set(OPTIONAL))
    if missing or unknown:
        raise RegisterError(f"{ident}: missing {missing}, unknown {unknown}")
    for key in (
        "title",
        "delta",
        "scope",
        *(["status_note"] * ("status_note" in entry)),
        *(["test_note"] * ("test_note" in entry)),
    ):
        if not isinstance(entry[key], str) or not entry[key].strip():
            raise RegisterError(f"{ident}: {key} must be non-empty text")
    if entry["input_class"] not in CLASSES:
        raise RegisterError(f"{ident}: input_class must be one of {sorted(CLASSES)}")
    if not TASK.match(entry["owner_task"]):
        raise RegisterError(f"{ident}: owner_task must look like T09 or T20a")
    approval = entry["approval"]
    if approval != "pending" and not (
        isinstance(approval, list)
        and approval
        and all(
            isinstance(a, dict)
            and set(a) == {"note", "owner", "date"}
            and str(a["note"]).strip()
            and DATE.match(str(a["date"]))
            for a in approval
        )
    ):
        raise RegisterError(
            f'{ident}: approval must be "pending" or a list of '
            '{ note, owner, date = "YYYY-MM-DD" }'
        )
    if not isinstance(entry["refs"], list):
        raise RegisterError(f"{ident}: refs must be a list")
    for ref in entry["refs"]:
        _check_ref(ident, ref)
    if "test_note" in entry and not entry["refs"]:
        raise RegisterError(f"{ident}: test_note applies only to entries with refs")
    has_pending = "pending_test" in entry
    if bool(entry["refs"]) == has_pending:
        raise RegisterError(f"{ident}: give refs or pending_test, exactly one")
    if has_pending and not PENDING.match(entry["pending_test"]):
        raise RegisterError(
            f"{ident}: pending_test must start with `pending (owner T<nn>)`"
        )
    pending = approval == "pending" or has_pending
    if pending and not TASK.match(str(entry.get("due", ""))):
        raise RegisterError(f'{ident}: pending approval or test needs due = "T<nn>"')
    if not pending and "due" in entry:
        raise RegisterError(f"{ident}: due applies only to pending entries")


def parse_entry(text: str, name: str) -> dict:
    """The entry in file `name` (DIV-nnn.toml), validated; its id must be the file's."""
    try:
        entry = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise RegisterError(f"{name}: {error}") from error
    try:
        validate_entry(entry)
    except RegisterError as error:
        raise RegisterError(f"{name}: {error}") from error
    match = FILE.match(name)
    if not match or match[1] != entry["id"]:
        raise RegisterError(f"{name}: id {entry['id']} does not match the file name")
    return entry


def load_entries(root: pathlib.Path = REPO) -> list[dict]:
    """Every entry under contracts/divergences/, by id."""
    folder = root / REGISTER_DIR
    if not folder.is_dir():
        raise RegisterError(f"{REGISTER_DIR} is missing")
    entries = []
    for path in sorted(folder.iterdir()):
        if not FILE.match(path.name):
            raise RegisterError(f"{REGISTER_DIR}/{path.name}: not a DIV-nnn.toml file")
        entries.append(parse_entry(path.read_text("utf-8"), path.name))
    if not entries:
        raise RegisterError(f"no divergence files in {REGISTER_DIR}")
    return entries


def ref_id(ref: dict) -> str:
    if ref["kind"] == "pytest":
        return ref["node"]
    target = "" if ref["target"] == "lib" else f"[{ref['target']}]"
    return f"cargo:{ref['package']}{target}::{ref['path']}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def status_text(entry: dict) -> str:
    approval = entry["approval"]
    if approval == "pending":
        return f"owner approval pending (due by {entry['due']})."
    return "; ".join(f"{a['note']} by {a['owner']} {a['date']}" for a in approval) + "."


def render(entries: list[dict]) -> str:
    out = [
        "# Divergence register",
        "",
        "<!-- Generated from contracts/divergences/ by scripts/gen_divergences.py. Edit the DIV files. -->",
        "",
        INTRO,
    ]
    for entry in sorted(entries, key=lambda e: e["id"]):
        if "test_note" in entry:
            test = entry["test_note"]
        elif entry["refs"]:
            test = _join([f"`{ref_id(r)}`" for r in entry["refs"]])
        else:
            test = entry["pending_test"]
        out += [
            "",
            f"## {entry['id']}: {entry['title']}",
            "",
            f"- Behaviour: {entry['delta']}",
            f"- Scope: {entry['scope']}",
            f"- Input class: {CLASSES[entry['input_class']]}.",
            f"- Owner task: {entry['owner_task']}.",
            f"- Test: {test}",
            f"- Status: {status_text(entry)}",
        ]
        if "status_note" in entry:
            out.append(f"- Status note: {entry['status_note']}")
    return "\n".join(out) + "\n"


def check(root: pathlib.Path = REPO) -> str | None:
    """None when every file is valid and the doc matches them, else the problem."""
    try:
        expected = render(load_entries(root))
    except RegisterError as error:
        return str(error)
    doc = root / DOC
    if not doc.is_file() or doc.read_text("utf-8") != expected:
        return f"{DOC} is stale: run scripts/gen_divergences.py"
    return None


def _git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=False
    )


def files_at(root: pathlib.Path, rev: str) -> dict[str, str] | None:
    """{file name: blob id} of the register directory at `rev`; None when it has none."""
    done = _git(root, "ls-tree", "-r", rev, "--", f"{REGISTER_DIR.as_posix()}/")
    if done.returncode != 0 or not done.stdout.strip():
        return None
    found = {}
    for line in done.stdout.splitlines():
        meta, _, path = line.partition("\t")
        found[pathlib.PurePosixPath(path).name] = meta.split()[2]
    return found


def merge_base(root: pathlib.Path, parents: list[str]) -> str | None:
    done = _git(root, "merge-base", *parents)
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def default_parents(root: pathlib.Path) -> list[str]:
    merging = _git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0
    return ["HEAD", "MERGE_HEAD"] if merging else ["HEAD^1", "HEAD^2"]


def missing_from_merge(root: pathlib.Path, parents: list[str]) -> list[str]:
    """Files of either parent the working tree lacks and has no reason to drop.

    A file one parent deleted since the merge base may go, but not when the other parent
    modified it: that is a conflict a human settles by keeping or deliberately dropping it.
    """
    if len(parents) != 2:
        raise RegisterError("--check-merge takes two revisions")
    load_entries(root)
    held = {}
    for name in parents:
        files = files_at(root, name)
        if files is None:
            raise RegisterError(
                f"{name} has no {REGISTER_DIR}: convert its register first with "
                "scripts/convert_legacy_register.py"
            )
        held[name] = files
    base_rev = merge_base(root, parents)
    base = (files_at(root, base_rev) if base_rev else None) or {}
    merged = {p.name for p in (root / REGISTER_DIR).iterdir()}
    problems = []
    for file in sorted(set(held[parents[0]]) | set(held[parents[1]])):
        if file in merged:
            continue
        holders = [name for name in parents if file in held[name]]
        deleted_by = [
            name for name in parents if file in base and file not in held[name]
        ]
        if deleted_by and held[holders[0]][file] != base[file]:
            problems.append(
                f"conflict {file}: {holders[0]} modified it and {deleted_by[0]} deleted it, "
                "and the merge dropped it; keep it or delete it on both sides"
            )
        elif not deleted_by:
            problems.append(
                f"{file} is in {' and '.join(holders)} but not in the merge"
            )
    problems += reused_ids(root, parents, held, base, merged)
    return problems


def _title(root: pathlib.Path, blob: str) -> str | None:
    done = _git(root, "cat-file", "blob", blob)
    if done.returncode != 0:
        return None
    try:
        return tomllib.loads(done.stdout).get("title")
    except tomllib.TOMLDecodeError:
        return None


def reused_ids(root, parents, held, base, merged) -> list[str]:
    """An id both parents added with different entries: the merge must hold both entries, one
    of them under a new id. Choosing one side's file drops the other branch's divergence."""
    kept = set()
    for name in merged:
        try:
            kept.add(
                tomllib.loads((root / REGISTER_DIR / name).read_text("utf-8")).get(
                    "title"
                )
            )
        except (OSError, tomllib.TOMLDecodeError):
            continue
    problems = []
    for file in sorted(set(held[parents[0]]) & set(held[parents[1]])):
        blobs = [held[name][file] for name in parents]
        if file in base or blobs[0] == blobs[1]:
            continue
        for name, blob in zip(parents, blobs):
            title = _title(root, blob)
            if title not in kept:
                problems.append(
                    f"{file} was added with different entries by both parents; the merge "
                    f"holds no entry titled {title!r} (from {name}): renumber one of them"
                )
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--check-merge", nargs="*", metavar="REV")
    args = ap.parse_args(argv)
    if args.check:
        problem = check()
        if problem:
            print(problem, file=sys.stderr)
            return 1
        return 0
    if args.check_merge is not None:
        parents = args.check_merge or default_parents(REPO)
        try:
            lost = missing_from_merge(REPO, parents)
        except RegisterError as error:
            print(error, file=sys.stderr)
            return 1
        if lost:
            print(
                "merge lost divergence files:\n  " + "\n  ".join(lost),
                file=sys.stderr,
            )
            return 1
        print(f"every divergence file of {' and '.join(parents)} is present")
        return 0
    try:
        text = render(load_entries())
    except RegisterError as error:
        print(error, file=sys.stderr)
        return 1
    (REPO / DOC).write_text(text, "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
