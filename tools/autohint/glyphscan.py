#!/usr/bin/env python3
"""Glyph by glyph over many fonts: how many glyphs the Rust autohinter and FreeType
2.14.3 (built with HarfBuzz, as Pillow's) give the same advance and control box for.

    glyphscan.py --ftdump BIN --dump BIN --list FILE [--sizes 1,5,9,...]

FILE has one font path per line (see autohinted_faces.py). Prints, per font, the sizes
that differ with how many glyphs, then the totals."""

import argparse
import concurrent.futures
import subprocess


def lines(cmd):
    out = subprocess.run(
        cmd, capture_output=True, text=True, check=False
    ).stdout.splitlines()
    return {row.split()[0]: row.split()[1:] for row in out if row[:1].isdigit()}


def reachable(font):
    """The glyph indices (as strings) some code point of the font's cmap maps to."""
    from fontTools.ttLib import TTFont

    face = TTFont(font, fontNumber=0, lazy=True)
    return {str(face.getGlyphID(name)) for name in face.getBestCmap().values()}


def one(args, font, ppem):
    ft = lines([args.ftdump, font, str(ppem)])
    rs = lines([args.dump, font, str(ppem)])
    if args.reachable:
        keep = reachable(font)
        ft = {g: v for g, v in ft.items() if g in keep}
    bad = [g for g in ft if ft[g] != rs.get(g)]
    return font, ppem, len(ft), bad[:3], len(bad)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ftdump", required=True)
    ap.add_argument("--dump", required=True)
    ap.add_argument("--list", required=True)
    ap.add_argument("--sizes", default="1,5,9,12,18,33,72")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument(
        "--reachable",
        action="store_true",
        help="only the glyphs a code point of the cmap maps to (needs fontTools); the "
        "others take their style from GSUB when FreeType is built with HarfBuzz",
    )
    args = ap.parse_args()
    with open(args.list, encoding="utf-8") as handle:
        fonts = [line.strip() for line in handle if line.strip()]
    sizes = [int(s) for s in args.sizes.split(",")]
    total = bad_total = 0
    per_font = {}
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        jobs = [pool.submit(one, args, f, s) for f in fonts for s in sizes]
        for job in jobs:
            font, ppem, n, sample, bad = job.result()
            total += n
            bad_total += bad
            if bad:
                per_font.setdefault(font, []).append((ppem, bad, sample))
    for font, rows in per_font.items():
        print(
            font, ", ".join(f"{p}px:{b}" for p, b, _ in rows), "first gids", rows[0][2]
        )
    print(
        f"fonts {len(fonts)}, glyph loads {total}, differing {bad_total}, fonts with a difference {len(per_font)}"
    )


if __name__ == "__main__":
    main()
