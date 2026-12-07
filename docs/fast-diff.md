# `rusty_pptx.fast.diff` (preview, schema version 0)

<!-- TODO(docs): final wording; the rules below are the contract. -->

`diff(a, b, *, by="slide_id") -> DeckDiff` compares two saved revisions. Both operands take the
sources `fast.parse` takes and are read with `strict=False`. A stream operand is read from its
current position, `a` first. `by` is checked before either input is read: a non-string raises
`TypeError`, any string other than `"slide_id"` and `"index"` raises `ValueError`.

## What is compared

Slide additions, removals and relative moves; shape additions and removals; changes of a matched
shape's `name`, `kind`, `left`, `top`, `width`, `height` and `rotation`; and text edits in shape
frames and table cells. Run formatting, table layout and merge metadata, shape stacking order,
notes, chart and picture payloads and deck metadata are outside the comparison.

## Identity is best effort

- `by="slide_id"` pairs slides by the stored slide id; the occurrences of a repeated id (including
  the parser's `0` fallback) pair in each deck's order. `by="index"` pairs by position; an unmatched
  tail is added or removed and `moved_slides` is empty.
- Within a pair of sibling lists a positive `shape_id` occurring once on each side pairs the two
  shapes. The shapes left over pair at the same sibling index when `(shape_id, name, kind)` agree.
  The rest are additions and removals. Paired groups recurse with their own paths. A rename of a
  uniquely identified shape is one modification and a path shift alone is no change. Id reuse can
  pair a replacement with the shape it replaced; a shape moved to another parent is a removal and
  an addition.
- Added and removed slides, and added and removed shapes, cover their whole subtree with one entry.

## Slide moves

The matched slides are taken in `b` order as their positions in `a`. One longest increasing run
is kept (lower-bound tail replacement, predecessor reconstruction, so ties are deterministic) and
every other matched slide is a move, in `b` order. Each `SlideRef` carries the slide's own index in
its deck. Inserting or removing a slide alone moves nothing. Added slides follow `b` order and
removed slides `a` order.

## Order of `shape_changes`

Matched slides in `b` order; within a sibling list the shapes in `b` order, each followed
depth-first by its children, then the removals of that list in `a` order. Each entry is
`((before, after), change)`; an address is `(slide_index, slide_id, path)` in its own deck and is
`None` on the missing side. Keys are unique. `fields` lists only the changed fields in the order
above.

## Text

A present frame flattens as its paragraph texts joined with `"\n"`; soft breaks and field text stay
as the parser has them (`"\x0b"` for a break). A shape's own frame comes first, then table cells by
row and column over the union of both tables' coordinates. `before_present` and `after_present` say
whether the frame exists on each side; a frame appearing or disappearing with both strings empty
has no spans.

The common code point prefix and suffix of unequal strings are stripped without overlap. A pure
insertion or deletion is one span. Otherwise a longest-common-subsequence table over the rest takes
an equal code point first and consumes the before side on ties, and consecutive unmatched steps
coalesce into one span. Offsets are half-open code point offsets in the respective flattened
frames; the gaps between spans plus the replacement slices rebuild the after text exactly.

The table is limited to 65,536 cells for one frame and 1,048,576 cells for one call, counted with
checked arithmetic before it is allocated, in the order the changes are emitted. A frame that would
exceed either limit is reported as the trimmed middle in one replacement with `coarse=True`. Text
outside the table is handled in linear time.
