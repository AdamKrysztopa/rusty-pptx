#!/usr/bin/env python3
"""Record what FreeType 2.14.3 makes of the glyphs the automatic hinter treats specially.

For three corpus fonts with their `fpgm` and `prep` tables renamed away (the mutants
`t22d_autohinted_*` of tests/corpus/font_tables_expected.json), at four sizes, it records
for every glyph that has a code point of FreeType's diacritics database, and for ASCII,
the advance and the control box, in 26.6, that `FT_Load_Glyph(FT_LOAD_DEFAULT)` gives.
The unit test `fonts::tests::autohinted_glyphs_match_freetype` compares them with the
Rust hinter.

    gen_autohint_glyphs.py --ftdump BIN        rewrite tests/corpus/autohint_glyphs_expected.json
    gen_autohint_glyphs.py --ftdump BIN --check  fail if it is stale

BIN is tools/autohint/ftdump.c linked with FreeType 2.14.3 built with HarfBuzz
(`./configure --with-harfbuzz=yes --with-png=no --with-zlib=no --with-bzip2=no
--with-brotli=no`), as Pillow 13.0.0 bundles it: its libfreetype links libharfbuzz.
Needs fontTools.
"""

import argparse
import json
import pathlib
import re
import subprocess
import sys
import tempfile

from fontTools.ttLib import TTFont

REPO = pathlib.Path(__file__).resolve().parent.parent
OUT = REPO / "tests/corpus/autohint_glyphs_expected.json"
FONTS = ("DejaVuSans", "Carlito-Regular", "NotoSans-Regular")
SIZES = (5, 9, 12, 20)
DATABASE = REPO / "vendor/skrifa/generated/generated_autohint_adjust.rs"


def mutant_bytes(mutant: dict) -> bytes:
    data = bytearray((REPO / "tests/corpus/fonts" / mutant["base"]).read_bytes())
    for offset, value in mutant["edits"]:
        data[offset] = value
    return bytes(data)


def database_codepoints() -> list[int]:
    return sorted(
        {int(m, 16) for m in re.findall(r"\((0x[0-9A-F]+), 0x", DATABASE.read_text())}
    )


def build(ftdump: str) -> dict:
    mutants = {
        m["id"]: m
        for m in json.loads(
            (REPO / "tests/corpus/font_tables_expected.json").read_text("utf-8")
        )["mutants"]
    }
    codepoints = database_codepoints() + list(range(0x20, 0x7F))
    fonts = []
    for stem in FONTS:
        mutant = next(
            m for i, m in mutants.items() if i.endswith("_autohinted_" + stem)
        )
        data = mutant_bytes(mutant)
        with tempfile.NamedTemporaryFile(suffix=".ttf") as handle:
            handle.write(data)
            handle.flush()
            cmap = TTFont(handle.name).getBestCmap()
            glyphs = sorted(
                {
                    TTFont(handle.name).getGlyphID(cmap[c])
                    for c in codepoints
                    if c in cmap
                }
            )
            rows = {}
            for size in SIZES:
                out = subprocess.run(
                    [ftdump, handle.name, str(size)],
                    capture_output=True,
                    text=True,
                    check=True,
                ).stdout.splitlines()
                by_gid = {
                    int(r.split()[0]): [int(v) for v in r.split()[1:]] for r in out
                }
                rows[str(size)] = [[g, *by_gid[g]] for g in glyphs]
        fonts.append({"mutant": mutant["id"], "sizes": rows})
    return {
        "generator": "scripts/gen_autohint_glyphs.py",
        "freetype": "2.14.3",
        "columns": ["gid", "advance", "x_min", "y_min", "x_max", "y_max"],
        "fonts": fonts,
    }


def encode(data: dict) -> str:
    head = {k: v for k, v in data.items() if k != "fonts"}
    lines = []
    for font in data["fonts"]:
        sizes = ",\n".join(
            f' "{size}": [' + ",".join(json.dumps(r) for r in rows) + "]"
            for size, rows in font["sizes"].items()
        )
        lines.append(
            '{"mutant": '
            + json.dumps(font["mutant"])
            + ', "sizes": {\n'
            + sizes
            + "\n}}"
        )
    return json.dumps(head)[:-1] + ', "fonts": [\n' + ",\n".join(lines) + "\n]}\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ftdump", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = encode(build(args.ftdump))
    if args.check:
        if not OUT.is_file() or OUT.read_text("utf-8") != text:
            print(f"stale: {OUT.relative_to(REPO)}", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, "utf-8")
    print(f"wrote {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
