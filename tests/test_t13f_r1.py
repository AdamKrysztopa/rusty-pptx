"""T13f round 1 (blind review X-I1 .. X-M2): what the kit fix K1 closes, proved on the DrawingML
classes, and the batch's own corrections (kit repr, factory `cls`, zero-sized chains, bench marks)."""

from __future__ import annotations

import functools
import inspect
import json
import pathlib
import re
import subprocess
import sys
from importlib import import_module

import pytest
from rusty_pptx.util import lazyproperty

from tests.test_t13f_kit import CLASSES, IDS, SKIP, lib_elements, outcome, pair

ROOT = pathlib.Path(__file__).resolve().parent.parent
DML_RS = ROOT / "crates" / "rusty-pptx-py" / "src" / "dml.rs"


def described(value):
    """What `inspect` says of one member, or the error it raises."""
    try:
        return str(inspect.signature(value))
    except (TypeError, ValueError) as error:
        return f"{type(error).__name__}"


def members_of(cls, accessors: bool):
    """(member, function whose signature is compared): the methods of a class, or its accessors."""
    for name in sorted(set(vars(cls)) - SKIP):
        raw = inspect.getattr_static(cls, name)
        if isinstance(raw, property):
            if accessors:
                for part in ("fget", "fset"):
                    function = getattr(raw, part)
                    if function is not None:
                        yield f"{name}.{part}", function
        elif isinstance(raw, lazyproperty) or type(raw).__name__ == "lazyproperty":
            if accessors:
                yield f"{name}._fget", raw._fget
        elif isinstance(raw, (classmethod, staticmethod)):
            if not accessors:
                yield name, getattr(cls, name)
        elif callable(raw) and not accessors:
            yield name, raw


def compare_signatures(module, name, accessors):
    theirs, ours = pair(module, name)
    ours_members = dict(members_of(ours, accessors))
    compared = 0
    for member, function in members_of(theirs, accessors):
        assert member in ours_members, member
        assert described(ours_members[member]) == described(function), member
        compared += 1
    return compared


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_every_method_signature_matches_upstream(module, name):
    compare_signatures(module, name, accessors=False)


@pytest.mark.parametrize(("module", "name"), CLASSES, ids=IDS)
def test_every_accessor_signature_matches_upstream(module, name):
    compare_signatures(module, name, accessors=True)


def test_a_gradient_stops_len_takes_self_by_keyword_as_upstream():
    results = {}
    for lib in ("pptx", "rusty_pptx"):
        fill = import_module(lib + ".dml.fill")
        _, _, gs_lst = lib_elements(lib)
        results[lib] = outcome(
            lambda f=fill, g=gs_lst: f._GradientStops.__len__(self=f._GradientStops(g))
        )
    assert results["pptx"] == results["rusty_pptx"]


def test_repr_of_the_mixin_classes_is_not_a_partialmethod():
    for module, name in (
        ("dml.color", "ColorFormat"),
        ("dml.fill", "FillFormat"),
        ("dml.fill", "_GradientStops"),
    ):
        _, ours = pair(module, name)
        assert not isinstance(vars(ours).get("__repr__"), functools.partialmethod), name
        assert "__repr__" in vars(ours), name


def test_repr_of_the_mixin_classes_is_the_text_upstream_gives():
    for module, name, args in (
        ("dml.color", "ColorFormat", (None, None)),
        ("dml.fill", "FillFormat", (None, None)),
        ("dml.fill", "_GradientStops", ("gs",)),
    ):
        theirs, ours = pair(module, name)
        a = repr(theirs(*args)).split(" at ")[0]
        b = repr(ours(*args)).split(" at ")[0]
        assert a == b, name


def factory_calls(lib: str, which: str):
    color = import_module(lib + ".dml.color")
    fill = import_module(lib + ".dml.fill")
    srgb, solid, _ = lib_elements(lib)
    if which == "color":
        factory, good = color._Color, srgb
    else:
        factory, good = fill._Fill, solid
    sub = type("Sub", (factory,), {})
    instance = factory(None)
    calls = [
        lambda: factory.__new__(1, None),
        lambda: factory.__new__(1, good),
        lambda: factory.__new__(1, 2),
        lambda: factory.__new__(int, None),
        lambda: factory.__new__(int, good),
        lambda: factory.__new__(None, None),
        lambda: factory.__new__("x", good),
        lambda: factory.__new__(
            cls=1, **{("xClr" if which == "color" else "xFill"): None}
        ),
        lambda: factory.__new__(),
        lambda: factory.__new__(1),
        lambda: factory.__new__(factory, None),
        lambda: factory.__new__(factory, good),
        lambda: factory.__new__(sub, good),
        lambda: factory.__new__(instance, None),
        lambda: factory.__new__(instance, good),
        lambda: sub(good),
        lambda: factory(good),
    ]
    return [outcome(call) for call in calls]


@pytest.mark.parametrize("which", ["color", "fill"])
def test_factory_new_rejects_a_bad_cls_as_upstream_does(which):
    assert factory_calls("rusty_pptx", which) == factory_calls("pptx", which)


