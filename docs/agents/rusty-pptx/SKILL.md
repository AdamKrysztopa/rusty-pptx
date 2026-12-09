---
name: rusty-pptx
description: Use rusty-pptx to read, create, edit, search, compare, split, or merge .pptx files and fill presentation templates in Python. Use this skill when a project imports rusty_pptx or when processing decks with python-pptx is too slow.
---

# rusty-pptx

Install with `pip install rusty-pptx`, then import `rusty_pptx`. The package supports standard CPython builds from 3.9 through 3.15. It has no required Python runtime dependencies.

## When to use it

Use the library to read and write `.pptx` presentations. Rendering slides to images or PDF and reading binary `.ppt` files are outside its scope.

## Pick the API

| Task | API |
|---|---|
| Adapt existing python-pptx code | Change the imports to `rusty_pptx` |
| Create or restyle slides, shapes, charts, and tables | `rusty_pptx` |
| Extract text or inspect a deck's structure or metadata | `rusty_pptx.fast` |
| Search, parse, or export several decks at once | `rusty_pptx.fast` (`search`, `parse_many`, `extract_text_many`, `to_json_many`) |
| Replace text, fill templates, split or merge decks, or compare revisions | `rusty_pptx.fast` |

To add or restyle shapes after a `fast` edit, open the output file with `rusty_pptx.Presentation`.

## Recipes

Export a deck's text as Markdown for a prompt or an index.

```python
from rusty_pptx import fast

markdown = fast.to_markdown("deck.pptx")
```

Extract text by slide from several decks. This example returns a parse error in each failed deck's place and keeps the results for the other decks.

```python
from rusty_pptx import fast

results = fast.extract_text_many(["deck.pptx", "other.pptx"], on_error="return")
for result in results:
    if isinstance(result, fast.ParseError):
        print("unreadable:", result)
    else:
        print([slide.title for slide in result])
```

Use `{{name}}` to insert text. To repeat a table row, put `{{#name}}` alone in the first paragraph of its first cell. To update a chart, name its shape `{{@name}}`.

```python
from rusty_pptx import fast

report = fast.fill_template(
    "template.pptx",
    "report.pptx",
    {"title": "Report"},
    missing="keep",
)
print(report.missing_keys)
```

Use `fast` to find the first matching slide, then edit that slide's title with the python-pptx API.

```python
import rusty_pptx
from rusty_pptx import fast

hit = fast.search(["deck.pptx"], "budget")[0]
prs = rusty_pptx.Presentation("deck.pptx")
slide = prs.slides[hit.slide_index]
slide.shapes.title.text = "Found it"
prs.save("out.pptx")
```

## Pitfalls

**Input types.** Readers accept a file path, `bytes`, `bytearray`, a C-contiguous `memoryview` with one byte per item, or a binary stream at its current position. Supply file paths for `select_slides`, `split`, and `merge`. For functions that write files, pass the destination as a path.

**Multiple inputs.** Pass an iterable of decks to `search` and the `*_many` functions. Pass an iterable of file paths to `merge`. For a single deck, use a one-item list.

**Read-only records.** Assigning to a `fast` record raises `AttributeError`. Records compare, hash, and pickle by value. A shallow `copy` returns the same object. Separate reads can return distinct objects with equal values, so avoid comparing them with `is`.

**Addresses.** Each address is `(slide_index, slide_id, path)`. The `slide_index` and `path` refer to positions at the time of parsing. Parse the deck again after moving slides or shapes. The stored `slide_id` can occur more than once in a damaged deck. A missing or unreadable ID appears as `0`. A `path` starting with `-1` points into the notes. By default, `diff` matches slides by stored ID and pairs repeated IDs in occurrence order.

**Regular expressions.** The published wheels support literal searches only. Calling `search(..., regex=True)` raises `NotImplementedError`. With `replace_text(..., regex=True)`, patterns are Python regular expressions. Replacement strings are literal, including any references to capture groups.

**Output paths.** Writing to an existing file raises `FileExistsError`, including when the destination is the source. Give `split` a new directory path and let it create the directory. Give `extract_media` an existing directory.

**Selecting, splitting, and merging slides.** `select_slides`, `split`, and `merge` reject signed or macro-enabled presentations. Check `dropped_links` and `omitted_metadata` for each output. For a split, these fields appear on the individual output reports.

**Errors.** A deck that fails to parse or exceeds a parsing limit raises `fast.ParseError`. A missing input file raises `FileNotFoundError`. Passing a single source directly to `search` or a `*_many` function raises `TypeError`.

**Limits.**

| Resource | Limit |
|---|---|
| Input deck size | 512 MiB |
| Total media per `extract_media` call | 512 MiB uncompressed |
| Each output deck from `select_slides`, `split`, or `merge` | 4 GiB uncompressed |
| Input decks per `merge` call | 4,096 |
| Rows generated per `fill_template` call | 100,000 |
| Group nesting depth on a slide | 64 |
| Points per chart cache | 1,000,000 |

## More

- [Installation and API overview](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/README.md)
- [README, API signatures, and reference notes in one file](https://raw.githubusercontent.com/AdamKrysztopa/rusty-pptx/HEAD/llms-full.txt)
- [Compatibility differences from python-pptx](https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/divergences.md)
