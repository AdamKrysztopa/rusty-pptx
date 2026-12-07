"""T18 fix round 1: each test runs the same call on python-pptx 1.0.2 and on rusty_pptx."""

from __future__ import annotations

import inspect
import itertools

import pptx.dml.fill as upstream_fill
import pptx.oxml.dml.fill as upstream_oxml_fill
import pytest
import rusty_pptx
import rusty_pptx.dml.fill as ours_fill
import rusty_pptx.oxml.dml.fill as ours_oxml_fill
from pptx.oxml import parse_xml as upstream_parse
from pptx.oxml.ns import nsdecls
from rusty_pptx.oxml import parse_xml as ours_parse

BLIP = f"<a:blipFill {nsdecls('a')}/>"


def srcrect(el):
    return [dict(c.attrib) for c in el]


def crop_outcome(parse, cropping):
    el = parse(BLIP)
    try:
        el.crop(cropping)
    except BaseException as exc:  # noqa: BLE001
        return [type(exc).__name__, str(exc), srcrect(el)]
    return ["ok", srcrect(el)]


def consumed_by_crop(parse, items):
    iterator = iter(items)
    outcome = crop_outcome(parse, iterator)
    return outcome, list(iterator)


def test_crop_consumes_at_most_five_items():
    items = list(range(8))
    up = consumed_by_crop(upstream_parse, items)
    ours = consumed_by_crop(ours_parse, items)
    assert up == ours
    assert up[1] == [5, 6, 7]


class Endless(Exception):
    pass


def endless_but_for_a_guard():
    """Zeros without end, but the 500th request raises, so a reader that does not stop fails fast."""
    for n in itertools.count():
        if n == 500:
            raise Endless("read past the fifth item")
        yield 0


def test_crop_of_an_endless_iterator_raises_at_the_fifth_item():
    up = crop_outcome(upstream_parse, endless_but_for_a_guard())
    ours = crop_outcome(ours_parse, endless_but_for_a_guard())
    assert up[0] == "ValueError"
    assert ours == up


def test_crop_counted_generator_is_read_as_far_as_upstream_reads_it():
    for size in (0, 3, 4, 5, 10):
        seen = []

        def gen(n=size, log=seen):
            for i in range(n):
                log.append(i)
                yield float(i)

        crop_outcome(upstream_parse, gen())
        upstream_seen, seen[:] = list(seen), []
        crop_outcome(ours_parse, gen())
        assert seen == upstream_seen


def test_crop_names_a_non_iterable_by_its_type_name():
    import datetime
    import decimal
    import re

    for value in (
        datetime.date(2020, 1, 1),
        decimal.Decimal(1),
        re.compile("x"),
        5,
        None,
        1.5,
    ):
        assert crop_outcome(ours_parse, value) == crop_outcome(upstream_parse, value)


def test_crop_message_is_the_running_interpreters_unpack_message():
    for value in (
        (1, 2, 3),
        (1, 2, 3, 4, 5),
        [0] * 6,
        {1: 0, 2: 0, 3: 0, 4: 0, 5: 0},
        "abcde",
        "",
    ):
        assert crop_outcome(ours_parse, value) == crop_outcome(upstream_parse, value)


def test_gradient_stops_bases_match_contract():
    names = lambda cls: tuple(c.__name__ for c in cls.__bases__)
    assert names(ours_fill._GradientStops) == names(upstream_fill._GradientStops)
    assert [c.__name__ for c in ours_fill._GradientStops.__mro__] == [
        c.__name__ for c in upstream_fill._GradientStops.__mro__
    ]


def test_gradient_stops_len_accepts_self_keyword():
    up = upstream_fill._GradientStops([])
    ours = ours_fill._GradientStops([])
    assert upstream_fill._GradientStops.__len__(self=up) == 0
    assert ours_fill._GradientStops.__len__(self=ours) == 0
    assert len(ours) == len(up) == 0


def sig(obj):
    return str(inspect.signature(obj))


