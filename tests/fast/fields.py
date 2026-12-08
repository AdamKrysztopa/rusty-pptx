"""The FAST schema: class name -> public field names, in the order of the plan's A2 table."""

ADDR = ("slide_index", "slide_id", "path")

FIELDS: dict[str, tuple[str, ...]] = {
    "Deck": (
        "schema_version",
        "slide_width",
        "slide_height",
        "core_properties",
        "slides",
        "parts",
        "relationships",
        "diagnostics",
        "sections",
    ),
    "CoreProperties": (
        "title",
        "subject",
        "author",
        "keywords",
        "comments",
        "category",
        "last_modified_by",
        "content_status",
        "identifier",
        "language",
        "version",
        "revision",
        "created",
        "modified",
        "last_printed",
    ),
    "Part": ("partname", "content_type", "relationships"),
    "Relationship": ("r_id", "reltype", "target", "is_external"),
    "Slide": (
        "index",
        "slide_id",
        "partname",
        "name",
        "layout_partname",
        "layout_name",
        "shapes",
        "notes",
        "relationships",
        "hidden",
    ),
    "Notes": ("partname", "text_frame"),
    "Shape": (
        *ADDR,
        "shape_id",
        "name",
        "kind",
        "left",
        "top",
        "width",
        "height",
        "rotation",
        "placeholder",
        "text_frame",
        "table",
        "chart",
        "picture",
        "shapes",
        "hidden",
        "alt_text",
        "alt_title",
    ),
    "Placeholder": ("type", "idx"),
    "Section": ("section_id", "name", "slide_ids"),
    "TextFrame": ("paragraphs",),
    "Paragraph": (*ADDR, "level", "text", "runs", "bullet"),
    "Bullet": ("kind", "char", "scheme", "start_at"),
    "Run": (
        *ADDR,
        "text",
        "bold",
        "italic",
        "underline",
        "size",
        "font_name",
        "hyperlink",
    ),
    "Table": ("column_widths", "rows"),
    "Row": ("height", "cells"),
    "Cell": (
        *ADDR,
        "text_frame",
        "is_merge_origin",
        "is_spanned",
        "span_height",
        "span_width",
    ),
    "Picture": ("r_id", "partname", "content_type"),
    "Chart": ("partname", "chart_type", "plots", "title"),
    "Plot": (*ADDR, "kind", "categories", "series"),
    "Categories": ("labels", "depth", "flattened_labels"),
    "Series": (*ADDR, "name", "index", "values", "x_values", "bubble_sizes"),
    "Diagnostic": ("code", "message", "partname", "slide_index", "path"),
}

DIFF_FIELDS: dict[str, tuple[str, ...]] = {
    "DeckDiff": ("added_slides", "removed_slides", "moved_slides", "shape_changes"),
    "SlideRef": ("index", "slide_id"),
    "SlideMove": ("before", "after"),
    "ShapeChange": (
        "kind",
        "before_shape_id",
        "after_shape_id",
        "before_name",
        "after_name",
        "fields",
        "text_changes",
    ),
    "TextChange": ("cell", "before_present", "after_present", "coarse", "spans"),
    "TextSpan": (
        "before_start",
        "before_end",
        "after_start",
        "after_end",
        "before_text",
        "after_text",
    ),
}

DIAGNOSTIC_CODES = (
    "bad-int",
    "bad-length",
    "bad-enum",
    "dangling-rel",
    "missing-part",
    "chart-unknown-plot",
    "chart-bad-number",
    "chart-x-not-numeric",
    "chart-multilevel-dropped",
    "chart-malformed",
    "notes-unreadable",
    "section-dangling-slide",
    "section-duplicate-slide",
    "bad-level",
    "bullet-conflict",
    "style-unreadable",
)

ALIASES = {
    "_Addr": "tuple[int, int, tuple[int, ...]]",
    "_Key": "tuple[_Addr | None, _Addr | None]",
    "_Value": "str | int | float | None",
    "_Source": "str | PathLike[str] | bytes | bytearray | memoryview | BinaryIO",
}

INT = "int"
STR = "str"
OPT_INT = "int | None"
OPT_STR = "str | None"
OPT_BOOL = "bool | None"
OPT_FLOAT_TUPLE = "tuple[float | None, ...] | None"
ADDR_TYPES = {"slide_index": INT, "slide_id": INT, "path": "tuple[int, ...]"}

