"""Benchmark decks, built once by python-pptx 1.0.2 and pinned by hash in bench/protocol.py.

uv run python -m bench.fixtures            # build or verify every committed deck
uv run python -m bench.fixtures deck5000   # build an on-demand deck
uv run python -m bench.fixtures --print-hashes deck10 deck300
"""

from __future__ import annotations

import argparse
import hashlib
import io
import random
import sys
import tempfile
import time
import types
import zipfile
from contextlib import contextmanager
from pathlib import Path

from bench import protocol

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
IMAGES = ("img1.png", "img2.png", "img3.png")
WORDS = [
    "alpha",
    "beta",
    "gamma",
    "delta",
    "revenue",
    "forecast",
    "quarter",
    "region",
    "north",
    "south",
    "east",
    "west",
    "growth",
    "margin",
    "pipeline",
    "customer",
    "churn",
    "retention",
    "cohort",
    "baseline",
    "target",
    "actual",
    "variance",
    "budget",
    "headcount",
    "roadmap",
    "milestone",
    "launch",
    "risk",
    "owner",
    "status",
    "green",
    "amber",
    "red",
    "café",
    "naïve",
    "Zürich",
    "São",
    "Paulo",
    "Kraków",
    "Ørsted",
    "déjà",
    "vu",
    "résumé",
]
FIXED_ZIP_TIME = time.struct_time((2026, 11, 19, 0, 0, 0, 3, 323, 0))


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_digest(data: bytes) -> str:
    """Hash of member names, order and uncompressed bytes; independent of the deflate build."""
    h = hashlib.sha256()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            h.update(info.filename.encode() + b"\0")
            h.update(hashlib.sha256(z.read(info)).digest())
    return h.hexdigest()


@contextmanager
def _frozen_zip_clock():
    fake = types.SimpleNamespace(time=lambda: 0.0, localtime=lambda *_: FIXED_ZIP_TIME)
    real = zipfile.time
    zipfile.time = fake
    try:
        yield
    finally:
        zipfile.time = real


def _sentence(rng: random.Random, lo: int, hi: int) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(rng.randint(lo, hi)))


def _style_run(run, rng: random.Random, pptx) -> None:
    from pptx.dml.color import RGBColor
    from pptx.util import Pt

    k = rng.randrange(6)
    if k == 0:
        run.font.bold = True
    elif k == 1:
        run.font.italic = True
    elif k == 2:
        run.font.size = Pt(rng.choice((12, 14, 18, 20)))
    elif k == 3:
        run.font.color.rgb = RGBColor(
            rng.randrange(256), rng.randrange(256), rng.randrange(256)
        )


def _fill_text_frame(tf, rng: random.Random, pptx, paragraphs: tuple[int, int]) -> None:
    n = rng.randint(*paragraphs)
    for i in range(n):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.level = rng.randrange(3) if i else 0
        for _ in range(rng.randint(1, 4)):
            r = p.add_run()
            r.text = " " if rng.random() < 0.03 else _sentence(rng, 1, 6) + " "
            _style_run(r, rng, pptx)


def _add_group(shapes, rng: random.Random, pptx, depth: int) -> None:
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu

    grp = shapes.add_group_shape()
    for _ in range(rng.randint(2, 4)):
        x, y = (
            Emu(rng.randrange(0, 6_000_000)),
            Emu(rng.randrange(1_500_000, 5_000_000)),
        )
        shp = grp.shapes.add_shape(
            rng.choice(
                (MSO_SHAPE.RECTANGLE, MSO_SHAPE.ROUNDED_RECTANGLE, MSO_SHAPE.OVAL)
            ),
            x,
            y,
            Emu(1_200_000),
            Emu(600_000),
        )
        _fill_text_frame(shp.text_frame, rng, pptx, (1, 2))
    if depth < 2 and rng.random() < 0.6:
        _add_group(grp.shapes, rng, pptx, depth + 1)
    else:
        tb = grp.shapes.add_textbox(
            Emu(500_000), Emu(5_500_000), Emu(3_000_000), Emu(500_000)
        )
        _fill_text_frame(tb.text_frame, rng, pptx, (1, 2))


