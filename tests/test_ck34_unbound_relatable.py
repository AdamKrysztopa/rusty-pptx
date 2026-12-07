"""Unbound relationship methods accept Python receivers as the upstream method does."""

from types import SimpleNamespace

import pytest


def test_unbound_related_part_reads_duck_relationships():
    from rusty_pptx.opc.package import _RelatableMixin

    target = object()
    duck = SimpleNamespace(_rels={"a": SimpleNamespace(target_part=target)})
    assert _RelatableMixin.related_part(duck, "a") is target
    assert _RelatableMixin.related_part(self=duck, rId="a") is target
    with pytest.raises(KeyError):
        _RelatableMixin.related_part(duck, "missing")
