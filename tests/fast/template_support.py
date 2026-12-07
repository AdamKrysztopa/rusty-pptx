"""What the fill tests share: the data of the fixture deck, the strict comparison against what
the pinned python-pptx saves for the reference fill, and what it reads back."""

from __future__ import annotations

import importlib
import io
import json
import pathlib
import tempfile
import types
import zipfile

from tests import child_watch
from tests.fast import support
from tests.fast.edit_support import (
    changed_between,
    members,
    names,
    spliced,
    untouched_exactly,
)

canon = importlib.import_module("tests.oracle.canon.compare")

FACTS_SCRIPT = pathlib.Path(__file__).with_name("oracle_template.py")
FILL_SCRIPT = pathlib.Path(__file__).with_name("oracle_fill.py")

SALES = {
    "categories": ["Q1", "Q2", "Q3"],
    "series": [
        {"name": "North", "values": [1.5, None, 3]},
        {"name": "South <&>", "values": [4, 5.0, 6]},
    ],
}

ITEMS = [
    {"title": "A", "amount": "1"},
    {"title": "B & <b>", "amount": "2", "currency": "EUR"},
    {"title": "C", "amount": "3"},
]

FULL = {
    "name": "Ada",
    "company": "Acme",
    "url": "https://example.com/x",
    "missing_one": "ZZ",
    "currency": "USD",
    "total": "6",
    "items": ITEMS,
    "more": [],
    "sales": SALES,
    "unused": "never read",
}

REPORT_FIELDS = (
    "replacements",
    "row_templates_expanded",
    "rows_inserted",
    "charts_updated",
    "missing_keys",
)


def as_dict(report) -> dict:
    return {name: getattr(report, name) for name in REPORT_FIELDS}


def run_child(script: pathlib.Path, *args) -> None:
    verdict = child_watch.run(
        [
            support.oracle_python(),
            "-I",
            str(script),
            str(support.REPO),
            *map(str, args),
        ],
        support.ORACLE_TIMEOUT,
    )
    assert verdict.kind == "ok", f"{verdict.kind} {verdict.stderr[-2000:]}"


def facts(path: pathlib.Path, script: pathlib.Path = FACTS_SCRIPT) -> dict:
    """The deck as the pinned python-pptx reads it, which must leave the package as it was."""
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch) / "facts.json"
        run_child(script, path, out)
        got = json.loads(out.read_text("utf-8"))
    assert got["renamed"] == [], f"reading renamed {got['renamed']}"
    assert got["changed"] == [], f"reading changed {got['changed']}"
    return got


def reference(src: pathlib.Path, data: dict, *, missing: str = "error"):
    """The pinned python-pptx on the same fill: `control` (its save of `src` unedited) and
    `edited` with the report and the parts it changed, or `error` as (class name, first
    argument)."""
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch)
        spec = out / "spec.json"
        spec.write_text(json.dumps({"data": data, "missing": missing}), "utf-8")
        run_child(FILL_SCRIPT, src, spec, out)
        result = json.loads((out / "result.json").read_text("utf-8"))
        control = (out / "control.pptx").read_bytes()
        if "error" in result:
            return types.SimpleNamespace(control=control, error=tuple(result["error"]))
        assert result["renamed"] == [], result["renamed"]
        report = result["report"]
        report["missing_keys"] = tuple(report["missing_keys"])
        return types.SimpleNamespace(
            control=control,
            edited=(out / "filled.pptx").read_bytes(),
            report=report,
            touched=result["changed"],
            error=None,
        )


def compared(fast_bytes: bytes, expected: bytes, books: frozenset[str]):
    """The strict diffs, and the members the comparator was actually handed."""
    seen: list[str] = []
    inner = canon._compare_member

    def spy(name, *args):
        seen.append(name)
        inner(name, *args)

    canon._compare_member = spy
    try:
        diffs = canon.compare(fast_bytes, expected, generated_workbooks=books)
    finally:
        canon._compare_member = inner
    return diffs, seen


def agree(src: pathlib.Path, dst: pathlib.Path, report, data: dict, **options):
    """The fill agrees with python-pptx's: report, changed members, every payload and the
    members it left alone. The expected package is the source with the members python-pptx's
    fill changed, which takes its serializer churn out; a regenerated workbook is compared by
    its worksheet facts. Returns the changed members and those the comparator was handed."""
    source = src.read_bytes()
    fast_bytes = dst.read_bytes()
    want = reference(src, data, **options)
    assert want.error is None, want.error
    got = as_dict(report)
    got["missing_keys"] = tuple(got["missing_keys"])
    assert got == want.report
    changed = changed_between(want.control, want.edited)
    assert want.touched == [f"bytes /{n}" for n in changed]
    books = frozenset(n for n in changed if n.endswith(".xlsx"))
    diffs, seen = compared(fast_bytes, spliced(source, want.edited, changed), books)
    assert [str(d) for d in diffs] == []
    assert sorted(seen) == sorted(
        n for n in names(source) if n != "[Content_Types].xml"
    )
    assert sorted(changed_between(source, fast_bytes)) == changed
    assert sorted(report.changed_parts) == [f"/{n}" for n in changed]
    untouched_exactly(source, fast_bytes, changed)
    return types.SimpleNamespace(changed=changed, compared=seen)


def plant(source: bytes, fast_bytes: bytes, want, member: str, edit):
    """The strict comparison with one member of the expected side changed by `edit`."""
    changed = changed_between(want.control, want.edited)
    books = frozenset(n for n in changed if n.endswith(".xlsx"))
    expected = members(spliced(source, want.edited, changed))
    expected[member] = edit(expected[member])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in expected.items():
            z.writestr(name, body)
    return compared(fast_bytes, out.getvalue(), books)[0]