TYPES: dict[str, dict[str, str]] = {
    "Deck": {
        "schema_version": INT,
        "slide_width": OPT_INT,
        "slide_height": OPT_INT,
        "core_properties": "CoreProperties | None",
        "slides": "tuple[Slide, ...]",
        "parts": "tuple[Part, ...]",
        "relationships": "tuple[Relationship, ...]",
        "diagnostics": "tuple[Diagnostic, ...]",
        "sections": "tuple[Section, ...]",
    },
    "CoreProperties": {
        **dict.fromkeys(
            (
                "title",
                "subject",
                "author",
                "keywords",
                "comments",
                "category",
                "last_modified_by",
                "content_status",
                "identifier",
                "language",
                "version",
            ),
            STR,
        ),
        "revision": INT,
        **dict.fromkeys(("created", "modified", "last_printed"), "datetime | None"),
    },
    "Part": {
        "partname": STR,
        "content_type": OPT_STR,
        "relationships": "tuple[Relationship, ...]",
    },
    "Relationship": {
        "r_id": STR,
        "reltype": STR,
        "target": STR,
        "is_external": "bool",
    },
    "Slide": {
        "index": INT,
        "slide_id": INT,
        "partname": STR,
        "name": STR,
        "layout_partname": OPT_STR,
        "layout_name": OPT_STR,
        "shapes": "tuple[Shape, ...]",
        "notes": "Notes | None",
        "relationships": "tuple[Relationship, ...]",
        "hidden": "bool",
    },
    "Notes": {"partname": STR, "text_frame": "TextFrame | None"},
    "Shape": {
        **ADDR_TYPES,
        "shape_id": INT,
        "name": STR,
        "kind": STR,
        **dict.fromkeys(("left", "top", "width", "height"), OPT_INT),
        "rotation": "float",
        "placeholder": "Placeholder | None",
        "text_frame": "TextFrame | None",
        "table": "Table | None",
        "chart": "Chart | None",
        "picture": "Picture | None",
        "shapes": "tuple[Shape, ...]",
        "hidden": "bool",
        "alt_text": OPT_STR,
        "alt_title": OPT_STR,
    },
    "Placeholder": {"type": STR, "idx": INT},
    "Section": {
        "section_id": OPT_STR,
        "name": OPT_STR,
        "slide_ids": "tuple[int, ...]",
    },
    "TextFrame": {"paragraphs": "tuple[Paragraph, ...]"},
    "Paragraph": {
        **ADDR_TYPES,
        "level": INT,
        "text": STR,
        "runs": "tuple[Run, ...]",
        "bullet": "Bullet | None",
    },
    "Bullet": {
        "kind": "Literal['char', 'autonum', 'blip']",
        "char": OPT_STR,
        "scheme": OPT_STR,
        "start_at": OPT_INT,
    },
    "Run": {
        **ADDR_TYPES,
        "text": STR,
        "bold": OPT_BOOL,
        "italic": OPT_BOOL,
        "underline": "bool | str | None",
        "size": OPT_INT,
        "font_name": OPT_STR,
        "hyperlink": OPT_STR,
    },
    "Table": {"column_widths": "tuple[int, ...]", "rows": "tuple[Row, ...]"},
    "Row": {"height": INT, "cells": "tuple[Cell, ...]"},
    "Cell": {
        **ADDR_TYPES,
        "text_frame": "TextFrame | None",
        "is_merge_origin": "bool",
        "is_spanned": "bool",
        "span_height": INT,
        "span_width": INT,
    },
    "Picture": {"r_id": OPT_STR, "partname": OPT_STR, "content_type": OPT_STR},
    "Chart": {
        "partname": STR,
        "chart_type": OPT_STR,
        "plots": "tuple[Plot, ...]",
        "title": OPT_STR,
    },
    "Plot": {
        **ADDR_TYPES,
        "kind": STR,
        "categories": "Categories",
        "series": "tuple[Series, ...]",
    },
    "Categories": {
        "labels": "tuple[str, ...]",
        "depth": INT,
        "flattened_labels": "tuple[tuple[str, ...], ...]",
    },
    "Series": {
        **ADDR_TYPES,
        "name": STR,
        "index": INT,
        "values": "tuple[float | None, ...]",
        "x_values": OPT_FLOAT_TUPLE,
        "bubble_sizes": OPT_FLOAT_TUPLE,
    },
    "Diagnostic": {
        "code": STR,
        "message": STR,
        "partname": OPT_STR,
        "slide_index": OPT_INT,
        "path": "tuple[int, ...] | None",
    },
}

