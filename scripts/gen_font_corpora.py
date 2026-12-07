#!/usr/bin/env python3
"""The three bytecode corpora of T22a, as committed, seed-reproducible data.

Each corpus is a list of mutants of the public corpus fonts: 1 to 128 byte edits inside the
hinting bytecode (`fpgm`, `prep`, `cvt `, `maxp`, or the instructions of one glyph),
drawn from a seeded generator, with the outcome of Pillow 13.0.0 BASIC `getbbox` at
7 sizes for 4 texts. rusty_pptx must match every one (`damaged_bytecode_corpora_match_pillow`).

    gen_font_corpora.py           regenerate the mutants from their seeds; record Pillow's outcomes
    gen_font_corpora.py --check   regenerate the mutants only; fail if they differ from the committed
                                  ones (no oracle needed; what tests/test_font_corpora.py runs)
    gen_font_corpora.py --check --outcomes
                                  also fail if Pillow's outcomes differ (oracle environment)

The files are tests/corpus/font_corpus_<name>.json.gz.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import pathlib
import random
import struct
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
FONT_DIR = REPO / "tests/corpus/fonts"
OUT_DIR = REPO / "tests/corpus"
CORPORA = {
    "implementer": (20261119, 3000),
    "seed4242": (4242, 2000),
    "round1": (20261120, 3000),
}
SIZES = (1, 5, 9, 12, 18, 33, 72)
TEXTS = ("Typography AV ąęś Ωμέγα Привет ÀÉÎÕÜ", "Ty", "fí 😀 ט ǺǻĂă", "")
TABLES = (b"fpgm", b"prep", b"cvt ", b"maxp", b"glyf")
PILLOW = "13.0.0"
FREETYPE = "2.14.3"


def tables(data: bytes) -> dict[bytes, tuple[int, int]]:
    found = {}
    for k in range(struct.unpack_from(">H", data, 4)[0]):
        tag, _, off, length = struct.unpack_from(">4sIII", data, 12 + 16 * k)
        found[tag] = (off, length)
    return found


def glyph_programs(data: bytes, found: dict) -> list[tuple[int, int]]:
    """Where the instructions of each simple glyph with any start and how long they are."""
    loca, glyf = found[b"loca"][0], found[b"glyf"][0]
    count = struct.unpack_from(">H", data, found[b"maxp"][0] + 4)[0]
    wide = struct.unpack_from(">h", data, found[b"head"][0] + 50)[0]
    size = 4 if wide else 2
    fmt = ">I" if wide else ">H"
    offsets = [
        struct.unpack_from(fmt, data, loca + i * size)[0] * (1 if wide else 2)
        for i in range(count + 1)
    ]
    programs = []
    for a, b in zip(offsets, offsets[1:]):
        if a == b:
            continue
        at = glyf + a
        contours = struct.unpack_from(">h", data, at)[0]
        if contours < 0:
            continue
        index = at + 10 + 2 * contours
        length = struct.unpack_from(">H", data, index)[0]
        if length:
            programs.append((index + 2, length))
    return programs


def bases() -> list[tuple[str, bytes, dict, list]]:
    out = []
    for path in sorted(FONT_DIR.glob("*.ttf")):
        data = path.read_bytes()
        found = tables(data)
        out.append((path.name, data, found, glyph_programs(data, found)))
    return out


def mutants(seed: int, count: int, fonts: list) -> list[dict]:
    rng = random.Random(seed)
    out = []
    for i in range(count):
        name, _, found, programs = fonts[i % len(fonts)]
        tag = rng.choice(TABLES)
        start, length = rng.choice(programs) if tag == b"glyf" else found[tag]
        edits = []
        for _ in range(rng.choice((1, 2, 4, 8, 32, 128))):
            at = start + rng.randrange(length)
            edits.append([at, rng.choice((0, 255, 127, 128, rng.randrange(256)))])
        out.append(
            {
                "id": f"m{i:05d}_{tag.decode().strip()}_{name.removesuffix('.ttf')}",
                "base": name,
                "edits": edits,
            }
        )
    return out


def outcomes(data: bytes) -> dict:
    from PIL import ImageFont

    result = {}
    for size in SIZES:
        try:
            font = ImageFont.truetype(io.BytesIO(data), size)
        except OSError as e:
            return {"open": f"OSError: {e}"}
        row = []
        for text in TEXTS:
            try:
                row.append(list(font.getbbox(text)))
            except OSError as e:
                row.append(f"OSError: {e}")
        result[str(size)] = row
    return result


def apply(base: bytes, edits: list) -> bytes:
    data = bytearray(base)
    for at, value in edits:
        data[at] = value
    return bytes(data)


def encode(document: dict) -> bytes:
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n"
    return gzip.compress(text.encode(), compresslevel=9, mtime=0)


def build(name: str, fonts: list, record: bool, committed: dict | None) -> dict:
    seed, count = CORPORA[name]
    entries = mutants(seed, count, fonts)
    by_name = {f[0]: f[1] for f in fonts}
    if committed is not None and not record:
        for entry, old in zip(entries, committed["mutants"]):
            entry["pillow"] = old.get("pillow")
    else:
        for entry in entries:
            entry["pillow"] = outcomes(apply(by_name[entry["base"]], entry["edits"]))
    return {
        "generator": "scripts/gen_font_corpora.py",
        "corpus": name,
        "seed": seed,
        "pillow": PILLOW,
        "freetype": FREETYPE,
        "sizes": list(SIZES),
        "texts": list(TEXTS),
        "mutants": entries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument(
        "--outcomes", action="store_true", help="with --check, also Pillow's"
    )
    args = parser.parse_args(argv)
    fonts = bases()
    stale = 0
    for name in CORPORA:
        path = OUT_DIR / f"font_corpus_{name}.json.gz"
        committed = None
        if path.is_file():
            committed = json.loads(gzip.decompress(path.read_bytes()))
        if args.check:
            document = build(name, fonts, args.outcomes, committed)
            if committed is None:
                stale = 1
                print(f"missing: {path.relative_to(REPO)}", file=sys.stderr)
            elif encode(document) != encode(committed):
                stale = 1
                print(f"stale: {path.relative_to(REPO)}", file=sys.stderr)
            continue
        path.write_bytes(encode(build(name, fonts, True, committed)))
        print(f"wrote {path.relative_to(REPO)}")
    return stale


if __name__ == "__main__":
    sys.exit(main())
