"""Shared by the FAST tests: the oracle run, the normal form both sides are compared in, the inputs
and the counts that keep a green comparison from being a vacuous one."""

from __future__ import annotations

import copy
import functools
import json
import math
import pathlib
import sys
import tempfile

from tests import child_watch

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import oracle_envs

from tests.fast.tree import to_tree

CORPUS = REPO / "tests" / "corpus"
DECK300 = REPO / "bench" / "fixtures" / "deck300.pptx"
CHARTS = REPO / "tests" / "fast" / "fixtures" / "charts.pptx"
ORACLE_SCRIPT = REPO / "tests" / "fast" / "oracle_tree.py"
ORACLE_TIMEOUT = 300


CORPUS_INVENTORY = {"upstream": 60, "real": 20, "mini": 0}
"""The decks each corpus tier holds. A tier that goes missing, or a deck that stops being found,
must fail a test rather than shrink every comparison that walks `inputs()`."""

EXTRA_INPUTS = 2


def corpus_inputs() -> list[pathlib.Path]:
    found = []
    for sub in ("upstream", "real", "mini"):
        found += sorted((CORPUS / sub).rglob("*.pptx"))
    return found


def inputs() -> list[pathlib.Path]:
    extra = [p for p in (DECK300, CHARTS) if p.exists()]
    return corpus_inputs() + extra


def oracle_python() -> str:
    return str(oracle_envs.venv_python(oracle_envs.ORACLE_VENV))


def run_oracle(
    path: pathlib.Path, script: pathlib.Path = ORACLE_SCRIPT, mode: str | None = None
) -> dict:
    """The oracle result for `path`: `tree`, `changed_parts` and `renamed_parts`; a script with
    modes takes the mode before the path."""
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch) / "tree.json"
        head = [] if mode is None else [mode]
        verdict = child_watch.run(
            [oracle_python(), "-I", str(script), *head, str(path), str(out)],
            ORACLE_TIMEOUT,
        )
        assert verdict.kind == "ok", (
            f"{path.name}: {verdict.kind} {verdict.stderr[-2000:]}"
        )
        return json.loads(out.read_text("utf-8"))


@functools.cache
def oracle(path: pathlib.Path) -> dict:
    return run_oracle(path)


def normal(tree: dict) -> dict:
    """The tree both sides are compared as: diagnostics out, parts and relationship lists in a
    fixed order, and everything through a JSON round trip (tuples to lists)."""
    tree = json.loads(json.dumps(tree))
    tree.pop("diagnostics", None)

    def order(rels):
        return sorted(rels, key=lambda r: r["r_id"])

    tree["parts"] = sorted(tree["parts"], key=lambda p: p["partname"])
    for part in tree["parts"]:
        part["relationships"] = order(part["relationships"])
    tree["relationships"] = order(tree["relationships"])
    for slide in tree["slides"]:
        slide["relationships"] = order(slide["relationships"])
    return tree


def candidate_tree(deck) -> dict:
    return to_tree(deck)


def sign(zero: float) -> float:
    return math.copysign(1.0, zero)


def first_difference(a, b, where: str = "tree") -> str | None:
    """Where two normalised trees differ, comparing types as well as values: `1` is not `1.0`,
    `True` is not `1`, and `-0.0` is not `0.0`."""
    if type(a) is not type(b):
        return f"{where}: {type(a).__name__} {a!r} != {type(b).__name__} {b!r}"
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return f"{where}: keys {sorted(a)} != {sorted(b)}"
        for key in a:
            found = first_difference(a[key], b[key], f"{where}.{key}")
            if found:
                return found
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{where}: {len(a)} items != {len(b)} items"
        for at in range(len(a)):
            found = first_difference(a[at], b[at], f"{where}[{at}]")
            if found:
                return found
        return None
    if a == b and (a != 0.0 or not isinstance(a, float) or sign(a) == sign(b)):
        return None
    return f"{where}: {a!r} != {b!r}"


def assert_same(candidate: dict, expected: dict) -> None:
    found = first_difference(normal(candidate), normal(expected))
    assert found is None, found


def differential(path: pathlib.Path, plant_candidate=None, plant_expected=None) -> None:
    """The one assertion every FAST comparison goes through: the candidate tree for `path` equals the
    oracle tree. A plant is applied to a copy of either side first, so a test that expects the
    comparison to fail runs the same code as one that expects it to pass."""
    from rusty_pptx import fast

    expected = copy.deepcopy(oracle(path)["tree"])
    candidate = candidate_tree(fast.parse(path))
    if plant_candidate is not None:
        plant_candidate(candidate)
    if plant_expected is not None:
        plant_expected(expected)
    assert_same(candidate, expected)


