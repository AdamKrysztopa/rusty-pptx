"""contracts/private-signatures.json is what python-pptx 1.0.2 reports for the private members the
binding exposes, and each of them resolves in the candidate."""

from __future__ import annotations

import importlib
import json
import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
ROWS = json.loads((REPO / "contracts" / "private-signatures.json").read_text("utf-8"))[
    "rows"
]


def test_the_file_is_what_upstream_reports():
    done = subprocess.run(
        [sys.executable, "scripts/gen_private_signatures.py", "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def binding_literals():
    found = set()
    for path in (REPO / "crates" / "rusty-pptx-py" / "src").rglob("*.rs"):
        found |= set(re.findall(r'"(pptx\.[A-Za-z_0-9.]+)"', path.read_text("utf-8")))
    return found


def test_every_pptx_member_the_binding_names_exists_in_the_candidate():
    named = [r for r in ROWS if r["id"] in binding_literals()]
    assert named
    for row in named:
        parts = row["id"].split(".")
        for stop in range(len(parts) - 1, 1, -1):
            try:
                owner = importlib.import_module(
                    ".".join(["rusty_pptx", *parts[1:stop]])
                )
            except ImportError:
                continue
            for name in parts[stop:]:
                owner = getattr(owner, name)
            break
        else:
            raise AssertionError(row["id"])


def known_ids():
    ids = set()
    for name in ("public.json", "oxml.json"):
        text = (REPO / "contracts" / name).read_text("utf-8")
        ids |= {row["id"] for row in json.loads(text)["rows"]}
    return ids


def discovered_ids():
    """python-pptx's own members, found with inspect rather than by the generator's walk."""
    import inspect
    import pkgutil

    import pptx
    from pptx.util import lazyproperty

    ids = set()
    for info in pkgutil.walk_packages(pptx.__path__, "pptx.", onerror=lambda _: None):
        if info.name.startswith("pptx.oxml"):
            continue
        module = importlib.import_module(info.name)
        for name, value in vars(module).items():
            if inspect.isfunction(value) and value.__module__ == info.name:
                ids.add(f"{info.name}.{name}")
        for cls in vars(module).values():
            if not inspect.isclass(cls) or cls.__module__ != info.name:
                continue
            ids.add(f"{info.name}.{cls.__qualname__}")
            for name, value in vars(cls).items():
                callable_kind = isinstance(
                    value,
                    (classmethod, staticmethod, property, lazyproperty),
                ) or inspect.isfunction(value)
                if callable_kind:
                    ids.add(f"{info.name}.{cls.__qualname__}.{name}")
    return ids


def test_every_private_member_of_python_pptx_has_a_row():
    have = known_ids() | {row["id"] for row in ROWS}
    missing = sorted(discovered_ids() - have)
    assert missing == [], (len(missing), missing[:12])


def test_no_row_repeats_a_public_row():
    public = known_ids()
    assert sorted(row["id"] for row in ROWS if row["id"] in public) == []


def test_a_class_row_carries_its_mro_and_a_member_row_does_not_need_one():
    classes = [
        row for row in ROWS if row["kind"] == "class" and row["id"].startswith("pptx.")
    ]
    assert classes, "no private class row"
    for row in classes:
        assert row["mro"][0] == row["id"], row["id"]
        assert row["mro"][-1] == "builtins.object", row["id"]
    ids = {row["id"] for row in ROWS}
    assert "pptx.shapes.placeholder._InheritsDimensions._effective_value" in ids
    assert "pptx.shapes.placeholder._InheritsDimensions._base_placeholder" in ids
    assert "pptx.shapes.placeholder._InheritsDimensions._inherited_value" in ids


def test_rows_are_sorted_and_each_has_a_signature_or_is_a_class():
    ids = [row["id"] for row in ROWS]
    assert ids == sorted(ids)
    for row in ROWS:
        assert row["kind"] in {
            "class",
            "function",
            "method",
            "classmethod",
            "staticmethod",
            "property-ro",
            "property-rw",
            "lazyproperty",
        }
        if row["kind"] != "class":
            assert "signature" in row, row["id"]
        if row["kind"] == "property-rw":
            assert "setter" in row, row["id"]


REQUIRED = {
    "pptx.parts.presentation.PresentationPart._next_slide_partname",
    "pptx.shapes.shapetree._BaseShapes._next_shape_id",
    "pptx.chart.xlsx.CategoryWorkbookWriter._column_reference",
    "pptx.shapes.shapetree._NotesSlideShapeFactory",
}


def test_the_members_that_were_once_held_out_have_rows():
    assert REQUIRED <= {row["id"] for row in ROWS}


def test_there_is_no_exclusion_table():
    source = (REPO / "scripts" / "gen_private_signatures.py").read_text("utf-8")
    assert "UNFOLLOWED" not in source


def test_a_module_level_function_has_a_function_row():
    rows = {row["id"]: row for row in ROWS}
    row = rows["pptx.shapes.shapetree._NotesSlideShapeFactory"]
    assert row["kind"] == "function"
    assert "signature" in row
