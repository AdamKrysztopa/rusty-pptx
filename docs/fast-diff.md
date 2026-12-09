# `rusty_pptx.fast.diff` (preview, schema version 1)

`diff(a, b, *, by="slide_id") -> DeckDiff` compares two saved revisions. Each input can be any
source that `fast.parse` accepts. The function parses both with `strict=False`. It reads each
stream from its current position. If both inputs are streams, it reads `a` first.

The function checks `by` before reading either input. A non-string raises `TypeError`.
The only accepted strings are `"slide_id"` and `"index"`. Any other string raises `ValueError`.

## What is compared

The comparison reports added and removed slides, changes in their relative order, and added or
removed shapes. For matched shapes, it compares `name`, `kind`, `left`, `top`, `width`, `height`,
and `rotation`. It also compares text in shape text frames and table cells.

The comparison skips run formatting, table layout and merge metadata, shape stacking order,
notes, chart and picture payloads, and deck metadata.

## Identity is best effort

- `by="slide_id"` pairs slides by stored ID. If an ID repeats, occurrences pair in the order
  they appear in each deck. This includes the parser's `0` fallback. `by="index"` pairs slides
  by position. Any extra slides at the end of either deck count as additions or removals, and
  `moved_slides` is empty.
- Within each pair of sibling lists, shapes match by positive `shape_id` if that ID occurs
  exactly once on each side. The remaining shapes match only if they have the same sibling index
  and the same `(shape_id, name, kind)`. Unmatched shapes count as additions or removals. The
  same rules apply to the children of matched groups, using each group's path in its own deck.
  Renaming a shape with a unique positive ID counts as one modification. A change in path alone
  produces no entry. Reusing an ID can pair a replacement with the original shape. Moving a
  shape to another parent counts as a removal and an addition.
- A single entry covers the entire subtree of each added or removed slide or shape.

## Slide moves

The comparison takes the matched slides in `b` order and looks up their positions in `a`.
It keeps one longest increasing subsequence of those positions. Lower-bound tail replacement
and reconstruction from predecessors make this choice deterministic. Every other matched slide
counts as a move, in `b` order.

Each `SlideRef` gives the slide's index in its own deck. An insertion or removal alone produces
no moves. Added slides appear in `b` order and removed slides in `a` order.

## Order of `shape_changes`

The comparison visits matched slides in `b` order. Within each sibling list, it visits shapes
in `b` order and descends into each matched shape's children before the next sibling. Removals
come last in each sibling list, in `a` order.

Each entry has the form `((before, after), change)`. The pair of addresses is a unique key.
Each address is `(slide_index, slide_id, path)` in its own deck, or `None` on the missing side.
`fields` lists only the changed fields, in the [order given above](#what-is-compared).

## Text

To flatten a text frame, the comparison joins its paragraph texts with `"\n"`. It preserves
field text and soft breaks as parsed, with `"\x0b"` for a soft break. It compares the shape's
own frame first, then table cells by row and column at every coordinate present in either table.
`before_present` and `after_present` indicate whether the frame exists in each deck. If an
empty frame appears or disappears, both strings are empty and the change has no spans.

For unequal strings, the comparison trims the common prefix and suffix by Unicode code point
without letting them overlap. A pure insertion or deletion takes one span. Otherwise, a
longest common subsequence table aligns the remaining text. The alignment takes matching code
points first. On a tie between two unmatched steps, it advances on the before side. Consecutive
unmatched steps form one span.

Each span uses half-open ranges of Unicode code point offsets in the respective flattened
frames. Applying the replacement slices and keeping the text outside the spans reconstructs
the second frame's text exactly.

The table can use up to 65,536 cells per frame and 1,048,576 cells across the entire call.
The comparison counts cells in output order, using checked arithmetic before allocating each
table. If a table would exceed either limit, the comparison reports the trimmed middle as one
replacement with `coarse=True`. Processing text outside the table takes linear time.
