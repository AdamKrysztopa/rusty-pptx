#!/usr/bin/env python3
"""Glyph by glyph, FreeType 2.14.3 against the Rust autohinter.

    glyphdiff.py --ftdump BIN --dump BIN FONT PPEM [PPEM ...]

`ftdump` is tools/autohint/ftdump.c linked with a FreeType 2.14.3 built with HarfBuzz, as Pillow's; `dump` is
`examples/autohint_dump`. Prints the glyphs whose advance or control box differ and a
summary of how many.
"""

import argparse
import subprocess


def lines(cmd):
    out = subprocess.run(
        cmd, capture_output=True, text=True, check=False
    ).stdout.splitlines()
    return {int(row.split()[0]): row.split()[1:] for row in out if row[0].isdigit()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ftdump", required=True)
    ap.add_argument("--dump", required=True)
    ap.add_argument("--limit", type=int, default=12)
    ap.add_argument("font")
    ap.add_argument("ppem", nargs="+")
    args = ap.parse_args()
    for ppem in args.ppem:
        ft = lines([args.ftdump, args.font, ppem])
        rs = lines([args.dump, args.font, ppem])
        bad = [g for g in ft if ft[g] != rs.get(g)]
        print(f"ppem {ppem}: {len(ft)} glyphs, {len(bad)} differ")
        for g in bad[: args.limit]:
            print(f"  gid {g}: ft {ft[g]} rust {rs.get(g)}")


if __name__ == "__main__":
    main()
