from __future__ import annotations

from rusty_pptx import _native
from rusty_pptx.util import (
    Emu,  # noqa: F401 - looked up by the binding
    lazyproperty,
)

Table = _native.Table
_Cell = _native._Cell
_Column = _native._Column
_Row = _native._Row
_CellCollection = _native._CellCollection
_ColumnCollection = _native._ColumnCollection
_RowCollection = _native._RowCollection

Table.columns = lazyproperty(_native._table_columns)
Table.rows = lazyproperty(_native._table_rows)
_Cell.fill = lazyproperty(_native._cell_fill)

__all__ = [
    "Table",
    "_Cell",
    "_CellCollection",
    "_Column",
    "_ColumnCollection",
    "_Row",
    "_RowCollection",
]

# The code of the table generators lives here; `_native` makes a function of each and calls it.
_generator_adapter = (item for item in ())
# The outer expression gives the inner generator a closure cell named self.
# _native supplies the actual table when it makes the generator function.
_iter_cells_adapter = next(
    (_make_cell(tc, self) for tc in ())  # noqa: F821
    for self in (None,)
)

_native._apply_docstrings(__name__)
