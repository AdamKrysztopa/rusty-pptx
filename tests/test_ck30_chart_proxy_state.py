"""Chart proxies expose the state that upstream keeps in their dictionaries."""

import pytest


@pytest.mark.parametrize(
    "module,name,with_part",
    [
        ("chart.marker", "Marker", False),
        ("chart.chart", "ChartTitle", False),
        ("chart.axis", "AxisTitle", False),
        ("chart.axis", "MajorGridlines", False),
        ("dml.chtfmt", "ChartFormat", False),
        ("chart.chart", "Chart", True),
    ],
)
def test_chart_proxy_dictionary_tracks_element_and_part(module, name, with_part):
    from importlib import import_module

    oracle = getattr(import_module("pptx." + module), name)
    actual = getattr(import_module("rusty_pptx." + module), name)
    element, part = object(), object()
    args = (element, part) if with_part else (element,)
    source, target = oracle(*args), actual(*args)
    assert vars(target) == vars(source)
    replacement = object()
    target._element = replacement
    assert vars(target)["_element"] is replacement
    vars(target)["_element"] = element
    assert target.element is element
    if with_part:
        target._part = replacement
        assert vars(target)["_part"] is replacement
        vars(target)["_part"] = part
        assert target.part is part
