#!/usr/bin/env python3
"""Count the cells rusty_pptx measures exactly as Pillow does on autohinted faces (DIV-048).

    autohint_scan.py --probe PATH [--set real|system|all] [--cache DIR] [--work DIR]

A cell is one (size, text) bbox of `examples/font_outcomes` (sizes 1, 5, 9, 12, 18, 33, 72;
four texts). Build the probe with `cargo build --release -p rusty-pptx-core --example
font_outcomes`. Pillow's answers are cached by file hash in --cache, so a rerun costs only
the probe.

Sets: `real` is the 13 faces of the T22c review (ten macOS system fonts, plus Carlito,
DejaVu Sans and Noto Sans with their hinting programs stripped by fontTools); `system`
is every .ttf/.otf/.ttc/.otc/.dfont under the macOS font directories. Faces without a
residual are counted but not listed unless --all. Needs Pillow 13.0.0 and fontTools (the
stripped faces of `real`).
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import io
import json
import os
import pathlib
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from gen_font_mutants import SIZES, TEXTS, check_oracle

REAL_SYSTEM = [
    "/System/Library/Fonts/Apple Symbols.ttf",
    "~/Library/Fonts/ChakraPetch-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Chalkduster.ttf",
    "/System/Library/Fonts/Supplemental/DIN Condensed Bold.ttf",
    "/System/Library/Fonts/NewYork.ttf",
    "/System/Library/Fonts/Supplemental/NotoSansYi-Regular.ttf",
    "/System/Library/Fonts/SFNS.ttf",
    "/System/Library/Fonts/Supplemental/STIXTwoText.ttf",
    "/System/Library/Fonts/Supplemental/Trattatello.ttf",
    "/System/Library/Fonts/Supplemental/Zapfino.ttf",
]
REAL_STRIPPED = ["Carlito-Regular", "DejaVuSans", "NotoSans-Regular"]
ROOTS = ["/System/Library/Fonts", "/Library/Fonts", "~/Library/Fonts"]
EXTS = ("ttf", "otf", "ttc", "otc", "dfont")


def strip(src: pathlib.Path, dst: pathlib.Path) -> None:
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables import ttProgram

    font = TTFont(src)
    for tag in ("fpgm", "prep", "cvt ", "hdmx", "LTSH", "VDMX", "gasp"):
        if tag in font:
            del font[tag]
    maxp = font["maxp"]
    for field in (
        "maxSizeOfInstructions",
        "maxFunctionDefs",
        "maxInstructionDefs",
        "maxStorage",
        "maxTwilightPoints",
        "maxStackElements",
    ):
        setattr(maxp, field, 0)
    for glyph in font["glyf"].glyphs.values():
        glyph.expand(font["glyf"])
        if hasattr(glyph, "program"):
            glyph.program = ttProgram.Program()
            glyph.program.fromBytecode(b"")
    font.save(dst)


def gather(which: str, work: pathlib.Path) -> dict[str, str]:
    """Link name -> source path; the links are what the probe reads."""
    work.mkdir(parents=True, exist_ok=True)
    sources: dict[str, str] = {}
    if which in ("real", "all"):
        for path in REAL_SYSTEM:
            path = os.path.expanduser(path)
            if os.path.exists(path):
                sources[pathlib.Path(path).stem.replace(" ", "_") + ".ttf"] = path
        for stem in REAL_STRIPPED:
            out = work / f"unhinted-{stem}.ttf"
            if not out.exists():
                strip(REPO / "tests/corpus/fonts" / f"{stem}.ttf", out)
            sources[out.name] = str(out)
    if which in ("system", "all"):
        found: set[str] = set()
        for root in ROOTS:
            for ext in EXTS:
                for variant in (ext, ext.upper()):
                    pattern = os.path.expanduser(f"{root}/**/*.{variant}")
                    found |= set(glob.glob(pattern, recursive=True))
        for path in sorted(found):
            sources["s" + hashlib.sha1(path.encode()).hexdigest()[:10] + ".ttf"] = path
    for name, path in sources.items():
        link = work / name
        if link.is_symlink() and os.readlink(link) != path:
            link.unlink()
        if not link.exists() and not link.is_symlink():
            link.symlink_to(path)
    return sources


def pillow(data: bytes) -> dict:
    from PIL import ImageFont

    result: dict = {}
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


def oracle(path: str, cache: pathlib.Path) -> dict:
    data = pathlib.Path(path).read_bytes()
    key = cache / (hashlib.sha256(data).hexdigest() + ".json")
    if key.exists():
        return json.loads(key.read_text())
    out = pillow(data)
    key.write_text(json.dumps(out))
    return out


def norm(x):
    if isinstance(x, str):
        return x.removeprefix("ERR ")
    if isinstance(x, list):
        return [norm(v) for v in x]
    return x


def cells(p: dict, r: dict) -> tuple[int, int, str]:
    """(exact cells, cells, the largest per-coordinate difference or the kind of one)."""
    if "panic" in r:
        return 0, 1, "panic"
    if ("open" in p) != ("open" in r):
        return 0, 1, "phase"
    if "open" in p:
        same = p["open"] == norm(r["open"])
        return int(same), 1, "" if same else "open"
    exact = total = worst = 0
    other = ""
    for size in map(str, SIZES):
        for a, b in zip(p[size], norm(r[size])):
            total += 1
            if a == b:
                exact += 1
            elif isinstance(a, list) and isinstance(b, list):
                worst = max(worst, max(abs(x - y) for x, y in zip(a, b)))
            else:
                other = "verdict"
    return exact, total, other or (f"{worst}px" if worst else "")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--probe", required=True)
    ap.add_argument("--set", default="real", choices=("real", "system", "all"))
    ap.add_argument("--cache", default=str(REPO / "target" / "autohint-scan-cache"))
    ap.add_argument("--work", default=str(REPO / "target" / "autohint-scan-work"))
    ap.add_argument("--all", action="store_true", help="list faces without a residual")
    args = ap.parse_args()
    check_oracle()
    cache = pathlib.Path(args.cache)
    cache.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(args.work) / args.set
    names = gather(args.set, work)
    run = subprocess.run(
        [args.probe, str(work)], capture_output=True, text=True, check=False
    )
    rows = {}
    for line in run.stdout.splitlines():
        row = json.loads(line)
        rows[row["file"]] = row
    tot_e = tot_n = faces = faulty = 0
    for link in sorted(names, key=lambda n: names[n]):
        e, n, kind = cells(oracle(names[link], cache), rows[link])
        tot_e += e
        tot_n += n
        faces += 1
        faulty += e != n
        if e != n or args.all:
            print(f"{e:4d}/{n:<4d} {kind:8s} {names[link]}")
    print(f"faces {faces}, with a residual {faulty}, exact cells {tot_e} of {tot_n}")
    if run.returncode:
        print(f"probe exit {run.returncode}: {run.stderr[-300:]}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
