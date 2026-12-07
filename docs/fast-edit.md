# FAST edit: replace_text and set_core_properties

TODO(docs): final wording. Facts only below.

## Behaviour recorded by tests

- Only members whose text changed are re-deflated; every other member keeps its source order and uncompressed bytes (`tests/fast/test_replace_text.py`).
- A match spanning several consecutive `a:r` runs keeps the first consumed run's formatting and hyperlink.
- `set_core_properties` edits `/docProps/core.xml` in place, or creates it (relationship and content-type override included) when the package has none.
- Strict package comparison against the compatible save (changed members spliced into the source ZIP) has zero diffs for all 21 parametrized edit cases.

## deck300 paired measurement (A9 diagnostic)

Command: `uv run python -m bench.fast_edit --decks deck300 --pairs 10`. Python 3.13.18, python-pptx 1.0.2, 12 CPUs. 1-minute load was 10.6 at the start and 10.0 at the end of the run, so every pair is flagged high-load. FAST's open phase runs from the call to the start of the archive callback (argument preparation, opening the file, indexing the ZIP); the parse of each part is inside replace.

| | FAST | python-pptx |
|---|---|---|
| median wall | 12.0 ms | 154.7 ms |
| open / replace / save | 0.16 / 9.8 / 2.0 ms | 27.8 / 81.4 / 45.5 ms |
| peak RSS | 44.1 MB | 67.9 MB |

Speedup: geometric mean 12.3x, minimum 7.7x (one pair; the other nine are 12.2x to 13.7x). Target minimum 10x: **not met** on this sample; a repeat run at load 9.1 to 9.8 gave 12.9x geometric mean and 12.2x minimum, and is not the committed receipt. RSS ratio maximum 0.66 (target at most 1.0): met. Both sides made the 11 replacements and 11 changed members that a scan of the stored run texts finds in deck300 (11 of 326 slide and notes members), and every pair was checked against that scan, not only against the other side. The official quiet-window numbers belong to the release measurement.
