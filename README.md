# rusty-pptx

<!-- TODO(docs): final wording of every prose section. Code, values, links and the example markers are facts and stay. -->

Read and write PowerPoint `.pptx` files from Python, with a native Rust core. There are two APIs:

- **`rusty_pptx`** follows the python-pptx 1.0.2 API. You use it like python-pptx: change the imports. Known differences are listed under [Compatibility](#compatibility).
- **`rusty_pptx.fast`** does whole jobs (parse, extract, search, replace, fill, merge, compare) entirely in Rust.

Both are faster than python-pptx: the compatible API by {{FP14:summary:B}}, `fast` by {{FP14:summary:C}}, depending on the job. See [Performance](#performance).

## Install

```sh
pip install rusty-pptx
```

The package has no runtime dependencies and does not need python-pptx or lxml.

## API 1: the python-pptx API

Change the import. Submodules keep their names, so `from pptx.util import Inches` becomes `from rusty_pptx.util import Inches`.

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

Use it to build or edit decks shape by shape.

## API 2: `rusty_pptx.fast`

Each function is one complete job. Input is a path, bytes or a binary stream, except where noted. Parsed objects are read-only values; to change a deck, use a function that writes a new file, or API 1. No function overwrites an existing file: it raises `FileExistsError`.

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

### Extract text

<!-- example: extract_text -->
```python
from rusty_pptx import fast

for slide in fast.extract_text("deck.pptx", notes=True, tables=True):
    print(slide.index, slide.title, slide.text, slide.notes)
```

`fast.extract_text_many(paths)` does the same for many decks in parallel, as do `parse_many` and `to_json_many`.

### Markdown and JSON

<!-- example: export -->
```python
from rusty_pptx import fast

markdown = fast.to_markdown("deck.pptx")
payload = fast.to_json("deck.pptx", indent=2)
print(markdown)
print(payload[:80])
```

`to_json` returns bytes. `fast.parse(...).to_dict()` gives the same tree as Python objects.

### Search

<!-- example: search -->
```python
from rusty_pptx import fast

for hit in fast.search(["deck.pptx", "other.pptx"], "budget", ignore_case=True):
    print(hit.source, hit.slide_index, hit.start, hit.end, hit.text)
```

`search` takes a list of decks; `hit.source` is the position in that list. The published wheels search for literal text only: `search(..., regex=True)` raises `NotImplementedError`.

### Replace text

<!-- example: replace_text -->
```python
from rusty_pptx import fast

report = fast.replace_text("deck.pptx", "out.pptx", {"budget": "forecast"})
print(report.replacements, report.per_slide_counts)
```

With `regex=True` each key is a Python regular expression, and the replacement is inserted as written, without group references.

### Fill a template

Placeholders in the template are `{{name}}` for text; `{{#name}}`, as a paragraph of its own in a table row, which repeats that row once per record; and `{{@name}}` as the name of a chart shape.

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

Text values must be `str`. A placeholder with no data raises `KeyError` unless you pass `missing="keep"` or `missing="empty"`.

### Select, split and merge slides

These three take paths only. Slide indices start at 0.

<!-- example: slides -->
```python
from rusty_pptx import fast

picked = fast.select_slides("deck.pptx", "picked.pptx", [1, 0])
parts = fast.split("deck.pptx", "slides")  # creates the folder; it must not exist
merged = fast.merge(["deck.pptx", "other.pptx"], "merged.pptx")
print(len(picked.slide_ids), len(parts.outputs), merged.slide_count)
```

Signed and macro-enabled packages are refused. Each report lists the links it had to drop and the metadata it left out.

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

The [diff rules](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/fast-diff.md) say what is compared and how slides and shapes are matched.

`fast` also has `chart_data`, `metadata`, `set_core_properties` and `thumbnail`.

## Which one to use

| You want to | Use |
|---|---|
| Run existing python-pptx code | `rusty_pptx` |
| Create or edit slides, shapes, charts, tables or formatting | `rusty_pptx` |
| Read text or structure from one deck or thousands | `rusty_pptx.fast` |
| Search, replace, fill a template, split, merge or compare | `rusty_pptx.fast` |

The two work on files, so one program can use both.

## Performance

<!-- TODO(docs): fill from FP14's summary.json, macOS-arm64 cohort, CPython 3.13. A cell {{FP14:<row>:B}} or :C is 1 / rows[<row>].ratios.<B or C>.time.geomean, written like "3.1x"; a summary cell is the lowest to highest of its column. Remove this comment and drop any job FP14 removes from the release. -->

Speed relative to python-pptx 1.0.2 on the same job (higher is faster), CPython 3.13 on macOS arm64.

| Job | Input | `rusty_pptx` | `rusty_pptx.fast` |
|---|---|---|---|
| parse | 300 slides | {{FP14:3.13/parse/deck300:B}} | {{FP14:3.13/parse/deck300:C}} |
| extract text | 300 slides | {{FP14:3.13/text/deck300:B}} | {{FP14:3.13/text/deck300:C}} |
| to Markdown | 300 slides | {{FP14:3.13/markdown/deck300:B}} | {{FP14:3.13/markdown/deck300:C}} |
| to JSON | 300 slides | {{FP14:3.13/json/deck300:B}} | {{FP14:3.13/json/deck300:C}} |
| search | 100 decks | {{FP14:3.13/search/batch100:B}} | {{FP14:3.13/search/batch100:C}} |
| replace text | 300 slides | {{FP14:3.13/replace_text/deck300:B}} | {{FP14:3.13/replace_text/deck300:C}} |
| fill template | 20 slides | {{FP14:3.13/fill_template/template20:B}} | {{FP14:3.13/fill_template/template20:C}} |
| select slides | 300 slides | {{FP14:3.13/select_slides/deck300:B}} | {{FP14:3.13/select_slides/deck300:C}} |
| split | 300 slides | {{FP14:3.13/split/deck300:B}} | {{FP14:3.13/split/deck300:C}} |
| merge | 3 decks | {{FP14:3.13/merge/merge3:B}} | {{FP14:3.13/merge/merge3:C}} |
| inventory | media deck | {{FP14:3.13/inventory/media:B}} | {{FP14:3.13/inventory/media:C}} |
| extract media | media deck | {{FP14:3.13/extract_media/media:B}} | {{FP14:3.13/extract_media/media:C}} |
| diff | 300 slides | {{FP14:3.13/diff/deck300+edited:B}} | {{FP14:3.13/diff/deck300+edited:C}} |

## Compatibility

The compatible API targets python-pptx 1.0.2. It is not a byte-for-byte copy of every behaviour:

- [Compatibility notes](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/compatibility.md)
- [Known differences from python-pptx](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/divergences.md)

`rusty_pptx.fast` has no counterpart in python-pptx.

## Python versions and platforms

CPython 3.9 to 3.15, one `abi3` wheel per platform:

- macOS 11 or later on arm64, macOS 10.12 or later on x86_64
- Linux x86_64 and aarch64: manylinux (glibc 2.17) and musllinux 1.2
- Windows x86_64, and Windows arm64 from CPython 3.11

Free-threaded CPython is not supported. Building from the source distribution needs Rust 1.98 or later.

## For coding agents

- [llms.txt](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/llms.txt) and [llms-full.txt](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/llms-full.txt)
- [A skill for coding agents](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/agents/rusty-pptx/SKILL.md)

## Licence and attributions

rusty-pptx is released under the MIT licence. Third-party parts keep their own licences; the texts ship with the package and are in [LICENSES](https://github.com/AdamKrysztopa/rusty-pptx/tree/HEAD/LICENSES).

- The API and much of the behaviour are ported from [python-pptx](https://github.com/scanny/python-pptx) by Steve Canny (MIT).
- Chart workbooks are ported from XlsxWriter (BSD-2-Clause).
- rusty-pptx is based in part on the work of the FreeType Team. Portions of this software are copyright © 2026 The FreeType Project (https://freetype.org). All rights reserved.
