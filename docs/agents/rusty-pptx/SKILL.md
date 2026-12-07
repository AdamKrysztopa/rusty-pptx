---
name: rusty-pptx
description: Use when Python code must read, create, edit, search, compare, split, merge or fill PowerPoint .pptx files, when python-pptx is too slow, or when a project already imports rusty_pptx.
---

<!-- TODO(docs): final wording of the description and all prose. -->

# rusty-pptx

`pip install rusty-pptx`, import `rusty_pptx`. CPython 3.9 or later, no runtime dependencies.

## When to use it

Use it for `.pptx` work from Python. It does not render slides to images or PDF, and it does not read the old binary `.ppt` format.

## Pick the API

| Task | API |
|---|---|
| Existing python-pptx code | `rusty_pptx` (change the imports) |
| Build or restyle slides, shapes, charts, tables | `rusty_pptx` |
| Get text, structure or metadata out | `rusty_pptx.fast` |
| Many decks at once | `rusty_pptx.fast` (`search`, `parse_many`, `extract_text_many`, `to_json_many`) |
| Replace, fill a template, split, merge, compare | `rusty_pptx.fast` |

`fast` has no function for adding or restyling shapes. Write with `fast`, then reopen with `rusty_pptx.Presentation` if you need both.

## Recipes

Text of a deck, for a prompt or an index:

```python
from rusty_pptx import fast

markdown = fast.to_markdown("deck.pptx")
```

Per-slide text across many decks, where a broken file must not stop the batch:

```python
from rusty_pptx import fast

results = fast.extract_text_many(["deck.pptx", "other.pptx"], on_error="return")
for result in results:
    if isinstance(result, fast.ParseError):
        print("unreadable:", result)
    else:
        print([slide.title for slide in result])
```

Fill a template (`{{name}}` text; `{{#name}}` as its own paragraph in a table row to repeat; `{{@name}}` as a chart shape's name):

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

Edit one shape with the python-pptx API, using an address found by `fast`:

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

**Input types.** Reading functions take a path, `bytes`, `bytearray`, `memoryview` or a binary stream. `select_slides`, `split` and `merge` take paths only. Every output is a path.

**Lists.** `search`, `merge` and the `*_many` functions take a list of decks, not one deck.

**Read-only values.** `fast` objects cannot be changed; assignment raises `AttributeError`. They compare, hash and pickle by value, and `copy` returns the same object. Do not test them with `is`: nothing promises that two reads give one object.

**Identity.** An address is `(slide_index, slide_id, path)`. `slide_index` and `path` are positions in the file as it was read: after slides or shapes move, parse again. `slide_id` is the id stored in the file and can be missing (`0`) or repeated in a damaged deck. A `path` that starts with `-1` is in the notes. `diff` matches by these ids on a best-effort basis.

**Regular expressions.** The published wheels search for literal text only: `search(..., regex=True)` raises `NotImplementedError`. `replace_text(..., regex=True)` takes Python regular expressions, and inserts the replacement as written, without group references.

**Output paths.** Nothing is overwritten: an existing output raises `FileExistsError`, including writing back onto the source. `split` creates its folder, which must not exist. `extract_media` writes into a folder that must exist.

**What is refused.** `select_slides`, `split` and `merge` refuse signed and macro-enabled packages. Their reports list `dropped_links` and `omitted_metadata`: check them.

**Errors.** An unreadable or over-limit deck raises `fast.ParseError`; a missing file raises `FileNotFoundError`; one deck passed where a list is expected raises `TypeError`.

**Limits.**

| What | Limit |
|---|---|
| One input deck | 512 MiB |
| Media written by one `extract_media` | 512 MiB uncompressed |
| One output of `select_slides`, `split`, `merge` | 4 GiB uncompressed |
| Decks in one `merge` | 4,096 |
| Rows one `fill_template` may add | 100,000 |
| Nested groups on a slide | 64 |
| Points in one chart cache | 1,000,000 |

## More

- README: https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/README.md
- Everything in one file: https://raw.githubusercontent.com/AdamKrysztopa/rusty-pptx/HEAD/llms-full.txt
- Differences from python-pptx: https://github.com/AdamKrysztopa/rusty-pptx/blob/HEAD/docs/divergences.md
