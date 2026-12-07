"""Fix round 1 of T23: each test fails on the code the review froze and passes on the fix."""

import gc
import json
import subprocess
import sys
import weakref

import pptx
import pytest
import rusty_pptx

from tests.probe_stack import argv

LIBS = pytest.mark.parametrize("lib", [pptx, rusty_pptx], ids=["pptx", "rusty_pptx"])

NESTED = """
import importlib, resource, sys
from types import SimpleNamespace
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
sys.setrecursionlimit({limit})
table_module = importlib.import_module("{root}.table")
oxml_module = importlib.import_module("{root}.oxml.table")
Table = table_module.Table
real = Table(oxml_module.CT_Table.new_tbl(1, 1, 100, 100), None)
if {nonempty} == 2:
    row = real._tbl.xpath("a:tr")[0]
    for tc in row.xpath("a:tc"):
        row.remove(tc)
it = real.iter_cells() if {nonempty} else iter(())
for _ in range({depth}):
    table = Table(SimpleNamespace(iter_tcs=lambda it=it: it), None)
    it = table.iter_cells()
try:
    next(it)
    print("yielded")
except BaseException as exc:
    print(type(exc).__name__)
print("finished")
"""


def run_nested(root, limit, depth, nonempty):
    run = subprocess.run(
        argv(
            NESTED.format(root=root, limit=limit, depth=depth, nonempty=nonempty),
            isolated=False,
        ),
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert run.returncode == 0, (root, limit, depth, run.returncode, run.stderr[-300:])
    return run.stdout.split()


@pytest.mark.parametrize("nonempty", [0, 1, 2])
@pytest.mark.parametrize("limit", [200, 1000, 10000, 100000])
def test_nested_table_iterators_are_stack_safe(limit, nonempty):
    outcome = {
        root: run_nested(root, limit, 10000, nonempty)
        for root in ("pptx", "rusty_pptx")
    }
    assert outcome["rusty_pptx"][-1] == "finished"
    assert outcome["rusty_pptx"] == outcome["pptx"]


@pytest.mark.parametrize("limit", [300, 1000])
@pytest.mark.parametrize("nonempty", [1, 2])
def test_nested_table_iterators_fail_at_the_depth_upstream_fails(nonempty, limit):
    first_failing = {}
    for root in ("pptx", "rusty_pptx"):
        for depth in range(limit - 12, limit + 2):
            if run_nested(root, limit, depth, nonempty)[0] != "yielded":
                first_failing[root] = depth
                break
    assert first_failing["rusty_pptx"] == first_failing["pptx"]


@LIBS
def test_frame_factory_preserves_token_like_names(lib):
    import importlib

    frame_class = importlib.import_module(lib.__name__ + ".oxml.shapes.graphfrm")
    frame_class = frame_class.CT_GraphicalObjectFrame
    names = []
    for name in ("{X}", "{X}-{CY}", "{NAME}{ID}", "Totals {Y}", "{CX}{CY}{X}{Y}"):
        frame = frame_class.new_graphicFrame(1, name, 11, 22, 33, 44)
        names.append(frame.xpath("p:nvGraphicFramePr/p:cNvPr")[0].get("name"))
    assert names == ["{X}", "{X}-{CY}", "{NAME}{ID}", "Totals {Y}", "{CX}{CY}{X}{Y}"]
    table = frame_class.new_table_graphicFrame(2, "{CY}", 1, 1, 5, 6, 7, 8)
    assert table.xpath("p:nvGraphicFramePr/p:cNvPr")[0].get("name") == "{CY}"
    ids = frame_class.new_graphicFrame("{NAME}", "n", 1, 2, 3, 4)
    assert ids.xpath("p:nvGraphicFramePr/p:cNvPr")[0].get("id") == "{NAME}"


def one_cell_table(lib):
    import importlib

    table_class = importlib.import_module(lib.__name__ + ".table").Table
    new_tbl = importlib.import_module(lib.__name__ + ".oxml.table").CT_Table.new_tbl
    return table_class(new_tbl(1, 1, 100, 100), None)


@LIBS
def test_exhausted_table_iterator_releases_parent(lib):
    table = one_cell_table(lib)
    it = table.iter_cells()
    owner = weakref.ref(table)
    del table
    assert len(list(it)) == 1
    gc.collect()
    assert owner() is None


@LIBS
def test_failed_table_iterator_releases_parent(lib):
    import importlib
    from types import SimpleNamespace

    class Broken:
        def __iter__(self):
            return self

        def __next__(self):
            raise ValueError("broken source")

    table_class = importlib.import_module(lib.__name__ + ".table").Table
    table = table_class(SimpleNamespace(iter_tcs=Broken), None)
    it = table.iter_cells()
    owner = weakref.ref(table)
    del table
    with pytest.raises(ValueError, match="broken source"):
        next(it)
    gc.collect()
    assert owner() is None
    with pytest.raises(StopIteration):
        next(it)


@LIBS
def test_margin_helper_preserves_proxy_attribute_assignment(lib):
    import importlib

    cell_class = importlib.import_module(lib.__name__ + ".oxml.table").CT_TableCell
    tc = cell_class.new()
    props = tc.xpath("a:tcPr")[0]
    tc._set_marX("custom_margin", 9)
    assert props.custom_margin == 9
    tc._set_marX("marL", 5)
    assert tc.marL == 5


@LIBS
def test_margin_getter_converts_the_default_once(lib):
    import importlib

    cell_class = importlib.import_module(lib.__name__ + ".oxml.table").CT_TableCell
    calls = []

    class Counted:
        def __index__(self):
            calls.append(1)
            return 5

        def __int__(self):
            calls.append(1)
            return 5

    tc = cell_class.new()
    tc.remove(tc.xpath("a:tcPr")[0])
    assert tc._get_marX("marL", Counted()) == 5
    assert len(calls) == 1


CHAIN = """
import importlib, itertools, json, resource, sys
from types import SimpleNamespace
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
root = sys.argv[1]
spec = json.loads(sys.stdin.read())
sys.setrecursionlimit(spec["limit"])
Table = importlib.import_module(root + ".table").Table
new_tbl = importlib.import_module(root + ".oxml.table").CT_Table.new_tbl
real = Table(new_tbl(1, 1, 100, 100), None)


class Broken:
    def __iter__(self):
        return self

    def __next__(self):
        raise ValueError("broken")


def pygen(source):
    for item in source:
        yield item


class PyIt:
    def __init__(self, source):
        self.source = source

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.source)


sources = {
    "real": lambda: real.iter_cells(),
    "empty": lambda: iter(()),
    "broken": Broken,
}
it = sources[spec["src"]]()
for op, count in spec["ops"]:
    for _ in range(count):
        if op == "T":
            table = Table(SimpleNamespace(iter_tcs=lambda it=it: it), None)
            it = table.iter_cells()
        elif op == "I":
            it = itertools.islice(it, None)
        elif op == "G":
            it = pygen(it)
        elif op == "P":
            it = PyIt(it)
        elif op == "M":
            it = map(lambda cell: cell, it)
try:
    value = next(it)
    print("yielded", type(value).__name__)
except BaseException as exc:
    print(type(exc).__name__)
print("finished")
"""


def run_chain(root, limit, src, ops, *, roomy=True):
    spec = json.dumps({"limit": limit, "src": src, "ops": ops})
    run = subprocess.run(
        argv(CHAIN, root, isolated=False, roomy=roomy),
        input=spec,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    return run.returncode, run.stdout.split()


@pytest.mark.skipif(sys.version_info >= (3, 12), reason="legacy CPython stack boundary")
def test_legacy_direct_chain_yields_at_high_recursion_limit():
    """The 3.9 oracle returns at 10,000 direct levels with limit 100,000."""
    expected = run_chain("pptx", 100000, "real", [["T", 10000]])
    assert expected == (0, ["yielded", "_Cell", "finished"])
    assert run_chain("rusty_pptx", 100000, "real", [["T", 10000]]) == expected


@pytest.mark.skipif(sys.version_info >= (3, 12), reason="legacy CPython stack boundary")
def test_legacy_map_chain_rejects_unsafe_stack_without_crashing():
    """The oracle crashes in this cell; the candidate must finish with RecursionError."""
    chain = [[op, 1] for _ in range(10000) for op in ("M", "T")]
    code, output = run_chain("rusty_pptx", 10000, "real", chain, roomy=False)
    assert code == 0
    assert output == ["RecursionError", "finished"]


@LIBS
def test_nested_generator_running_state_and_reentry_match_upstream(lib, monkeypatch):
    """An inner generator remains running during its own cell construction."""
    import importlib
    from types import SimpleNamespace

    table_module = importlib.import_module(lib.__name__ + ".table")
    values = iter([object()])
    inner = table_module.Table(
        SimpleNamespace(iter_tcs=lambda: values), None
    ).iter_cells()
    outer = table_module.Table(
        SimpleNamespace(iter_tcs=lambda: inner), None
    ).iter_cells()
    seen = []

    def observe(value, parent):
        seen.append((inner.gi_running, outer.gi_running))
        if inner.gi_running:
            with pytest.raises(ValueError, match="generator already executing"):
                next(inner)
        return value

    monkeypatch.setattr(table_module, "_Cell", observe)
    assert next(outer) is not None
    assert seen == [(True, True), (False, True)]
    with pytest.raises(StopIteration):
        next(outer)


def test_a_long_chain_spec_does_not_travel_in_argv(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, "finished", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    run_chain("pptx", 1000, "real", [["T", 1]] * 100000)
    assert max(len(arg) for arg in seen[0]) < 100_000


@pytest.mark.parametrize("depth", [3000, 10000, 50000])
@pytest.mark.parametrize("limit", [1000, 10000, 100000])
@pytest.mark.parametrize("middle", ["G", "P", "I", "M"])
def test_nested_table_iterators_through_python_intermediaries_do_not_crash(
    middle, limit, depth
):
    chain = []
    for _ in range(depth):
        chain += [[middle, 1], ["T", 1]]
    expected = run_chain("pptx", limit, "real", chain)
    got = run_chain("rusty_pptx", limit, "real", chain)
    assert got[0] == 0, (got, expected[0])
    # From 3.14 the C limit is the stack itself, and python-pptx yields at depths rusty_pptx does
    # not reach through any intermediary, not only through generators.
    deeper_upstream = middle == "G" or sys.version_info >= (3, 14)
    if expected[0] == 0 and not (deeper_upstream and expected[1][0] == "yielded"):
        assert got[1] == expected[1]
    if expected[0] == 0 and got[1] != expected[1]:
        assert got[1][0] == "RecursionError"


def test_an_empty_source_under_a_deep_chain_of_table_iterators_raises_where_upstream_raises():
    """Each `iter_cells()` is a generator frame upstream, empty source or not: a chain of them
    deeper than the limit is a `RecursionError`, not a quiet end."""

    def first_failing(root, limit):
        for depth in range(limit - 60, limit + 60):
            code, out = run_chain(root, limit, "empty", [["T", depth]])
            assert code == 0
            if out[0] != "StopIteration":
                return depth, out[0]
        return None

    for limit in (200, 1000):
        assert first_failing("rusty_pptx", limit) == first_failing("pptx", limit)
    assert run_chain("rusty_pptx", 200, "empty", [["T", 300]]) == run_chain(
        "pptx", 200, "empty", [["T", 300]]
    )


MIXED = {
    "raising source under a deep chain": ("broken", [["T", 1000]], 1000),
    "table, generator, table": ("real", [["T", 500], ["G", 1], ["T", 500]], 1000),
    "table, islice, table": ("real", [["T", 500], ["I", 1], ["T", 500]], 1000),
}


@pytest.mark.parametrize("name", sorted(MIXED))
@pytest.mark.parametrize("scale", [1, 3])
def test_mixed_table_iterator_chains_fail_at_the_depth_upstream_fails(name, scale):
    src, ops, limit = MIXED[name]
    ops = [[op, count * scale if count > 1 else count] for op, count in ops]
    limit *= scale
    first = {}
    for root in ("pptx", "rusty_pptx"):
        first[root] = []
        for extra in range(-3, 4):
            shifted = [list(o) for o in ops]
            shifted[-1][1] += extra
            code, out = run_chain(root, limit, src, shifted)
            assert code == 0, (root, shifted, code)
            first[root].append(out)
    assert first["rusty_pptx"] == first["pptx"]