def test_dml_callable_signatures_match_contract():
    pairs = [
        (ours_fill.FillFormat, upstream_fill.FillFormat),
        (ours_fill.FillFormat.__init__, upstream_fill.FillFormat.__init__),
        (
            ours_fill.FillFormat.from_fill_parent,
            upstream_fill.FillFormat.from_fill_parent,
        ),
        (
            ours_oxml_fill.CT_GradientFillProperties.new_gradFill,
            upstream_oxml_fill.CT_GradientFillProperties.new_gradFill,
        ),
        (
            ours_oxml_fill.CT_GradientStopList.new_gsLst,
            upstream_oxml_fill.CT_GradientStopList.new_gsLst,
        ),
    ]
    for ours, up in pairs:
        assert sig(ours) == sig(up)


def test_color_classes_carry_a_signature():
    import pptx.dml.color as upstream_color
    import rusty_pptx.dml.color as ours_color

    for name in ("_Color", "_SRgbColor", "_SchemeColor", "_HslColor"):
        assert sig(getattr(ours_color, name)) == sig(getattr(upstream_color, name))


def test_oxml_dml_line_module_has_the_dash_element():
    import pptx.oxml.dml.line as up
    import rusty_pptx.oxml.dml.line as ours

    assert (
        ours.CT_PresetLineDashProperties.__name__
        == up.CT_PresetLineDashProperties.__name__
    )
    assert ours.CT_PresetLineDashProperties.__module__ == "rusty_pptx.oxml.dml.line"
    assert issubclass(
        ours.CT_PresetLineDashProperties, rusty_pptx.oxml.xmlchemy.BaseOxmlElement
    )


def test_color_brightness_with_an_object_whose_str_raises_keeps_the_empty_lum_child():
    class Bad(float):
        def __str__(self):
            raise RuntimeError("no str")

        __repr__ = __str__

    def lum_state(lib_parse):
        el = lib_parse(f'<a:srgbClr {nsdecls("a")} val="FF0000"/>')
        try:
            el.add_lumMod(Bad(0.5))
        except BaseException as exc:  # noqa: BLE001
            return type(exc).__name__, [c.tag for c in el]
        return "ok", [c.tag for c in el]

    assert lum_state(ours_parse) == lum_state(upstream_parse)


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_color_brightness_reads_the_color_element_for_each_luminance_member(
    monkeypatch, library
):
    from importlib import import_module
    from types import SimpleNamespace

    color = import_module(f"{library}.dml.color")._Color
    shade = color(None)
    get = type(shade).__getattribute__
    reads = []

    def get_attribute(obj, name):
        if name != "_xClr":
            return get(obj, name)
        reads.append(name)
        return SimpleNamespace(
            lumMod=None, lumOff=SimpleNamespace(val=0.25 if len(reads) == 1 else 0.5)
        )

    monkeypatch.setattr(type(shade), "__getattribute__", get_attribute)
    assert color.brightness.__get__(shade) == 0.5
    assert reads == ["_xClr", "_xClr"]


def test_from_fill_parent_stays_a_classmethod_with_its_upstream_signature():
    up_cm = upstream_fill.FillFormat.__dict__["from_fill_parent"]
    our_cm = ours_fill.FillFormat.__dict__["from_fill_parent"]
    assert type(our_cm) is type(up_cm) is classmethod

    class Sub(ours_fill.FillFormat):
        pass

    parent = ours_parse(f"<a:ln {nsdecls('a')}/>")
    assert type(Sub.from_fill_parent(parent)) is Sub
    assert type(ours_fill.FillFormat.from_fill_parent(parent)) is ours_fill.FillFormat
    assert sig(Sub.from_fill_parent) == sig(upstream_fill.FillFormat.from_fill_parent)


def test_oxml_dml_line_scenario_runs_to_completion():
    """A scenario that raises before its last check passes both sides, because both raise alike."""
    from tests.oracle import harness

    ref = "tests.oracle.scenarios.test_oxml_dml:scn_oxml_dml_line_module"
    sides = (
        harness.oracle_side(harness.default_python("oracle")),
        harness.candidate_side(harness.default_python("candidate")),
    )
    for side in sides:
        [outcome] = harness.run_jobs(side, [harness.job(ref)])
        assert outcome.status == "ok", (side.label, outcome.status, outcome.info)
        assert outcome.trace[-1] == "return", (side.label, outcome.trace[-3:])
        assert len(outcome.results) == 15, (side.label, len(outcome.results))
