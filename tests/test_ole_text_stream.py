"""The two OLE cases the differential scenarios leave out (`scn_ole_failure_states`,
`scn_embedded_ole_part_reltypes`): an object file that reads text. python-pptx keeps the `str` as
the part's blob and `zipfile` encodes it at save; so does a rusty_pptx part (T30b-040)."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

SCRIPT = """
import importlib, io, json, sys, zipfile
root, case = sys.argv[1:]
prs = importlib.import_module(root).Presentation()
PROG_ID = importlib.import_module(root + ".enum.shapes").PROG_ID
slide = prs.slides.add_slide(prs.slide_layouts[6])
text = io.StringIO("x")
seen = {}
try:
    if case == "add_ole_object":
        frame = slide.shapes.add_ole_object(text, PROG_ID.XLSX, 1, 2)
        seen["result"] = type(frame).__name__
    else:
        seen["result"] = slide.part.add_embedded_ole_object_part(PROG_ID.XLSX, text)
except Exception as exc:
    seen["result"] = f"{type(exc).__name__}: {exc}"
seen["shapes"] = len(slide.shapes)
seen["rels"] = sorted(r.reltype.rsplit("/", 1)[-1] for r in slide.part.rels.values())
sink = io.BytesIO()
prs.save(sink)
with zipfile.ZipFile(sink) as saved:
    seen["embedded"] = [
        [name, saved.read(name).decode()]
        for name in saved.namelist()
        if "embeddings" in name
    ]
print(json.dumps(seen))
"""
CASES = {"add_ole_object": "GraphicFrame", "add_embedded_ole_object_part": "rId2"}


def outcome(root, case):
    done = subprocess.run(
        [sys.executable, "-c", SCRIPT, root, case],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, (root, done.stderr[-600:])
    return json.loads(done.stdout)


@pytest.mark.parametrize("case", CASES)
def test_a_text_object_file_ends_like_upstream(case):
    theirs = outcome("pptx", case)
    assert theirs["result"] == CASES[case], theirs
    assert [blob for _, blob in theirs["embedded"]] == ["x"], theirs
    assert outcome("rusty_pptx", case) == theirs
