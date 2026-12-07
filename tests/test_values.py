"""Python values the binding builds from Rust values, and the generated Rust enum tables, against
the verbatim upstream classes and python-pptx itself."""

from __future__ import annotations

import enum
import importlib

import pytest

from tests.binding_support import native

pytestmark = pytest.mark.hooks

ENUM_MODULES = ("action", "chart", "dml", "lang", "shapes", "text")
LENGTHS = ("Length", "Inches", "Centipoints", "Cm", "Emu", "Mm", "Pt")


def upstream_enum_classes():
    out = []
    for name in ENUM_MODULES:
        module = importlib.import_module(f"pptx.enum.{name}")
        for attr, obj in vars(module).items():
            if (
                isinstance(obj, type)
                and issubclass(obj, enum.Enum)
                and obj.__module__ == module.__name__
                and obj.__name__ == attr
            ):
                out.append((name, obj))
    return out


def test_rust_enum_tables_match_upstream():
    from pptx.enum.base import BaseXmlEnum

    tables = native()._enum_tables_for_test()
    want = []
    for module, cls in upstream_enum_classes():
        if cls.__name__ == "PROG_ID":
            rows = [
                (m.name, m.value, m.progId, m.icon_filename, m.width, m.height)
                for m in cls
            ]
            want.append((module, cls.__name__, "prog_id", rows))
        elif issubclass(cls, BaseXmlEnum):
            rows = [(m.name, m.value, m.xml_value or None) for m in cls]
            want.append((module, cls.__name__, "xml", rows))
        else:
            want.append(
                (module, cls.__name__, "int", [(m.name, m.value, None) for m in cls])
            )
    assert tables == want
    assert len(tables) == 25
    assert sum(len(rows) for *_, rows in tables) == 713


def test_enum_member_is_the_python_member():
    for module, cls, _, rows in native()._enum_tables_for_test():
        py_cls = getattr(importlib.import_module(f"rusty_pptx.enum.{module}"), cls)
        members = list(py_cls)
        for i in range(len(rows)):
            assert native()._enum_member_for_test(cls, i) is members[i]
        with pytest.raises(ValueError):
            native()._enum_member_for_test(cls, len(rows))


def test_enum_from_py_matches_cls_call():
    from rusty_pptx.enum.base import BaseXmlEnum

    for module, cls, kind, rows in native()._enum_tables_for_test():
        py_cls = getattr(importlib.import_module(f"rusty_pptx.enum.{module}"), cls)
        members = list(py_cls)
        for i, member in enumerate(members):
            for value in (member, member.value):
                index, xml = native()._enum_from_py_for_test(cls, value)
                assert index == i
                if kind == "xml":
                    assert issubclass(py_cls, BaseXmlEnum)
                    try:
                        want = py_cls.to_xml(member)
                    except ValueError as exc:
                        want = str(exc)
                    assert xml == want
        for bad in (10**6, "nope", None, 2**70):
            with pytest.raises(Exception) as want:
                py_cls(bad)
            with pytest.raises(Exception) as got:
                native()._enum_from_py_for_test(cls, bad)
            assert type(got.value) is type(want.value)
            assert str(got.value) == str(want.value)


def test_enum_from_xml_matches_upstream():
    from rusty_pptx.enum.base import BaseXmlEnum

    probes = (
        "",
        "no-such",
        "t",
        "ctr",
        "CTR",
        "é",
        "\x00",
        "a'b",
        'a"b',
        "a'\"b",
        "\n",
    )
    for module, cls, kind, rows in native()._enum_tables_for_test():
        if kind != "xml":
            continue
        py_cls = getattr(importlib.import_module(f"rusty_pptx.enum.{module}"), cls)
        assert issubclass(py_cls, BaseXmlEnum)
        members = list(py_cls)
        for value in probes + tuple(m.xml_value for m in members if m.xml_value):
            try:
                want = ("ok", members.index(py_cls.from_xml(value)))
            except ValueError as exc:
                want = ("err", str(exc))
            try:
                got = ("ok", native()._enum_from_xml_for_test(cls, value))
            except ValueError as exc:
                got = ("err", str(exc))
            assert got == want, (cls, value)


@pytest.mark.parametrize("name", LENGTHS)
@pytest.mark.parametrize("emu", [0, 1, -1, 12700, 914400, 2**63 - 1, -(2**63)])
def test_length_is_the_value_class(name, emu):
    from rusty_pptx import util

    value = native()._length_for_test(name, emu)
    assert type(value) is getattr(util, name)
    assert int(value) == emu
    assert value.emu is value
    assert value.pt == emu / 12700.0


def test_rgb_color_and_pack_uri_are_the_value_classes():
    from rusty_pptx.dml.color import RGBColor
    from rusty_pptx.opc.packuri import PackURI

    color = native()._rgb_for_test(0x3C, 0x2F, 0x80)
    assert type(color) is RGBColor
    assert color == (0x3C, 0x2F, 0x80)
    assert str(color) == "3C2F80"
    uri = native()._pack_uri_for_test("/ppt/slides/slide1.xml")
    assert type(uri) is PackURI
    assert uri.rels_uri == "/ppt/slides/_rels/slide1.xml.rels"
    with pytest.raises(ValueError) as want:
        PackURI("ppt/x.xml")
    with pytest.raises(ValueError) as got:
        native()._pack_uri_for_test("ppt/x.xml")
    assert str(got.value) == str(want.value)