DIFF_TYPES: dict[str, dict[str, str]] = {
    "DeckDiff": {
        "added_slides": "tuple[SlideRef, ...]",
        "removed_slides": "tuple[SlideRef, ...]",
        "moved_slides": "tuple[SlideMove, ...]",
        "shape_changes": "tuple[tuple[_Key, ShapeChange], ...]",
    },
    "SlideRef": {"index": INT, "slide_id": INT},
    "SlideMove": {"before": "SlideRef", "after": "SlideRef"},
    "ShapeChange": {
        "kind": "Literal['added', 'removed', 'modified']",
        "before_shape_id": OPT_INT,
        "after_shape_id": OPT_INT,
        "before_name": OPT_STR,
        "after_name": OPT_STR,
        "fields": "tuple[tuple[str, _Value, _Value], ...]",
        "text_changes": "tuple[TextChange, ...]",
    },
    "TextChange": {
        "cell": "tuple[int, int] | None",
        "before_present": "bool",
        "after_present": "bool",
        "coarse": "bool",
        "spans": "tuple[TextSpan, ...]",
    },
    "TextSpan": {
        "before_start": INT,
        "before_end": INT,
        "after_start": INT,
        "after_end": INT,
        "before_text": STR,
        "after_text": STR,
    },
}

PARSE_SOURCE = "str | PathLike[str] | bytes | bytearray | memoryview | BinaryIO"

SLIDE_TEXT_FIELDS = ("index", "slide_id", "title", "text", "notes", "hidden")
SLIDE_TEXT_TYPES = {
    "index": INT,
    "slide_id": INT,
    "title": OPT_STR,
    "text": STR,
    "notes": OPT_STR,
    "hidden": "bool",
}

HIT_FIELDS = ("source", "slide_index", "slide_id", "path", "start", "end", "text")
HIT_TYPES = {
    "source": INT,
    "slide_index": INT,
    "slide_id": INT,
    "path": "tuple[int, ...]",
    "start": INT,
    "end": INT,
    "text": STR,
}

INVENTORY_FIELDS = (
    "slide_count",
    "slide_width",
    "slide_height",
    "layouts_used",
    "fonts_used",
    "shape_counts",
    "media",
    "external_links",
    "has_notes_count",
)
INVENTORY_TYPES = {
    "slide_count": INT,
    "slide_width": OPT_INT,
    "slide_height": OPT_INT,
    "layouts_used": "tuple[tuple[str, str], ...]",
    "fonts_used": "tuple[str, ...]",
    "shape_counts": "tuple[tuple[str, int], ...]",
    "media": "tuple[MediaItem, ...]",
    "external_links": "tuple[str, ...]",
    "has_notes_count": INT,
}

MEDIA_ITEM_FIELDS = (
    "partname",
    "content_type",
    "compressed_size",
    "stored_size",
    "output_name",
)
MEDIA_ITEM_TYPES = {
    "partname": STR,
    "content_type": OPT_STR,
    "compressed_size": INT,
    "stored_size": INT,
    "output_name": OPT_STR,
}

RESULT_CLASSES = {
    "SlideText": (SLIDE_TEXT_FIELDS, SLIDE_TEXT_TYPES),
    "Hit": (HIT_FIELDS, HIT_TYPES),
    "Inventory": (INVENTORY_FIELDS, INVENTORY_TYPES),
    "MediaItem": (MEDIA_ITEM_FIELDS, MEDIA_ITEM_TYPES),
}
"""Result classes that sit beside the schema's: members in order, and each one's annotation."""

DECK_METHODS = {"to_dict": "dict[str, Any]", "to_json": "bytes"}

