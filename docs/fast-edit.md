# Editing with `replace_text` and `set_core_properties`

## Edit behavior

- `replace_text` recompresses only ZIP members whose text changes. It copies all other members in their original order with their uncompressed bytes intact.
- When a match spans consecutive `a:r` runs, the replacement keeps the formatting and hyperlink of the first matched run.
- `set_core_properties` writes a new deck. It follows the package relationship to update an existing core properties part. When setting properties on a package that lacks the part and its relationship, it creates `/docProps/core.xml` and adds the relationship and content-type override.
- All 21 parameterized edit cases matched the compatible API in a strict package comparison. The reference package used the source ZIP with only the changed members taken from the compatible API's output. [Edit cases](../tests/fast/test_replace_text.py)

## Paired measurements on deck300

The benchmark ran on 12 CPUs with Python 3.13.18 and python-pptx 1.0.2. The command was `uv run python -m bench.fast_edit --decks deck300 --pairs 10`. Other builds ran at the same time. The one-minute load average was 10.6 at the start and 10.0 at the end. All ten pairs ran under high load.

For `replace_text`, the open phase starts at the call and ends when the archive callback begins. It includes argument preparation, opening the file, and indexing the ZIP. Parsing each part counts toward the replace phase.

| Median across ten pairs | `replace_text` | python-pptx |
|---|---|---|
| Wall time | 12.0 ms | 154.7 ms |
| Open / replace / save | 0.16 / 9.8 / 2.0 ms | 27.8 / 81.4 / 45.5 ms |
| Peak resident set size (RSS) | 44.1 MiB | 67.9 MiB |

The geometric mean speedup was 12.3×. One pair fell below the 10× minimum target at 7.7×. The other nine ranged from 12.2× to 13.7×. The largest ratio of `replace_text` peak RSS to python-pptx peak RSS was 0.66, within the target of 1.0 or less.

A repeat run at a load average of 9.1 to 9.8 gave a geometric mean speedup of 12.9× and a minimum of 12.2×. The results file covers only the first run. The release benchmark calls for a separate run on a quiet system.

A scan of the stored run text in deck300 found 11 matches across 11 of its 326 slide and notes members. The benchmark checked both outputs in every pair against that scan. Both implementations made all 11 replacements and changed exactly those 11 members.
