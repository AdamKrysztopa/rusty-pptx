"""Scenarios the plugin's own tests plant (run with RUSTY_PPTX_SCENARIO_DIR pointing here)
against the synthetic libraries; never collected in a normal run."""

from tests.oracle.harness import scenario


@scenario
def scn_agree(m, out):
    return 7


@scenario
def scn_differs(m, out):
    return m.root.length()


@scenario
def scn_agree_second(m, out):
    return 8


@scenario
def scn_dies_first_line(m, out):
    empty = list(range(0))
    return empty[0]


@scenario(ends_in_raise="b")
def scn_declared_raise_ok(m, out):
    m.record("a", 1)
    m.record("b", 2)
    raise ValueError("meant to be left uncaught")


@scenario(ends_in_raise="b")
def scn_declared_raise_dies_early(m, out):
    m.record("a", 1)
    raise ValueError("died after a, declared b")


@scenario(ends_in_raise="b")
def scn_declared_raise_returns(m, out):
    m.record("b", 2)
    return 3


@scenario(min_results=2)
def scn_returns_early(m, out):
    m.record("only", 1)


@scenario(min_results=2)
def scn_enough_results(m, out):
    m.record("one", 1)
    m.record("two", 2)
