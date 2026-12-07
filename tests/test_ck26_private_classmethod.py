"""Private rowless classmethods retain the installed class identity."""

import inspect

import pytest


def test_private_classmethod_uses_importable_module():
    from rusty_pptx.opc.package import _ContentTypeMap

    assert inspect.getmodule(_ContentTypeMap.from_xml) is inspect.getmodule(
        _ContentTypeMap
    )


def test_private_classmethod_uses_visible_class_name_in_arity_error():
    from pptx.opc.package import _ContentTypeMap as Oracle
    from rusty_pptx.opc.package import _ContentTypeMap

    with pytest.raises(TypeError) as actual:
        _ContentTypeMap.from_xml()
    with pytest.raises(TypeError) as oracle:
        Oracle.from_xml()
    assert str(actual.value) == str(oracle.value)
