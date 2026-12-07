"""DIV-093: the iterator of a `_Relationships` collection is a native class."""

import copy
import pickle

import pytest


def _iterator():
    from rusty_pptx.opc.package import _Relationships

    rels = _Relationships("/ppt")
    rels.get_or_add_ext_rel("t:x", "http://a")
    rels.get_or_add_ext_rel("t:x", "http://b")
    it = iter(rels)
    next(it)
    return it


def test_div_093_a_relationships_iterator_cannot_be_copied_pickled_or_shown_as_upstream():
    it = _iterator()
    assert type(it).__name__ == "dict_keyiterator"
    assert repr(it).startswith("<builtins.dict_keyiterator object at ")
    for operation in (copy.copy, pickle.dumps):
        with pytest.raises(
            TypeError, match="cannot pickle 'builtins.dict_keyiterator'"
        ):
            operation(it)
    assert list(it) == ["rId2"]