def _add_table(shapes, rng: random.Random, pptx) -> None:
    from pptx.util import Emu

    rows, cols = rng.randint(3, 8), rng.randint(3, 6)
    gf = shapes.add_table(
        rows, cols, Emu(500_000), Emu(1_600_000), Emu(8_000_000), Emu(rows * 370_000)
    )
    for r in range(rows):
        for c in range(cols):
            tf = gf.table.cell(r, c).text_frame
            if r == 0:
                tf.text = _sentence(rng, 1, 2)
            elif rng.random() < 0.15:
                _fill_text_frame(tf, rng, pptx, (1, 2))
            else:
                tf.text = f"{rng.randrange(-5000, 50000):,}"


def build_deck(slides: int, seed: int) -> bytes:
    import pptx
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu

    rng = random.Random(seed)
    prs = pptx.Presentation()
    layouts = prs.slide_layouts
    for i in range(slides):
        layout = layouts[(0, 1, 1, 3, 5, 6, 1)[i % 7]]
        slide = prs.slides.add_slide(layout)
        if slide.shapes.title is not None:
            slide.shapes.title.text = f"{i + 1}. {_sentence(rng, 2, 5).title()}"
        for ph in slide.placeholders:
            if ph.placeholder_format.idx > 0 and ph.has_text_frame:
                _fill_text_frame(ph.text_frame, rng, pptx, (2, 6))
        if rng.random() < 0.4:
            _add_group(slide.shapes, rng, pptx, 0)
        if rng.random() < 0.3:
            _add_table(slide.shapes, rng, pptx)
        if rng.random() < 0.25:
            slide.shapes.add_picture(
                str(FIXTURE_DIR / rng.choice(IMAGES)),
                Emu(rng.randrange(0, 7_000_000)),
                Emu(rng.randrange(1_000_000, 5_000_000)),
            )
        if rng.random() < 0.5:
            shp = slide.shapes.add_shape(
                MSO_SHAPE.CHEVRON,
                Emu(7_000_000),
                Emu(6_000_000),
                Emu(1_500_000),
                Emu(500_000),
            )
            shp.text_frame.text = _sentence(rng, 1, 3)
        if rng.random() < 0.1:
            slide.notes_slide.notes_text_frame.text = _sentence(rng, 5, 15)
    out = io.BytesIO()
    with _frozen_zip_clock():
        prs.save(out)
    return out.getvalue()


def path(name: str) -> Path:
    return FIXTURE_DIR / f"{name}.pptx"


def ensure(name: str) -> Path:
    """Return the fixture path, building it if absent; any hash mismatch is fatal."""
    spec = protocol.FIXTURES[name]
    p = path(name)
    if p.exists():
        data = p.read_bytes()
    else:
        data = build_deck(spec.slides, spec.seed)
    if not spec.content_sha256:
        raise SystemExit(f"{name}: no content hash pinned in bench/protocol.py")
    got = content_digest(data)
    if got != spec.content_sha256:
        raise SystemExit(
            f"{name}: content digest {got} != pinned {spec.content_sha256}"
        )
    if spec.file_sha256 and sha256(data) != spec.file_sha256 and spec.committed:
        raise SystemExit(
            f"{name}: file sha256 {sha256(data)} != pinned {spec.file_sha256}"
        )
    if not p.exists():
        with tempfile.TemporaryDirectory(dir=p.parent) as tmp:
            pending = Path(tmp) / p.name
            pending.write_bytes(data)
            pending.replace(p)
    return p


def identity(name: str) -> dict:
    data = ensure(name).read_bytes()
    return {
        "fixture": name,
        "bytes": len(data),
        "file_sha256": sha256(data),
        "content_sha256": content_digest(data),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--print-hashes", action="store_true")
    args = ap.parse_args(argv)
    names = args.names or [n for n, s in protocol.FIXTURES.items() if s.committed]
    for name in names:
        if args.print_hashes:
            spec = protocol.FIXTURES[name]
            data = build_deck(spec.slides, spec.seed)
            print(
                name, len(data), "file", sha256(data), "content", content_digest(data)
            )
        else:
            p = ensure(name)
            print(name, p.stat().st_size, sha256(p.read_bytes()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