def walk(node):
    """Every dict of a tree, depth first."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def nonzero(values: list) -> int:
    return sum(isinstance(v, float) and v != 0.0 for v in values)


def counts(tree: dict) -> dict[str, int]:
    """What a tree holds, by the quantities the non-vacuity test requires to be present."""
    c: dict[str, int] = {}

    def bump(key, n=1):
        c[key] = c.get(key, 0) + n

    for node in walk(tree):
        kind = node.get("_")
        if kind == "Slide":
            bump("slides")
            bump("notes present" if node["notes"] is not None else "notes absent")
            if node["notes"] is not None and node["notes"]["text_frame"] is not None:
                bump("notes text frames")
        elif kind == "Shape":
            bump("shapes")
            if node["kind"] == "GROUP":
                bump("groups")
            if node["placeholder"] is not None:
                bump("placeholders")
            if node["picture"] is not None:
                bump("pictures")
            if node["table"] is not None:
                bump("tables")
            if node["rotation"] != 0:
                bump("rotation not zero")
            if node["placeholder"] is not None and node["left"] is not None:
                bump("placeholder with geometry")
        elif kind == "CoreProperties":
            bump("core properties")
        elif kind == "Cell":
            if node["is_merge_origin"]:
                bump("merged-origin cells")
            if node["is_spanned"]:
                bump("spanned cells")
        elif kind == "Paragraph":
            bump("paragraphs")
            if node["level"] > 0:
                bump("level above zero")
            if "\x0b" in node["text"]:
                bump("paragraphs with a line break")
            joined = "".join(r["text"] for r in node["runs"])
            if node["text"] and joined != node["text"].replace("\x0b", ""):
                bump("paragraphs with field text or breaks")
        elif kind == "Run":
            bump("runs")
            for field, label in (
                ("bold", "bold"),
                ("italic", "italic"),
                ("size", "size"),
                ("font_name", "font name"),
            ):
                if node[field] is not None:
                    bump(f"runs with {label}")
            if node["hyperlink"] is not None:
                bump("hyperlinks")
            underline = node["underline"]
            if underline is True:
                bump("underline true")
            elif underline is False:
                bump("underline false")
            elif isinstance(underline, str):
                bump("underline str")
        elif kind == "Relationship":
            if node["is_external"]:
                bump("external relationships")
        elif kind == "Chart":
            bump("charts")
        elif kind == "Plot":
            bump("plots")
            if node["categories"]["depth"] > 1:
                bump("multi-level categories")
        elif kind == "Series":
            bump("series")
            values = node["values"]
            bump("non-None values", sum(v is not None for v in values))
            bump("None values", sum(v is None for v in values))
            if node["x_values"] is not None:
                bump("x_values")
            if node["bubble_sizes"] is not None:
                bump("bubble_sizes")
            kind = "bubble" if node["bubble_sizes"] is not None else "scatter"
            if node["x_values"] is not None:
                bump(f"{kind} nonzero x", nonzero(node["x_values"]))
                bump(f"{kind} nonzero y", nonzero(values))
            if node["bubble_sizes"] is not None:
                bump("bubble nonzero size", nonzero(node["bubble_sizes"]))
    return c


REQUIRED = [
    "slides",
    "shapes",
    "groups",
    "placeholders",
    "pictures",
    "tables",
    "merged-origin cells",
    "spanned cells",
    "paragraphs",
    "runs",
    "runs with bold",
    "runs with italic",
    "runs with size",
    "runs with font name",
    "hyperlinks",
    "notes present",
    "notes absent",
    "charts",
    "plots",
    "series",
    "non-None values",
    "None values",
    "x_values",
    "bubble_sizes",
    "multi-level categories",
    "core properties",
    "rotation not zero",
    "underline true",
    "underline false",
    "underline str",
    "level above zero",
    "paragraphs with a line break",
    "paragraphs with field text or breaks",
    "external relationships",
    "placeholder with geometry",
    "scatter nonzero x",
    "scatter nonzero y",
    "bubble nonzero x",
    "bubble nonzero y",
    "bubble nonzero size",
]


def missing(total: dict[str, int]) -> list[str]:
    return [key for key in REQUIRED if not total.get(key)]


def merge(into: dict[str, int], more: dict[str, int]) -> None:
    for key, n in more.items():
        into[key] = into.get(key, 0) + n


def deepcopy(tree):
    return copy.deepcopy(tree)


class Unread:
    """A collection of sources that fails the test if anything iterates it."""

    def __iter__(self):
        raise AssertionError("the sources were read")


def rewrite(path: pathlib.Path, edits: dict) -> bytes:
    """The package at `path` with the members named in `edits` replaced by `edit(old_bytes)`."""
    import io
    import zipfile

    out = io.BytesIO()
    with (
        zipfile.ZipFile(path) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename in edits:
                data = edits.pop(info.filename)(data)
            dst.writestr(info, data)
    assert not edits, f"members not found: {sorted(edits)}"
    return out.getvalue()


def replace_once(old: bytes, new: bytes):
    def edit(data: bytes) -> bytes:
        assert data.count(old) >= 1, old
        return data.replace(old, new, 1)

    return edit


def json_form(tree):
    """The tree as the native JSON writer states it: no class tags, non-finite floats as null."""
    if isinstance(tree, dict):
        return {k: json_form(v) for k, v in tree.items() if k != "_"}
    if isinstance(tree, (list, tuple)):
        return [json_form(v) for v in tree]
    if isinstance(tree, float) and not math.isfinite(tree):
        return None
    return tree
