"""`pptx` and `rusty_pptx` in one interpreter, imported in either order.

Each run is a fresh process. Neither import may register into the other's part factory or enum
tables, and each library's default presentation saves what it saves when imported alone.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

from tests.oracle.canon import compare

REPO = pathlib.Path(__file__).resolve().parents[1]
LIBRARIES = ("pptx", "rusty_pptx")
ORDERS = (LIBRARIES, LIBRARIES[::-1])

CHILD = """
import importlib, io, json, pathlib, sys
out = pathlib.Path(sys.argv[1])
sys.path[:0] = sys.argv[2:3] if sys.argv[2] else []
names = sys.argv[3:]

def held(name):
    factory = importlib.import_module(name + ".opc.package").PartFactory
    found = {"PartFactory": factory, "PartFactory.part_type_for": factory.part_type_for}
    for content_type, cls in factory.part_type_for.items():
        found[f"part_type_for[{content_type}]"] = cls
    for module_name in ("action", "chart", "dml", "lang", "shapes", "text"):
        module = importlib.import_module(f"{name}.enum.{module_name}")
        for attr, cls in sorted(vars(module).items()):
            if isinstance(cls, type) and hasattr(cls, "__members__"):
                found[f"enum.{module_name}.{attr}"] = cls
                for member, value in cls.__members__.items():
                    found[f"enum.{module_name}.{attr}.{member}"] = value
    return found

roots, first = {}, {}
for name in names:
    roots[name] = importlib.import_module(name)
    # Taken before the next library is imported: these are the objects that import must keep.
    first[name] = held(name)
state = {}
for name in names:
    now = held(name)
    state[name] = {
        "replaced": [k for k, v in first[name].items() if now.get(k) is not v],
        "parts": {
            k: f"{v.__module__}.{v.__qualname__}"
            for k, v in now["PartFactory.part_type_for"].items()
        },
        "enums": {
            k: [int(v) if isinstance(v, int) else str(v.value),
                getattr(v, "xml_value", None), type(v).__module__]
            for k, v in now.items() if k.startswith("enum.") and k.count(".") == 3
        },
    }
    stream = io.BytesIO()
    roots[name].Presentation().save(stream)
    (out / (name + ".pptx")).write_bytes(stream.getvalue())
if len(names) == 2:
    a, b = (first[name] for name in names)
    state["shared"] = [k for k in a if k in b and a[k] is b[k]]
(out / "state.json").write_text(json.dumps(state), "utf-8")
"""


def run(out: pathlib.Path, names, extra: str = "") -> tuple[dict, dict]:
    out.mkdir(parents=True)
    done = subprocess.run(
        [sys.executable, "-I", "-c", CHILD, str(out), extra, *names],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    state = json.loads((out / "state.json").read_text("utf-8"))
    return state, {n: (out / f"{n}.pptx").read_bytes() for n in names}


def interference(tmp_path: pathlib.Path, extra: str = "") -> list[str]:
    """What one library's import changes in the other, over both import orders."""
    alone = {}
    for name in LIBRARIES:
        state, saved = run(tmp_path / name, [name])
        alone[name] = state[name], saved[name]
    problems = []
    for order in ORDERS:
        label = " then ".join(order)
        state, saved = run(tmp_path / "_".join(order), order, extra)
        problems += [f"{label}: {key} is shared" for key in state["shared"]]
        for name in LIBRARIES:
            problems += [
                f"{label}: {name} {key} was replaced" for key in state[name]["replaced"]
            ]
            want_state, want_saved = alone[name]
            for table in ("parts", "enums"):
                if state[name][table] != want_state[table]:
                    problems.append(f"{label}: {name} {table} table changed")
            problems += [
                f"{label}: {name} package: {diff}"
                for diff in compare(want_saved, saved[name])
            ]
    return problems


def test_either_import_order_leaves_both_libraries_as_imported_alone(tmp_path):
    assert interference(tmp_path) == []


def test_each_library_registers_only_its_own_classes(tmp_path):
    state, _ = run(tmp_path / "both", LIBRARIES)
    for name in LIBRARIES:
        classes = state[name]["parts"].values()
        assert classes and all(c.startswith(name + ".") for c in classes), classes
        members = state[name]["enums"].values()
        assert members and all(m[2].startswith(name + ".") for m in members)
    assert state["pptx"]["parts"].keys() == state["rusty_pptx"]["parts"].keys()


# A registered class swapped for another of the same module and name.
TWIN_PART_CLASS = (
    "_k, _v = next(iter(_f.part_type_for.items())); "
    "_f.part_type_for[_k] = type(_v.__name__, (_v,), "
    "{'__module__': _v.__module__, '__qualname__': _v.__qualname__})"
)


@pytest.mark.parametrize(
    ("write", "table"),
    [
        ("_f.part_type_for['planted/type'] = _f", "pptx parts table changed"),
        ("_t.PP_ALIGN.CENTER.xml_value = 'planted'", "pptx enums table changed"),
        (
            "__import__('importlib').reload(_t)",
            "pptx enum.text.PP_ALIGN.CENTER was replaced",
        ),
        (
            "_old = _f.part_type_for; _f.part_type_for = dict(_old)",
            "pptx PartFactory.part_type_for was replaced",
        ),
        (
            TWIN_PART_CLASS,
            "pptx part_type_for[",
        ),
    ],
)
def test_the_check_sees_a_write_into_the_other_library(tmp_path, write, table):
    import rusty_pptx

    planted = tmp_path / "planted"
    shutil.copytree(pathlib.Path(rusty_pptx.__file__).parent, planted / "rusty_pptx")
    with (planted / "rusty_pptx" / "__init__.py").open("a", encoding="utf-8") as init:
        init.write(
            "\nimport sys as _sys\n"
            "if 'pptx' in _sys.modules:\n"
            "    from pptx.opc.package import PartFactory as _f\n"
            "    from pptx.enum import text as _t\n"
            f"    {write}\n"
        )
    problems = interference(tmp_path, str(planted))
    assert any(p.startswith(f"pptx then rusty_pptx: {table}") for p in problems), (
        problems
    )
