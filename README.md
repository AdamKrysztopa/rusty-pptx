# rusty-pptx

**What's next after 0.1.0**

- **0.1.1** (planned for Monday, December 14, 2026)
  - `rusty_pptx.fast` will read SmartArt nodes in authored order, report each node's text and level, and include the text in text exports.
  - `rusty_pptx.fast` will read Office 2016 chart types that python-pptx does not recognize (waterfall, treemap, sunburst, funnel, box and whisker, histogram, and Pareto).
- **0.2** (later)
  - `fast.parse` will use lazy objects to reduce memory use on large decks. This release will also support very large decks.
  - Chart support will include axis titles, axis number formats, and the displayed text of chart titles linked to cells.
  - `diff` and `inventory` will cover hidden flags, alternative text, sections, and bullets.

rusty-pptx reads and writes `.pptx` presentations from Python. It provides two APIs.

- **`rusty_pptx`** follows the python-pptx 1.0.2 API for working with slides, shapes, and formatting. To adapt existing code, change the imports and check the [compatibility notes](#compatibility).
- **`rusty_pptx.fast`** runs whole operations in Rust. A single call can parse a deck, extract or search text, replace text, fill a template, merge slides, or compare presentations.

## Install

```sh
pip install rusty-pptx
```

rusty-pptx has no required Python runtime dependencies.

## API 1: the python-pptx API

Change the package name in your imports from `pptx` to `rusty_pptx`. The submodule paths stay the same. For example, `from pptx.util import Inches` becomes `from rusty_pptx.util import Inches`.

<!-- example: compatible -->
```python
import rusty_pptx as pptx
from rusty_pptx.util import Inches

prs = pptx.Presentation("deck.pptx")
for slide in prs.slides:
    for shape in slide.shapes:
        if shape.has_text_frame:
            print(shape.text_frame.text)

slide = prs.slides.add_slide(prs.slide_layouts[1])
slide.shapes.title.text = "Added with rusty-pptx"
box = slide.shapes.add_textbox(Inches(1), Inches(3), Inches(6), Inches(1))
box.text_frame.text = "Same calls as python-pptx"
prs.save("out.pptx")
```

Use the presentation object to edit individual slides and shapes, then save your changes.

## API 2: `rusty_pptx.fast`

Most functions accept a presentation as a file path, a bytes-like object, or a binary stream. Parsed objects are read-only. To edit a deck, use a function that writes a new presentation or use API 1 for individual edits. If an output file already exists, `fast` raises `FileExistsError`.

### Parse

<!-- example: parse -->
```python
from rusty_pptx import fast

deck = fast.parse("deck.pptx")
for slide in deck.slides:
    for shape in slide.shapes:
        if shape.text_frame:
            text = " ".join(p.text for p in shape.text_frame.paragraphs)
            print(slide.index, shape.kind, shape.name, text)
```

- `Slide.hidden` and `Shape.hidden` identify hidden slides and shapes. Text exports include both by default. Pass `include_hidden=False` to skip them.
- `Shape.alt_text` and `Shape.alt_title` give a shape's alternative text and title. `Deck.sections` lists sections and their slide IDs.
- `Chart.title` reads title text stored directly in the chart. `chart_data` reports number formats for data labels.
- `Paragraph.bullet` gives the resolved bullet or numbering style. `to_markdown` uses it to write list markers.
- `fast.read_part(src, partname)` returns the raw bytes of a package part.

### Extract text

<!-- example: extract_text -->
```python
from rusty_pptx import fast

for slide in fast.extract_text("deck.pptx", notes=True, tables=True):
    print(slide.index, slide.title, slide.text, slide.notes)
```

`fast.extract_text_many(paths)` extracts text from multiple decks in parallel. Use `parse_many` to parse decks in parallel or `to_json_many` to export them as JSON.

### Markdown and JSON

<!-- example: export -->
```python
from rusty_pptx import fast

markdown = fast.to_markdown("deck.pptx")
payload = fast.to_json("deck.pptx", indent=2)
print(markdown)
print(payload[:80])
```

`to_json` returns the deck structure as JSON bytes. Use `fast.parse(...).to_dict()` to work with the same structure as Python objects.

### Search

<!-- example: search -->
```python
from rusty_pptx import fast

for hit in fast.search(["deck.pptx", "other.pptx"], "budget", ignore_case=True):
    print(hit.source, hit.slide_index, hit.start, hit.end, hit.text)
```

Pass a list of decks to `search`. For each match, `hit.source` gives the deck's index in that list. The published wheels support literal searches only. Calling `search(..., regex=True)` raises `NotImplementedError`.

### Replace text

<!-- example: replace_text -->
```python
from rusty_pptx import fast

report = fast.replace_text("deck.pptx", "out.pptx", {"budget": "forecast"})
print(report.replacements, report.per_slide_counts)
```

Pass `regex=True` to interpret each key as a Python regular expression. The function inserts replacement strings literally, including any references to capture groups.

### Fill a template

- Place `{{name}}` in text to insert a string.
- Put `{{#name}}` in its own paragraph in a table row to repeat the row once per record.
- Name a chart shape `{{@name}}` to update it with the supplied chart data.

<!-- example: fill_template -->
```python
from rusty_pptx import fast

report = fast.fill_template(
    "template.pptx",
    "report.pptx",
    {
        "title": "Quarterly report",
        "items": [
            {"product": "Apples", "units": "120"},
            {"product": "Pears", "units": "80"},
        ],
        "sales": {
            "categories": ["Q1", "Q2"],
            "series": [{"name": "Units", "values": [120, 80]}],
        },
    },
)
print(report.replacements, report.rows_inserted, report.charts_updated)
```

Supply `str` values for text placeholders. By default, a missing key raises `KeyError`. For an unmatched text placeholder, `missing="keep"` preserves the placeholder and `missing="empty"` replaces it with an empty string.

### Select, split and merge slides

These three functions accept file paths only. The first slide has index 0.

<!-- example: slides -->
```python
from rusty_pptx import fast

picked = fast.select_slides("deck.pptx", "picked.pptx", [1, 0])
parts = fast.split("deck.pptx", "slides")  # creates the folder; it must not exist
merged = fast.merge(["deck.pptx", "other.pptx"], "merged.pptx")
print(len(picked.slide_ids), len(parts.outputs), merged.slide_count)
```

These functions reject signed or macro-enabled presentations. Check each output's report for links or metadata omitted from that deck.

### Inventory and media

<!-- example: media -->
```python
import os

from rusty_pptx import fast

inventory = fast.inventory("deck.pptx")
print(inventory.slide_count, inventory.fonts_used, inventory.shape_counts)

os.mkdir("media")  # extract_media writes into an existing folder
for item in fast.extract_media("deck.pptx", "media"):
    print(item.output_name, item.content_type, item.stored_size)
```

### Compare two decks

<!-- example: diff -->
```python
from rusty_pptx import fast

changes = fast.diff("deck.pptx", "deck_v2.pptx")
print(len(changes.added_slides), len(changes.removed_slides))
for (before, after), change in changes.shape_changes:
    for text in change.text_changes:
        for span in text.spans:
            print(change.kind, repr(span.before_text), "->", repr(span.after_text))
```

`fast.diff` reports slide additions, removals, and moves, along with changes to shapes and text. For the fields it compares and how it matches slides and shapes between revisions, see the [diff rules](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/fast-diff.md).

Use `chart_data` to read chart series, `metadata` to read core properties, `set_core_properties` to write updated properties to a new deck, and `thumbnail` to retrieve an embedded preview.

## Which one to use

| Task | API |
|---|---|
| Adapt code written for python-pptx | `rusty_pptx` |
| Create slides or edit individual shapes, charts, tables, and formatting | `rusty_pptx` |
| Extract text or inspect the structure of one deck or thousands | `rusty_pptx.fast` |
| Search decks, replace text, fill templates, split or merge decks, or compare revisions | `rusty_pptx.fast` |

You can use both APIs in one program. For example, save a deck with `rusty_pptx` and pass its path to `rusty_pptx.fast` to export the text.

## Performance

Each figure is the geometric mean of paired wall-time speedups over 30 blocks using CPython 3.13 on macOS arm64. A value above 1x means the API was faster than python-pptx 1.0.2 on that job.

| Job | Input | `rusty_pptx` | `rusty_pptx.fast` |
|---|---|---|---|
| extract text | 300 slides | 3.0x | 16.8x |
| to Markdown | 300 slides | 2.0x | 24.0x |
| to JSON | 300 slides | 2.6x | 38.5x |
| search | 100 decks of 100 slides each, 4 workers | 3.8x | 22.4x |
| replace text | 300 slides | 2.6x | 13.7x |
| fill template | 20 slides | 2.3x | 11.1x |
| select slides | 10 of 300 slides written | 0.97x | 17.5x |
| merge | 3 decks of 12 slides each | 2.1x | 16.8x |
| inventory | media deck | 1.5x | 51.9x |
| diff | 2 revisions of a 300-slide deck | 3.7x | 64.1x |

For jobs omitted from this table, see the [full benchmark results](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/fast-benchmarks.md#results).

## Compatibility

`rusty_pptx` targets python-pptx 1.0.2. Differences that can affect existing code include how text fits in a shape and how the library writes timestamps in saved files.

- [Compatibility notes and test coverage](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/compatibility.md)
- [Documented differences from python-pptx](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/divergences.md)

`rusty_pptx.fast` is specific to rusty-pptx.

## Python versions and platforms

The package supports CPython 3.9 through 3.15 with one `abi3` wheel per platform.

- macOS 11 or later on arm64 and macOS 10.12 or later on x86_64
- Linux on x86_64 and aarch64 with manylinux (glibc 2.17) or musllinux 1.2
- Windows on x86_64, plus Windows on arm64 starting with CPython 3.11

Free-threaded CPython builds are unsupported. To build from the source distribution, use Rust 1.98 or later.

## For coding agents

- For a documentation index, use [llms.txt](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/llms.txt). For the README, API signatures, and reference notes in a single file, use [llms-full.txt](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/llms-full.txt).
- For examples, input requirements, and limits, see the [coding agent skill](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/agents/rusty-pptx/SKILL.md).

## License and attributions

rusty-pptx uses the MIT license. Third-party components retain their own licenses. The package includes the license texts and source credits in [LICENSES](https://github.com/AdamKrysztopa/rusty-pptx/tree/HEAD/LICENSES).

- The compatible API and much of its behavior come from Steve Canny's MIT-licensed [python-pptx](https://github.com/scanny/python-pptx).
- The embedded chart workbook writer is ported from XlsxWriter (BSD-2-Clause).
- rusty-pptx is based in part on the work of the FreeType Team. Portions of this software are copyright © 2026 The FreeType Project (https://freetype.org). All rights reserved.
