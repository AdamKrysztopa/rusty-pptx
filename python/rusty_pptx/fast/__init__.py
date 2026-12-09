"""Read, compare, and export PowerPoint presentations with Rust-backed operations.

`parse` returns a read-only `Deck`. Most functions accept a path, bytes-like data, or a binary
stream at its current position. Editing functions write a new presentation. `select_slides`,
`split`, and `merge` take file paths.
"""

from __future__ import annotations

from rusty_pptx import _native


class ParseError(Exception):
    """An input could not be parsed or an operation exceeded a processing limit.

    Strict parsing also raises this exception for diagnostics treated as errors.
    """


SCHEMA_VERSION = _native._FAST_SCHEMA_VERSION

parse = _native._fast_parse
parse.__module__ = __name__

chart_data = _native._fast_chart_data
chart_data.__module__ = __name__

diff = _native._fast_diff
diff.__module__ = __name__

to_json = _native._fast_to_json
to_json.__module__ = __name__

to_markdown = _native._fast_to_markdown
to_markdown.__module__ = __name__

extract_text = _native._fast_extract_text
extract_text.__module__ = __name__

inventory = _native._fast_inventory
inventory.__module__ = __name__

metadata = _native._fast_metadata
metadata.__module__ = __name__

thumbnail = _native._fast_thumbnail
thumbnail.__module__ = __name__

read_part = _native._fast_read_part
read_part.__module__ = __name__

extract_media = _native._fast_extract_media
extract_media.__module__ = __name__

replace_text = _native._fast_replace_text
replace_text.__module__ = __name__

set_core_properties = _native._fast_set_core_properties
set_core_properties.__module__ = __name__

search = _native._fast_search
search.__module__ = __name__

parse_many = _native._fast_parse_many
parse_many.__module__ = __name__

to_json_many = _native._fast_to_json_many
to_json_many.__module__ = __name__

extract_text_many = _native._fast_extract_text_many
extract_text_many.__module__ = __name__

fill_template = _native._fast_fill_template
fill_template.__module__ = __name__

select_slides = _native._fast_select_slides
select_slides.__module__ = __name__

split = _native._fast_split
split.__module__ = __name__

merge = _native._fast_merge
merge.__module__ = __name__

Bullet = _native.FastBullet
Categories = _native.FastCategories
Cell = _native.FastCell
Chart = _native.FastChart
ChartData = _native.FastChartData
ChartNumberFormat = _native.FastChartNumberFormat
CoreProperties = _native.FastCoreProperties
Deck = _native.FastDeck
DeckDiff = _native.FastDeckDiff
Diagnostic = _native.FastDiagnostic
FillReport = _native.FastFillReport
Hit = _native.FastHit
Inventory = _native.FastInventory
MediaItem = _native.FastMediaItem
MergeReport = _native.FastMergeReport
Notes = _native.FastNotes
Paragraph = _native.FastParagraph
Part = _native.FastPart
Picture = _native.FastPicture
Placeholder = _native.FastPlaceholder
Section = _native.FastSection
Plot = _native.FastPlot
Relationship = _native.FastRelationship
ReplaceReport = _native.FastReplaceReport
Row = _native.FastRow
Run = _native.FastRun
SelectReport = _native.FastSelectReport
Series = _native.FastSeries
Shape = _native.FastShape
ShapeChange = _native.FastShapeChange
Slide = _native.FastSlide
SlideMove = _native.FastSlideMove
SlideRef = _native.FastSlideRef
SlideText = _native.FastSlideText
SplitReport = _native.FastSplitReport
Table = _native.FastTable
TextChange = _native.FastTextChange
TextFrame = _native.FastTextFrame
TextSpan = _native.FastTextSpan

__all__ = [
    "SCHEMA_VERSION",
    "Bullet",
    "Categories",
    "Cell",
    "Chart",
    "ChartData",
    "ChartNumberFormat",
    "CoreProperties",
    "Deck",
    "DeckDiff",
    "Diagnostic",
    "FillReport",
    "Hit",
    "Inventory",
    "MediaItem",
    "MergeReport",
    "Notes",
    "Paragraph",
    "ParseError",
    "Part",
    "Picture",
    "Placeholder",
    "Plot",
    "Relationship",
    "ReplaceReport",
    "Row",
    "Run",
    "Section",
    "SelectReport",
    "Series",
    "Shape",
    "ShapeChange",
    "Slide",
    "SlideMove",
    "SlideRef",
    "SlideText",
    "SplitReport",
    "Table",
    "TextChange",
    "TextFrame",
    "TextSpan",
    "chart_data",
    "diff",
    "extract_media",
    "extract_text",
    "extract_text_many",
    "fill_template",
    "inventory",
    "merge",
    "metadata",
    "parse",
    "parse_many",
    "read_part",
    "replace_text",
    "search",
    "select_slides",
    "set_core_properties",
    "split",
    "thumbnail",
    "to_json",
    "to_json_many",
    "to_markdown",
]

_native._apply_docstrings(__name__)
