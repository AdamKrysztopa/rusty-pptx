"""The scenarios' MRO helpers record every class: a native base declared again under its own name
is a difference from python-pptx, which has the class once."""

from __future__ import annotations

from types import SimpleNamespace

from tests.chart_shells import mro_names as shell_names
from tests.oracle.scenarios import test_chart_data, test_chart_point, test_chart_series

BASE = type("Plot", (), {})
REPEATED = type("Plot", (BASE,), {})
NAMES = ["Plot", "Plot", "object"]


def recorded_by_chart_data():
    seen = {}
    m = SimpleNamespace(record=seen.__setitem__)
    test_chart_data.mro_names(m, "mro", REPEATED)
    return seen["mro"]


def test_a_repeated_class_name_stays_in_the_recorded_mro():
    assert {
        "chart_data": recorded_by_chart_data(),
        "chart_point": test_chart_point.mro_names(REPEATED),
        "chart_series": test_chart_series.mro_names(REPEATED),
        "chart_shells": shell_names(REPEATED),
    } == dict.fromkeys(
        ("chart_data", "chart_point", "chart_series", "chart_shells"), NAMES
    )
