#!/usr/bin/env python3
"""Random byte damage to every table and to the table directory of the corpus fonts,
compared with Pillow.

Each mutant is a corpus font with 1 to 128 edits inside one randomly chosen table, or,
for a share of them, 1 to 3 edits of the table directory (`directory` in the reports):
the table count, tags that repeat, offsets and lengths at the edges of the file or of
other tables, swapped records. Pillow 13.0.0 (oracle environment) and the `font_outcomes` example of rusty-pptx-core measure
the same texts at the same sizes; the outcomes are classified separately as

    phase      one opens the font and the other refuses
    verdict    one measures a text and the other raises
    type       exception types differ
    message    exception messages differ
    value      both measure and the boxes differ

Run it from the oracle interpreter after `cargo build --release -p rusty-pptx-core
--example font_outcomes`:

    .venv-oracle/bin/python scripts/font_discovery.py --seed 1 --seconds 60
    .venv-oracle/bin/python scripts/font_discovery.py --replay DIR     # re-run saved cases
"""

from __future__ import annotations

import argparse
import collections
import io
import json
import pathlib
import random
import struct
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parent.parent
FONT_DIR = REPO / "tests/corpus/fonts"
MINI_DIR = REPO / "tests/corpus/mini"
PROBE = REPO / "target/release/examples/font_outcomes"
SIZES = (1, 5, 9, 12, 18, 33, 72)
TEXTS = ("Typography AV ąęś Ωμέγα Привет ÀÉÎÕÜ", "Ty", "fí 😀 ט ǺǻĂă", "")
EDIT_COUNTS = (1, 2, 4, 8, 32, 128)
VALUES = (0, 255, 127, 128)


def directory_base(data: bytes) -> int:
    """Where the first face's table directory starts: 0, or its offset in a collection."""
    if data[:4] == b"ttcf":
        return struct.unpack_from(">I", data, 12)[0]
    return 0


def tables(data: bytes) -> dict[str, tuple[int, int]]:
    found = {}
    base = directory_base(data)
    for k in range(struct.unpack_from(">H", data, base + 4)[0]):
        tag, _, off, length = struct.unpack_from(">4sIII", data, base + 12 + 16 * k)
        found[tag.decode("latin-1")] = (off, length)
    return found


def freetype_tables(data: bytes) -> dict[bytes, int]:
    """Tag -> length of the tables FreeType's directory keeps: records inside the
    file (`hmtx` and `vmtx` clipped), the first of each tag, those not empty."""
    if len(data) < 12:
        return {}
    size = len(data)
    kept: dict[bytes, int] = {}
    base = directory_base(data)
    if base + 12 > size:
        return {}
    for k in range(struct.unpack_from(">H", data, base + 4)[0]):
        if base + 12 + 16 * k + 16 > size:
            break
        tag, _, offset, length = struct.unpack_from(">4sIII", data, base + 12 + 16 * k)
        if offset > size:
            continue
        if length > size - offset:
            if tag not in (b"hmtx", b"vmtx"):
                continue
            length = (size - offset) & ~3
        kept.setdefault(tag, length)
    return {tag: length for tag, length in kept.items() if length}


def is_cff(data: bytes) -> bool:
    base = directory_base(data)
    return data[base : base + 4] == b"OTTO"


def equivalent_to_base(base: dict, pillow: dict) -> bool:
    """The mutant measures as its undamaged base does, so it is valid input."""
    return pillow == base


def known_residual(
    kinds: set[str], data: bytes, equivalent: bool = False
) -> str | None:
    """The divergence a difference belongs to, or None. No difference is filed: DIV-050 is
    closed, the autohinter's residuals on damaged input are counted like any other, and a
    mutant whose Pillow outcome is its base's (`equivalent`) is valid input, where rusty
    must match."""
    return None


def pillow_outcome(data: bytes) -> dict:
    from PIL import ImageFont

    row: dict = {}
    for size in SIZES:
        try:
            font = ImageFont.truetype(io.BytesIO(data), size)
        except (OSError, ValueError) as e:
            if str(e) != "invalid pixel size":
                row["open"] = f"{type(e).__name__}: {e}"
                return row
            row[str(size)] = f"{type(e).__name__}: {e}"
            continue
        cells = []
        for text in TEXTS:
            try:
                cells.append(list(font.getbbox(text)))
            except (OSError, ValueError) as e:
                cells.append(f"ERR {type(e).__name__}: {e}")
        row[str(size)] = cells
    return row


