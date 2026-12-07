import pytest
from pptx.oxml.ns import _nsmap
from xmlsupport import native

pytestmark = pytest.mark.hooks


def test_nsmap_matches_upstream():
    table = native()._xml_nsmap()
    assert table == _nsmap
    assert list(table) == list(_nsmap)
