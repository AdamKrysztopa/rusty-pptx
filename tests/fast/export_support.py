"""Shared by the text and Markdown export tests: the python-pptx reference run and the flags."""

from __future__ import annotations

import functools
import itertools
import json
import pathlib
import tempfile

from tests import child_watch
from tests.fast import support

ORACLE_EXPORTS = support.REPO / "tests" / "fast" / "oracle_exports.py"
FLAGS = list(itertools.product((False, True), repeat=2))


def key(notes: bool, tables: bool) -> str:
    return f"notes={int(notes)},tables={int(tables)}"


def run_reference(path: pathlib.Path, *extra: str) -> dict:
    """What python-pptx reads for `path`: `records` and `markdown` per flag combination, and the
    parts its walk changed or renamed."""
    with tempfile.TemporaryDirectory() as scratch:
        out = pathlib.Path(scratch) / "reference.json"
        verdict = child_watch.run(
            [
                support.oracle_python(),
                "-I",
                str(ORACLE_EXPORTS),
                str(path),
                str(out),
                *extra,
            ],
            support.ORACLE_TIMEOUT,
        )
        assert verdict.kind == "ok", (
            f"{path.name}: {verdict.kind} {verdict.stderr[-2000:]}"
        )
        return json.loads(out.read_text("utf-8"))


@functools.cache
def reference(path: pathlib.Path) -> dict:
    return run_reference(path)


def as_dict(record) -> dict:
    return {
        "index": record.index,
        "slide_id": record.slide_id,
        "title": record.title,
        "text": record.text,
        "notes": record.notes,
        "hidden": record.hidden,
    }


def candidate_records(path, notes: bool, tables: bool) -> list[dict]:
    from rusty_pptx import fast

    return [as_dict(r) for r in fast.extract_text(path, notes=notes, tables=tables)]


def corpus_ids(paths):
    return [str(p.relative_to(support.REPO)) for p in paths]
