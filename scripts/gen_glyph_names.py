#!/usr/bin/env python3
"""Extract the glyph name tables FreeType 2.14.3 builds a Unicode map from.

    gen_glyph_names.py FREETYPE_SOURCE_DIR

writes crates/rusty-pptx-core/src/fonts/data/ft_adobe_glyph_list.bin, the compressed
Adobe Glyph List `ft_get_adobe_glyph_index` walks (src/psnames/pstables.h),
mac_glyph_names.txt, the 258 standard Macintosh glyph names (src/sfnt/ttpost.c),
cff_sid_names.txt, the 391 CFF standard strings (src/psnames/pstables.h), and
cff_charsets.txt, the predefined Expert and Expert Subset charsets, and
cff_standard_encoding.txt, the 256 SIDs of the Standard Encoding (src/cff/cffload.c).
Both are used under the FreeType License; see LICENSES/FreeType-FTL.txt.
"""

from __future__ import annotations

import pathlib
import re
import sys

OUT = (
    pathlib.Path(__file__).resolve().parent.parent
    / "crates/rusty-pptx-core/src/fonts/data"
)


def adobe_glyph_list(source: str) -> bytes:
    match = re.search(
        r"ft_adobe_glyph_list\[(\d+)L?\]\s*#?[^{]*=\s*\{(.*?)\};", source, re.DOTALL
    )
    if match is None:
        match = re.search(
            r"ft_adobe_glyph_list\[(\d+)L?\].*?\{(.*?)\}", source, re.DOTALL
        )
    assert match, "ft_adobe_glyph_list not found"
    values = bytes(int(v) for v in re.findall(r"\d+", match.group(2)))
    assert len(values) == int(match.group(1)), (len(values), match.group(1))
    return values


def mac_names(source: str) -> list[str]:
    body = source.split("tt_post_default_names[258]", 1)[1].split("};", 1)[0]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.DOTALL)
    names = re.findall(r'"([^"]*)"', body)
    assert len(names) == 258, len(names)
    return names


def sid_names(source: str) -> list[str]:
    body = source.split("ft_standard_glyph_names[3696]", 1)[1].split("\n  }", 1)[0]
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.DOTALL)
    pool = bytearray()
    for token in re.findall(r"'(.)'|(\d+)", body):
        pool.append(ord(token[0]) if token[0] else int(token[1]))
    assert len(pool) == 3696, len(pool)
    table = source.split("ft_sid_names[FT_NUM_SID_NAMES]", 1)[1].split("\n  }", 1)[0]
    offsets = [int(v) for v in re.findall(r"\d+", table.split("{", 1)[1])]
    assert len(offsets) == 391, len(offsets)
    return [pool[o : pool.index(0, o)].decode("ascii") for o in offsets]


def charset(source: str, name: str, size: int) -> list[int]:
    body = source.split(f"{name}[{size}]", 1)[1].split("};", 1)[0].split("{", 1)[1]
    values = [int(v) for v in re.findall(r"\d+", body)]
    assert len(values) == size, (name, len(values))
    return values


def main() -> int:
    root = pathlib.Path(sys.argv[1])
    OUT.mkdir(parents=True, exist_ok=True)
    pstables = (root / "src/psnames/pstables.h").read_text("latin-1")
    ttpost = (root / "src/sfnt/ttpost.c").read_text("latin-1")
    (OUT / "ft_adobe_glyph_list.bin").write_bytes(adobe_glyph_list(pstables))
    cffload = (root / "src/cff/cffload.c").read_text("latin-1")
    (OUT / "cff_sid_names.txt").write_text("\n".join(sid_names(pstables)) + "\n")
    (OUT / "cff_charsets.txt").write_text(
        "\n".join(
            " ".join(map(str, charset(cffload, name, size)))
            for name, size in (
                ("cff_expert_charset", 166),
                ("cff_expertsubset_charset", 87),
            )
        )
        + "\n"
    )
    (OUT / "cff_standard_encoding.txt").write_text(
        " ".join(map(str, charset(cffload, "cff_standard_encoding", 256))) + "\n"
    )
    (OUT / "mac_glyph_names.txt").write_text("\n".join(mac_names(ttpost)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
