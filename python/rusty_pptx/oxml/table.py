"""Custom element classes for table-related XML elements"""

from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.oxml.xmlchemy import BaseOxmlElement
from rusty_pptx.util import lazyproperty


class CT_Table(BaseOxmlElement):
    """`a:tbl` custom element class"""

    new_tbl = classmethod(_native._ct_table_new_tbl)
    _tbl_tmpl = classmethod(_native._ct_table_tbl_tmpl)


class CT_TableCell(BaseOxmlElement):
    """`a:tc` custom element class"""

    new = classmethod(_native._ct_table_cell_new)


class CT_TableCellProperties(BaseOxmlElement):
    """`a:tcPr` custom element class"""


class CT_TableCol(BaseOxmlElement):
    """`a:gridCol` custom element class."""


class CT_TableGrid(BaseOxmlElement):
    """`a:tblGrid` custom element class."""


class CT_TableProperties(BaseOxmlElement):
    """`a:tblPr` custom element class."""


class CT_TableRow(BaseOxmlElement):
    """`a:tr` custom element class."""


_members = vars(_native._TcRangeMembers)


class TcRange:
    __init__ = _members["__init__"]
    from_merge_origin = _members["from_merge_origin"]
    contains_merged_cell = lazyproperty(_native._tc_range_contains_merged_cell)
    dimensions = lazyproperty(_native._tc_range_dimensions)
    in_same_table = lazyproperty(_native._tc_range_in_same_table)
    iter_except_left_col_tcs = _members["iter_except_left_col_tcs"]
    iter_except_top_row_tcs = _members["iter_except_top_row_tcs"]
    iter_left_col_tcs = _members["iter_left_col_tcs"]
    iter_tcs = _members["iter_tcs"]
    iter_top_row_tcs = _members["iter_top_row_tcs"]
    move_content_to_origin = _members["move_content_to_origin"]
    _bottom = lazyproperty(_native._tc_range_bottom)
    _extents = lazyproperty(_native._tc_range_extents)
    _left = lazyproperty(_native._tc_range_left)
    _right = lazyproperty(_native._tc_range_right)
    _tbl = lazyproperty(_native._tc_range_tbl)
    _top = lazyproperty(_native._tc_range_top)


del _members

__all__ = [
    "CT_Table",
    "CT_TableCell",
    "CT_TableCellProperties",
    "CT_TableCol",
    "CT_TableGrid",
    "CT_TableProperties",
    "CT_TableRow",
    "TcRange",
]

# The parser keeps the registered class even if its module binding later changes.
_element_class_registry = {
    "CT_Table": CT_Table,
    "CT_TableCell": CT_TableCell,
    "CT_TableCellProperties": CT_TableCellProperties,
    "CT_TableCol": CT_TableCol,
    "CT_TableGrid": CT_TableGrid,
    "CT_TableProperties": CT_TableProperties,
    "CT_TableRow": CT_TableRow,
}

# The code of the table generators lives here; `_native` makes a function of each and calls it.
_generator_adapter = (item for item in ())

_native._apply_docstrings(__name__)
