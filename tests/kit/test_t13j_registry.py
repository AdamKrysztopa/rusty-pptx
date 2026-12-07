"""T13j: the table classes and functions are in the kit's record of what it registered."""

from __future__ import annotations

from tests.binding_support import native


def test_table_classes_and_functions_are_kit_registered():
    module = native()
    classes = {name for _, name, _ in module._kit_classes()}
    functions = set(module._kit_functions())
    assert {
        "Table",
        "_Cell",
        "_Column",
        "_Row",
        "_CellCollection",
        "_ColumnCollection",
        "_RowCollection",
        "generator",
    } <= classes
    assert {
        "_table_columns",
        "_table_rows",
        "_cell_fill",
        "_ct_table_new_tbl",
        "_ct_table_tbl_tmpl",
        "_ct_table_cell_new",
        "_ct_graphical_object_frame_new_graphic_frame",
        "_ct_graphical_object_frame_new_table_graphic_frame",
        "_ct_graphical_object_frame_new_chart_graphic_frame",
        "_ct_graphical_object_frame_new_ole_object_graphic_frame",
    } <= functions
