#!/usr/bin/env python3
"""Record Pillow's outcomes on damaged fonts.

Each mutant is a public corpus font plus byte edits, so no damaged font file is
committed. This script fills in, for every mutant, size and text, what Pillow 13.0.0
BASIC `getbbox` returns or raises, with a fresh `ImageFont.truetype` per size. A size
that a face with bitmap strikes refuses ("invalid pixel size") is recorded as that size's
message; any other failure to open is the outcome of the whole font.

- tests/corpus/font_mutants_expected.json: damaged hinting bytecode (fpgm, prep, cvt,
  maxp, glyph programs), which rusty_pptx matches. `ft_long_32` keeps the outcome
  expected where FreeType's `FT_Long` has 32 bits (DIV-041).
- tests/corpus/font_tables_expected.json: damaged head, hhea, loca, glyf and cmap
  tables, one line per mutant, which rusty_pptx matches.
- tests/corpus/font_tables_pending.json: damaged tables whose divergence is still open,
  one line per mutant, each pinned to its divergence entry with the `rusty` outcome.

The script leaves `rusty` and `ft_long_32` untouched.

    gen_font_mutants.py                        rewrite the Pillow outcomes
    gen_font_mutants.py --check                fail if they are stale
    gen_font_mutants.py --seed FILE            start the bytecode file from a JSON list
    gen_font_mutants.py --seed-pending FILE    start the pending file from a JSON list
    gen_font_mutants.py --seed-tables FILE     start the tables file from a JSON list
    gen_font_mutants.py --live-ft-long-output FILE   record the current platform's Pillow oracle
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
FONT_DIR = REPO / "tests/corpus/fonts"
MINI_DIR = REPO / "tests/corpus/mini"
OUT = REPO / "tests/corpus/font_mutants_expected.json"
TABLES = REPO / "tests/corpus/font_tables_expected.json"
PENDING = REPO / "tests/corpus/font_tables_pending.json"
KEPT = ("rusty", "ft_long_32")
SIZES = (1, 5, 9, 12, 18, 33, 72)
TEXTS = ("Typography AV ąęś Ωμέγα Привет ÀÉÎÕÜ", "Ty", "fí 😀 ט ǺǻĂă", "")
PILLOW = "13.0.0"
FREETYPE = "2.14.3"


def mutated(mutant: dict) -> bytes:
    base = FONT_DIR / mutant["base"]
    if not base.exists():
        base = MINI_DIR / mutant["base"]
    data = bytearray(base.read_bytes())
    for offset, value in mutant["edits"]:
        data[offset] = value
    return bytes(data)


def outcomes(data: bytes, *, basic: bool = False) -> dict:
    from PIL import ImageFont

    result = {}
    layout = ImageFont.Layout.BASIC if basic else None
    for size in SIZES:
        try:
            font = ImageFont.truetype(io.BytesIO(data), size, layout_engine=layout)
        except OSError as e:
            if str(e) != "invalid pixel size":
                return {"open": f"OSError: {e}"}
            result[str(size)] = f"OSError: {e}"
            continue
        row = []
        for text in TEXTS:
            try:
                row.append(list(font.getbbox(text)))
            except OSError as e:
                row.append(f"OSError: {e}")
        result[str(size)] = row
    return result


def check_oracle(*, basic: bool = False) -> None:
    import PIL
    from PIL import features

    if PIL.__version__ != PILLOW or features.version("freetype2") != FREETYPE:
        raise SystemExit(f"needs Pillow {PILLOW} with FreeType {FREETYPE}")
    if not basic and features.check("raqm"):
        raise SystemExit(
            "libraqm is available; the expected data must use the BASIC layout"
        )


def entries(mutants: list[dict]) -> list[dict]:
    out = []
    for mutant in mutants:
        entry = {
            k: mutant[k] for k in ("id", "base", "edits", "divergence") if k in mutant
        }
        entry["pillow"] = outcomes(mutated(mutant))
        for key in KEPT:
            if mutant.get(key) is not None:
                entry[key] = mutant[key]
        out.append(entry)
    return out


def live_ft_long_outcomes(mutants: list[dict]) -> dict:
    return {
        mutant["id"]: outcomes(mutated(mutant), basic=True)
        for mutant in mutants
        if "ft_long_32" in mutant
    }


def build(mutants: list[dict]) -> dict:
    return {
        "generator": "scripts/gen_font_mutants.py",
        "pillow": PILLOW,
        "freetype": FREETYPE,
        "sizes": list(SIZES),
        "texts": list(TEXTS),
        "mutants": entries(mutants),
    }


def encode(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def encode_pending(data: dict) -> str:
    head = {k: v for k, v in data.items() if k != "mutants"}
    lines = [json.dumps(m, ensure_ascii=False) for m in data["mutants"]]
    body = ",\n".join(lines)
    return (
        json.dumps(head, ensure_ascii=False)[:-1] + ', "mutants": [\n' + body + "\n]}\n"
    )


def load(seed: pathlib.Path | None, path: pathlib.Path) -> list[dict]:
    source = seed if seed else path
    loaded = json.loads(source.read_text("utf-8"))
    return loaded if isinstance(loaded, list) else loaded["mutants"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--seed", type=pathlib.Path)
    parser.add_argument("--seed-pending", type=pathlib.Path)
    parser.add_argument("--seed-tables", type=pathlib.Path)
    parser.add_argument("--live-ft-long-output", type=pathlib.Path)
    args = parser.parse_args(argv)
    if args.live_ft_long_output is not None:
        if args.check or args.seed or args.seed_pending or args.seed_tables:
            parser.error("--live-ft-long-output needs the committed font mutant inputs")
        check_oracle(basic=True)
        live = live_ft_long_outcomes(load(None, OUT))
        if not live:
            parser.error("no platform-sensitive font mutants to measure")
        args.live_ft_long_output.write_text(encode(live), "utf-8")
        return 0
    check_oracle()
    texts = {
        OUT: encode(build(load(args.seed, OUT))),
        TABLES: encode_pending(build(load(args.seed_tables, TABLES))),
        PENDING: encode_pending(build(load(args.seed_pending, PENDING))),
    }
    stale = 0
    for path, text in texts.items():
        if args.check:
            if not path.is_file() or path.read_text("utf-8") != text:
                print(f"stale: {path.relative_to(REPO)}", file=sys.stderr)
                stale = 1
            continue
        path.write_text(text, "utf-8")
        print(f"wrote {path.relative_to(REPO)}")
    return stale


if __name__ == "__main__":
    sys.exit(main())