def classify(pillow: dict, rusty: dict) -> set[str]:
    if "panic" in rusty:
        return {"panic"}
    if ("open" in pillow) != ("open" in rusty):
        return {"phase"}
    if "open" in pillow:
        if pillow["open"] == rusty["open"]:
            return set()
        return {"message"}
    kinds = set()
    for size in map(str, SIZES):
        if isinstance(pillow[size], str) or isinstance(rusty[size], str):
            if pillow[size] != rusty[size]:
                kinds.add(
                    "message" if type(pillow[size]) is type(rusty[size]) else "verdict"
                )
            continue
        for a, b in zip(pillow[size], rusty[size]):
            if a == b:
                continue
            if isinstance(a, str) != isinstance(b, str):
                kinds.add("verdict")
            elif not isinstance(a, str):
                kinds.add("value")
            else:
                a_type, a_msg = a.removeprefix("ERR ").split(": ", 1)
                b_type, b_msg = b.removeprefix("ERR ").split(": ", 1)
                if a_type != b_type:
                    kinds.add("type")
                if a_msg != b_msg:
                    kinds.add("message")
    return kinds


HOT_GLYPHS = 1200


def hot_range(data: bytes, found: dict, tag: str) -> tuple[int, int]:
    """Where edits to `tag` are likely to matter: the first glyphs of the font."""
    if tag == "hmtx":
        return found[tag][0], min(found[tag][1], 4 * HOT_GLYPHS)
    if tag not in ("glyf", "loca"):
        return found[tag]
    long_loca = struct.unpack_from(">h", data, found["head"][0] + 50)[0]
    size = 4 if long_loca else 2
    count = min(HOT_GLYPHS, found["loca"][1] // size - 1)
    if tag == "loca":
        return found["loca"][0], size * (count + 1)
    end = struct.unpack_from(
        ">I" if long_loca else ">H", data, found["loca"][0] + size * count
    )[0]
    return found["glyf"][0], end * (1 if long_loca else 2)


DIRECTORY_SHARE = 0.25
SPECIAL_TAGS = (
    b"head",
    b"bhed",
    b"maxp",
    b"hhea",
    b"hmtx",
    b"loca",
    b"glyf",
    b"cmap",
    b"fpgm",
    b"prep",
    b"cvt ",
    b"post",
    b"name",
    b"OS/2",
    b"kern",
    b"hdmx",
    b"gasp",
    b"vhea",
    b"vmtx",
    b"EBLC",
    b"CBLC",
    b"CBDT",
    b"bloc",
    b"sbix",
    b"sing",
    b"meta",
    b"CFF ",
    b"CFF2",
    b"MAXP",
    b"typ1",
    b"CID ",
    b"fvar",
    b"gvar",
    b"cvar",
    b"COLR",
    b"SVG ",
)
EDGES = (0, 1, 2, 4, 12, 54, 0x7FFF, 0xFFFF, 0x10000, 0x7FFFFFF0, 0xFFFFFFFF)


def directory_edits(rng: random.Random, data: bytes, found: dict) -> list:
    """Byte edits of the table directory, one to three operations."""
    base = directory_base(data)
    count = struct.unpack_from(">H", data, base + 4)[0]
    records = [
        (base + 12 + 16 * k, *struct.unpack_from(">4sIII", data, base + 12 + 16 * k))
        for k in range(count)
    ]
    size = len(data)
    edits: dict[int, int] = {}

    def put(at: int, raw: bytes) -> None:
        for i, byte in enumerate(raw):
            edits[at + i] = byte

    def record() -> tuple:
        return rng.choice(records)

    def field_value(own: int) -> int:
        other = record()
        return (
            rng.choice(
                (
                    *EDGES,
                    size - 1,
                    size,
                    size + 1,
                    own - 1,
                    own + 1,
                    other[3],
                    other[4],
                    other[3] + other[4],
                    rng.randrange(size),
                )
            )
            & 0xFFFFFFFF
        )

    for _ in range(rng.randint(1, 3)):
        kind = rng.choice(
            (
                "count",
                "duplicate",
                "offset",
                "length",
                "rename",
                "swap",
                "header",
                "bytes",
            )
        )
        at, _, _, offset, length = record()
        if kind == "count":
            value = rng.choice(
                (
                    0,
                    1,
                    count - 1,
                    count + 1,
                    count + 2,
                    0xFF,
                    0x1000,
                    0x7FFF,
                    0xFFFF,
                    rng.randrange(65536),
                )
            )
            put(4, struct.pack(">H", value & 0xFFFF))
        elif kind == "duplicate":
            other = record()
            put(at, other[1])
            if rng.random() < 0.7:
                put(at + 8, struct.pack(">I", field_value(offset)))
            if rng.random() < 0.5:
                put(at + 12, struct.pack(">I", field_value(length)))
        elif kind == "offset":
            put(at + 8, struct.pack(">I", field_value(offset)))
        elif kind == "length":
            put(at + 12, struct.pack(">I", field_value(length)))
        elif kind == "rename":
            if rng.random() < 0.3:
                put(at, rng.choice(SPECIAL_TAGS))
            elif rng.random() < 0.5:
                put(at, record()[1])
            else:
                put(at, bytes(rng.randrange(256) for _ in range(4)))
        elif kind == "swap":
            other = record()
            put(at, data[other[0] : other[0] + 16])
            put(other[0], data[at : at + 16])
        elif kind == "header":
            put(
                rng.randrange(base + 12),
                bytes([rng.choice(VALUES + (rng.randrange(256),))]),
            )
        else:
            for _ in range(rng.randint(1, 4)):
                end = base + 12 + 16 * count
                put(
                    rng.randrange(end),
                    bytes([rng.choice(VALUES + (rng.randrange(256),))]),
                )
    return [[at, value] for at, value in sorted(edits.items()) if data[at] != value]


def mutate(
    rng: random.Random, fonts: list, directory_share: float
) -> tuple[str, str, list, bytes]:
    name, data, found, damaged = rng.choice(fonts)
    if rng.random() < directory_share or not damaged:
        edits = directory_edits(rng, data, found)
        out = bytearray(data)
        for at, value in edits:
            out[at] = value
        return name, "directory", edits, bytes(out)
    tag = rng.choice(sorted(damaged))
    off, length = hot_range(data, found, tag) if rng.random() < 0.5 else found[tag]
    out = bytearray(data)
    edits = []
    for _ in range(rng.choice(EDIT_COUNTS)):
        at = off + rng.randrange(length)
        value = rng.choice(VALUES + (rng.randrange(256),))
        out[at] = value
        edits.append([at, value])
    return name, tag, edits, bytes(out)


def run_batch(cases: list[tuple[str, str, list, bytes]]) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        for i, (_, _, _, data) in enumerate(cases):
            (pathlib.Path(tmp) / f"c{i:05d}.ttf").write_bytes(data)
        done = subprocess.run(
            [str(PROBE), tmp], capture_output=True, text=True, timeout=600, check=True
        )
    rows = [json.loads(line) for line in done.stdout.splitlines()]
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--batch", type=int, default=100)
    parser.add_argument("--out", type=pathlib.Path)
    parser.add_argument(
        "--tables",
        help="comma separated table tags to damage; `directory` is the table directory",
    )
    parser.add_argument("--directory-share", type=float, default=DIRECTORY_SHARE)
    parser.add_argument(
        "--fonts", help="comma separated name prefixes of the fonts to damage"
    )
    parser.add_argument(
        "--bases",
        help="comma separated substrings of the base font file names to mutate",
    )
    args = parser.parse_args()
    rng = random.Random(args.seed)
    only = set(args.tables.split(",")) if args.tables else None
    share = 1.0 if only == {"directory"} else args.directory_share
    fonts = []
    paths = sorted(FONT_DIR.glob("*.ttf")) + sorted(MINI_DIR.glob("Mini*"))
    if args.fonts:
        prefixes = tuple(args.fonts.split(","))
        paths = [p for p in paths if p.name.startswith(prefixes)]
    wanted = args.bases.split(",") if args.bases else None
    for path in paths:
        if wanted and not any(w in path.name for w in wanted):
            continue
        data = path.read_bytes()
        found = tables(data)
        damaged = {k: v for k, v in found.items() if not only or k in only}
        fonts.append((path.name, data, found, damaged))
    base_pillow = {name: pillow_outcome(data) for name, data, _, _ in fonts}
    budget = {
        "seed": args.seed,
        "seconds": args.seconds,
        "batch": args.batch,
        "tables": args.tables,
        "fonts": args.fonts,
        "bases": args.bases,
    }
    budget_dir = args.out or pathlib.Path(tempfile.gettempdir()) / (
        f"font_discovery-seed{args.seed}"
    )
    budget_dir.mkdir(parents=True, exist_ok=True)
    (budget_dir / "budget.json").write_text(json.dumps(budget, indent=1))
    print(
        json.dumps({"budget": budget, "file": str(budget_dir / "budget.json")}),
        flush=True,
    )
    start = time.monotonic()
    totals: collections.Counter = collections.Counter()
    by_table: collections.Counter = collections.Counter()
    bad = []
    count = 0
    while time.monotonic() - start < args.seconds:
        cases = [mutate(rng, fonts, share) for _ in range(args.batch)]
        expected = [pillow_outcome(case[3]) for case in cases]
        actual = run_batch(cases)
        for (name, tag, edits, data), want, got in zip(cases, expected, actual):
            kinds = classify(want, got)
            count += 1
            equivalent = equivalent_to_base(base_pillow[name], want)
            residual = known_residual(kinds, data, equivalent)
            if residual:
                totals.update({f"known ({residual})"})
                continue
            totals.update(kinds or {"same"})
            if kinds:
                by_table[tag] += 1
                bad.append(
                    {
                        "id": f"c{count:05d}_{tag.strip()}_{name}",
                        "base": name,
                        "table": tag,
                        "edits": edits,
                        "kinds": sorted(kinds),
                        "pillow": want,
                        "rusty": {k: v for k, v in got.items() if k != "file"},
                    }
                )
    summary = {
        "seed": args.seed,
        "seconds": round(time.monotonic() - start, 1),
        "fonts": count,
        "different": len(bad),
        "kinds": dict(totals),
        "tables": dict(by_table),
    }
    if args.out:
        (args.out / "bad.json").write_text(
            json.dumps(bad, ensure_ascii=False, indent=1)
        )
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
