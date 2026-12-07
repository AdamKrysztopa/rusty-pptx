"""Numeric format inputs at the oxml script boundary."""

from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest


@pytest.mark.hooks
def test_numeric_point_lookup_uses_live_number_formatting():
    from pptx.oxml import parse_xml
    from pptx.oxml.ns import nsdecls
    from rusty_pptx import _native

    values = [Decimal(1), Fraction(1, 2), date(2026, 1, 1)]
    element = parse_xml(f"<c:yVal {nsdecls('c')}/>")
    for value in values:
        try:
            expected = element.pt_v(value)
        except TypeError as error:
            expected = f"{type(error).__name__}: {error}"
        result = _native._oxml_script(
            [
                ["new", "c:yVal"],
                ["call", 0, "CT_NumDataSource", "pt_v", ("value", value)],
            ]
        )
        assert result[-1] == expected