def full_outcome(call):
    try:
        got = call()
    except BaseException as error:  # noqa: BLE001
        return ("raise", type(error).__name__, str(error))
    return ("ok", type(got).__name__)


@pytest.mark.parametrize("which", ["color", "fill"])
def test_factory_new_messages_are_upstreams(which):
    def run(lib):
        mod = import_module(f"{lib}.dml.{which}")
        factory = mod._Color if which == "color" else mod._Fill
        return [
            full_outcome(lambda: factory.__new__(1, None)),
            full_outcome(lambda: factory.__new__(int, None)),
            full_outcome(lambda: factory.__new__(None, None)),
        ]

    assert run("rusty_pptx") == run("pptx")
    assert all(row[0] == "raise" and row[1] == "TypeError" for row in run("pptx"))


CHAINS = {
    "color": [
        "ColorBase",
        "Color",
        "HslColor",
        "NoneColor",
        "PrstColor",
        "SchemeColor",
        "ScRgbColor",
        "SRgbColor",
        "SysColor",
    ],
    "fill": [
        "FillBase",
        "Fill",
        "BlipFill",
        "GradFill",
        "GrpFill",
        "NoFill",
        "NoneFill",
        "PattFill",
        "SolidFill",
    ],
}


@pytest.mark.parametrize("name", CHAINS["color"] + CHAINS["fill"])
def test_every_struct_of_both_factory_chains_is_asserted_zero_sized(name):
    text = DML_RS.read_text()
    assertion = r"const _: \(\) = assert!\(size_of::<%s>\(\) == 0\);"
    if re.search(rf"pub struct {name};", text):
        assert re.search(assertion % name, text), name
    else:
        assert re.search(rf"(?:color|fill)_subclass!\(\s*{name},", text), name
        assert re.search(assertion % r"\$rust", text), name


@pytest.mark.parametrize("file", ["before", "after"])
def test_committed_perf_rows_carry_provisional_and_the_load(file):
    path = ROOT / "bench" / "results" / f"T13f-rows-{file}.json"
    meta = json.loads(path.read_text())["_meta"]
    assert meta["provisional"] is True
    assert meta["load_average"]


FRESH = """
import importlib, json, sys
lib, which, mode = sys.argv[1:4]
module = importlib.import_module(lib + ".dml." + which)
factory = module._Color if which == "color" else module._Fill
if mode == "warmed_by_successes":
    for _ in range(5):
        factory(None)
rows = []
for _ in range(12):
    try:
        factory.__new__(None, None)
        rows.append("no error")
    except TypeError as error:
        rows.append(str(error))
print(json.dumps(rows))
"""


def fresh_none_cls(lib: str, which: str, mode: str) -> list[str]:
    done = subprocess.run(
        [sys.executable, "-I", "-c", FRESH, lib, which, mode],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    )
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.parametrize("mode", ["cold", "warmed_by_successes"])
@pytest.mark.parametrize("which", ["color", "fill"])
def test_factory_new_with_cls_none_says_what_the_running_interpreter_says(which, mode):
    """The first execution of upstream's `super(_Color, cls).__new__` line and the later ones word
    this error differently on 3.13 (and alike on 3.9): twelve calls in a fresh process, each
    interpreter, must equal the oracle's twelve."""
    theirs = fresh_none_cls("pptx", which, mode)
    assert fresh_none_cls("rusty_pptx", which, mode) == theirs
    assert all("super" in row for row in theirs)


def run_depth(lib: str) -> dict[str, list[int]]:
    done = subprocess.run(
        [sys.executable, "-I", str(ROOT / "bench" / "k1_depth.py"), "--lib", lib],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    )
    rows: dict[str, list[int]] = {}
    for line in done.stdout.splitlines():
        match = re.match(r"\S+\s+(\S+)\s+(.*)", line)
        assert match, line
        rows[match.group(1)] = [int(c.split("=")[1]) for c in match.group(2).split()]
    return rows


PRE_MIGRATION_NATIVE = {
    "ColorFormat.__init__": [98, 498, 1249],
    "FillFormat.solid": [97, 497, 1427],
}


@pytest.mark.skipif(
    sys.version_info[:2] != (3, 13),
    reason="the pre-migration native numbers were measured on CPython 3.13, and python-pptx's own "
    "recursion at limit 10000 overflows the C stack on 3.9",
)
@pytest.mark.parametrize("row", sorted(PRE_MIGRATION_NATIVE))
def test_first_failing_depth_is_at_or_toward_python_pptx(row):
    """K1 ruling 5: at limits 200 / 1000 / 10000 the first failing depth lies between the
    pre-migration native number and python-pptx's, never further than the native one."""
    python = run_depth("pptx")[row]
    candidate = run_depth("rusty_pptx")[row]
    for limit, native, up, got in zip(
        (200, 1000, 10000),
        PRE_MIGRATION_NATIVE[row],
        python,
        candidate,
    ):
        assert min(native, up) <= got <= max(native, up), (row, limit, native, up, got)