# name -> (keyword-only parameters as (name, annotation), return annotation)
FUNCTIONS: dict[str, tuple[tuple[tuple[str, str], ...], str]] = {
    "parse": ((("strict", "bool"), ("effective", "bool")), "Deck"),
    "chart_data": ((), "tuple[ChartData, ...]"),
    "to_json": ((("indent", "int | None"),), "bytes"),
    "to_markdown": (
        (("notes", "bool"), ("tables", "bool"), ("include_hidden", "bool")),
        "str",
    ),
    "extract_text": (
        (("notes", "bool"), ("tables", "bool"), ("include_hidden", "bool")),
        "tuple[SlideText, ...]",
    ),
    "inventory": ((), "Inventory"),
    "metadata": ((), "CoreProperties"),
    "thumbnail": ((), "bytes | None"),
    "read_part": ((), "bytes"),
    "extract_media": ((("workers", "int | None"),), "tuple[MediaItem, ...]"),
}

EXPORT_FIELDS: dict[str, tuple[str, ...]] = {
    "ChartData": (
        *ADDR,
        "partname",
        "chart_type",
        "plots",
        "number_formats",
        "diagnostics",
        "title",
    ),
    "ChartNumberFormat": ("path", "source", "code", "source_linked"),
}

EXPORT_TYPES: dict[str, dict[str, str]] = {
    "ChartData": {
        **ADDR_TYPES,
        "partname": STR,
        "chart_type": OPT_STR,
        "plots": "tuple[Plot, ...]",
        "number_formats": "tuple[ChartNumberFormat, ...]",
        "diagnostics": "tuple[Diagnostic, ...]",
        "title": OPT_STR,
    },
    "ChartNumberFormat": {
        "path": "tuple[int, ...]",
        "source": STR,
        "code": STR,
        "source_linked": OPT_BOOL,
    },
}

EXPORT_METHODS: dict[str, dict[str, str]] = {"ChartData": {"to_csv": "str"}}

EDIT_FIELDS: dict[str, tuple[str, ...]] = {
    "ReplaceReport": ("replacements", "per_slide_counts", "addresses_touched"),
    "FillReport": (
        "replacements",
        "row_templates_expanded",
        "rows_inserted",
        "charts_updated",
        "missing_keys",
        "changed_parts",
    ),
}
EDIT_TYPES: dict[str, dict[str, str]] = {
    "ReplaceReport": {
        "replacements": INT,
        "per_slide_counts": "tuple[int, ...]",
        "addresses_touched": "tuple[tuple[int, int, str, tuple[int, ...]], ...]",
    },
    "FillReport": {
        "replacements": INT,
        "row_templates_expanded": INT,
        "rows_inserted": INT,
        "charts_updated": INT,
        "missing_keys": "tuple[str, ...]",
        "changed_parts": "tuple[str, ...]",
    },
}
EDIT_FUNCTIONS = ("replace_text", "set_core_properties", "fill_template")

POSITIONAL = {
    "extract_media": (("dest_dir", "str | PathLike[str]"),),
    "read_part": (("partname", "str"),),
}
"""Positional parameters after `src`, as (name, annotation)."""

SOURCES = "Iterable[_Source]"
ON_ERROR = "Literal['raise', 'return']"

# name -> (positional parameters after `sources` as (name, annotation), keyword-only parameters
# as (name, annotation, default), return annotation)
BATCH: dict[str, tuple[tuple, tuple, str]] = {
    "search": (
        (("pattern", "str"),),
        (
            ("regex", "bool", False),
            ("ignore_case", "bool", False),
            ("notes", "bool", True),
            ("include_hidden", "bool", True),
            ("workers", "int | None", None),
        ),
        "list[Hit]",
    ),
    "parse_many": (
        (),
        (("workers", "int | None", None), ("on_error", ON_ERROR, "raise")),
        "list[Deck | ParseError]",
    ),
    "to_json_many": (
        (),
        (
            ("indent", "int | None", None),
            ("workers", "int | None", None),
            ("on_error", ON_ERROR, "raise"),
        ),
        "list[bytes | ParseError]",
    ),
    "extract_text_many": (
        (),
        (
            ("notes", "bool", False),
            ("tables", "bool", True),
            ("include_hidden", "bool", True),
            ("workers", "int | None", None),
            ("on_error", ON_ERROR, "raise"),
        ),
        "list[tuple[SlideText, ...] | ParseError]",
    ),
}
