"""Workloads W0–W7 of docs/experiments.md, written once against the public API of a module root.

`prepare` and `evidence` run outside the timed region; `op` is one complete operation.
Evidence of saving workloads is computed by reopening the saved bytes, never by touching the
objects the operation used, so the harness adds no reads to the timed object graph.
"""

from __future__ import annotations

import collections
import functools
import hashlib
import importlib
import io
import os
import random
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, Callable
from uuid import uuid4

from bench import protocol

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "bench" / "fixtures"
UPSTREAM_CORPUS = REPO / "tests" / "corpus" / "upstream"
W1_IMAGE = FIXTURES / "img2.png"
MEDIA_COUNT = 6
MOVIE_BYTES = 16 << 20
MEDIA_POINTS = {"W7-media-open": MEDIA_COUNT, "W7-media-save": MEDIA_COUNT}
CATEGORIES = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class MissingApi(Exception):
    """A workload needs a public name the library under test does not provide yet."""

    def __init__(self, api: str):
        super().__init__(api)
        self.api = api


_API_PATHS = {
    "Presentation": ("", "Presentation"),
    "Pt": ("util", "Pt"),
    "Emu": ("util", "Emu"),
    "RGBColor": ("dml.color", "RGBColor"),
    "GroupShape": ("shapes.group", "GroupShape"),
    "Picture": ("shapes.picture", "Picture"),
    "CategoryChartData": ("chart.data", "CategoryChartData"),
    "XL_CHART_TYPE": ("enum.chart", "XL_CHART_TYPE"),
    "MSO_SHAPE": ("enum.shapes", "MSO_SHAPE"),
}


_NO_ATTRIBUTE = re.compile(
    r"(?:'(?P<instance>\w+)' object|type object '(?P<cls>\w+)'|module '(?P<module>[\w.]+)')"
    r" has no attribute '(?P<name>\w+)'"
)


def _library_class(root: str, name: str) -> type | None:
    for mod_name, mod in list(sys.modules.items()):
        if mod_name == root or mod_name.startswith(f"{root}."):
            cls = getattr(mod, name, None)
            if isinstance(cls, type) and cls.__module__ == mod_name:
                return cls
    return None


def missing_member(e: AttributeError, root: str) -> MissingApi | None:
    """The public name an `AttributeError` on an object of library `root` says is not ported
    yet; `None` for any other error, and always for the baseline `pptx`."""
    if root == "pptx":
        return None
    obj, name = getattr(e, "obj", None), getattr(e, "name", None)
    if obj is None or name is None:
        found = _NO_ATTRIBUTE.fullmatch(str(e))
        if not found:
            return None
        if found["module"]:
            obj = sys.modules.get(found["module"])
        else:
            obj = _library_class(root, found["instance"] or found["cls"])
        if obj is None:
            return None
        name = found["name"]
    if isinstance(obj, ModuleType):
        owner = obj.__name__
    else:
        cls = obj if isinstance(obj, type) else type(obj)
        owner = f"{cls.__module__}.{cls.__qualname__}"
    if not (owner == root or owner.startswith(f"{root}.")):
        return None
    return MissingApi(f"{owner}.{name}")


def _resolve(root: str, module: str, attr: str) -> Any:
    target = f"{root}.{module}" if module else root
    try:
        return getattr(importlib.import_module(target), attr)
    except ModuleNotFoundError as e:
        if e.name is None or not (target == e.name or target.startswith(f"{e.name}.")):
            raise
    except AttributeError:
        pass
    raise MissingApi(f"{target}.{attr}")


class Api:
    """The public names of one module root, each imported when first asked for."""

    def __init__(self, root: str):
        self._root = root

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in _API_PATHS:
            raise AttributeError(name)
        value = _resolve(self._root, *_API_PATHS[name])
        setattr(self, name, value)
        return value


@functools.cache
def _api(root: str) -> Api:
    return Api(root)


def api(m: ModuleType, *needs: str) -> Api:
    """Public names a workload uses; `needs` are resolved now, so `prepare` raises
    `MissingApi` for the first one the library lacks and no import runs while timed."""
    a = _api(m.__name__)
    for name in needs:
        getattr(a, name)
    return a


@dataclass(frozen=True)
class Workload:
    id: str
    prepare: Callable[[ModuleType, int], Any]
    op: Callable[[ModuleType, Any], Any]
    evidence: Callable[[ModuleType, Any], dict]
    outputs: Callable[[Any], dict[str, bytes]]
    needs: tuple[str, ...] = ()
    defer_evidence: bool = True


def _no_outputs(result: Any) -> dict[str, bytes]:
    return {}


def _digest(items: list[str]) -> str:
    return hashlib.sha256("\x1f".join(items).encode()).hexdigest()


def _deck(size: int) -> str:
    from bench import fixtures

    return str(fixtures.ensure(protocol.DECK_FOR_SIZE[size]))


def _walk_runs(
    group_cls: type, shapes, kinds: collections.Counter, tables: bool = True
):
    for shape in shapes:
        kinds[type(shape).__name__] += 1
        if isinstance(shape, group_cls):
            yield from _walk_runs(group_cls, shape.shapes, kinds, tables)
        elif shape.has_text_frame:
            for p in shape.text_frame.paragraphs:
                yield from p.runs
        elif tables and shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    for p in cell.text_frame.paragraphs:
                        yield from p.runs


def extract_text(
    a: SimpleNamespace, prs, tables: bool = True
) -> tuple[list[str], collections.Counter]:
    kinds: collections.Counter = collections.Counter()
    texts = [
        r.text
        for slide in prs.slides
        for r in _walk_runs(a.GroupShape, slide.shapes, kinds, tables)
    ]
    return texts, kinds


def _reopen_text_digest(m: ModuleType, data: bytes) -> dict:
    texts, kinds = extract_text(api(m), m.Presentation(io.BytesIO(data)))
    return {
        "runs": len(texts),
        "digest": _digest(texts),
        "kinds": dict(sorted(kinds.items())),
    }


def _needing(needs: tuple[str, ...], prepare: Callable[[ModuleType, int], Any]):
    def resolved(m: ModuleType, size: int) -> Any:
        api(m, *needs)
        return prepare(m, size)

    return resolved


def _w0_unused(*_: Any) -> Any:
    raise RuntimeError("W0 is timed by run.py as a whole fresh process")


def w1_op(m: ModuleType, state) -> bytes:
    a, n = state
    Pt, Emu, RGBColor = a.Pt, a.Emu, a.RGBColor
    prs = m.Presentation()
    layout = prs.slide_layouts[5]
    image = str(W1_IMAGE)
    for i in range(n):
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = f"Slide {i + 1}"
        tf = slide.shapes.add_textbox(
            Emu(457200), Emu(1371600), Emu(4114800), Emu(2286000)
        ).text_frame
        for p_i in range(5):
            p = tf.paragraphs[0] if p_i == 0 else tf.add_paragraph()
            for r_i in range(3):
                run = p.add_run()
                run.text = f"Paragraph {p_i + 1} run {r_i + 1} on slide {i + 1}"
                run.font.bold = r_i == 0
                run.font.size = Pt(12 + r_i * 2)
                run.font.color.rgb = RGBColor(0x20 * r_i, 0x40, 0x80 + p_i * 0x10)
        table = slide.shapes.add_table(
            10, 6, Emu(4800600), Emu(1371600), Emu(3886200), Emu(3200400)
        ).table
        for r in range(10):
            for c in range(6):
                table.cell(r, c).text = (
                    f"R{r}C{c}" if r == 0 else str(i * 60 + r * 6 + c)
                )
        slide.shapes.add_picture(image, Emu(457200), Emu(4800600))
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def w1_evidence(m: ModuleType, data: bytes) -> dict:
    prs = m.Presentation(io.BytesIO(data))
    cells = runs = pictures = 0
    images = set()
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_table:
                cells += sum(len(row.cells) for row in shape.table.rows)
            elif shape.has_text_frame:
                runs += sum(len(p.runs) for p in shape.text_frame.paragraphs)
            elif isinstance(shape, api(m).Picture):
                pictures += 1
                images.add(shape.image.sha1)
    return {
        "slides": len(prs.slides),
        "cells": cells,
        "runs": runs,
        "pictures": pictures,
        "distinct images": len(images),
    }


def w2_op(m: ModuleType, state) -> tuple[list[str], dict]:
    a, path = state
    return extract_text(a, m.Presentation(path))


def w2_lite_op(m: ModuleType, state) -> tuple[list[str], dict]:
    a, path = state
    return extract_text(a, m.Presentation(path), tables=False)


def w2_evidence(m: ModuleType, result) -> dict:
    texts, kinds = result
    return {
        "runs": len(texts),
        "digest": _digest(texts),
        "kinds": dict(sorted(kinds.items())),
    }


def w3_op(m: ModuleType, state) -> tuple[bytes, int]:
    a, path = state
    RGBColor = a.RGBColor
    prs = m.Presentation(path)
    kinds: collections.Counter = collections.Counter()
    changed = 0
    for slide in prs.slides:
        for run in _walk_runs(a.GroupShape, slide.shapes, kinds):
            run.font.color.rgb = RGBColor(0x1F, 0x6F, 0x3F)
            run.text = run.text + " ✓"
            changed += 1
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue(), changed


def w3_evidence(m: ModuleType, result) -> dict:
    data, changed = result
    return {"changed runs": changed, **_reopen_text_digest(m, data)}


def w4_op(m: ModuleType, state) -> bytes:
    a, n = state
    Emu = a.Emu
    prs = m.Presentation()
    layout = prs.slide_layouts[6]
    for i in range(n):
        slide = prs.slides.add_slide(layout)
        for k, (kind, x) in enumerate(
            (
                (a.XL_CHART_TYPE.COLUMN_CLUSTERED, 457200),
                (a.XL_CHART_TYPE.LINE_MARKERS, 4572000),
            )
        ):
            cd = a.CategoryChartData()
            cd.categories = CATEGORIES
            for s in range(4):
                cd.add_series(
                    f"Series {s + 1}",
                    [
                        round((i + 1) * (s + 1) * (c + 1) * 0.75 + k, 2)
                        for c in range(12)
                    ],
                )
            slide.shapes.add_chart(
                kind, Emu(x), Emu(1371600), Emu(4114800), Emu(3429000), cd
            )
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def w4_evidence(m: ModuleType, data: bytes) -> dict:
    prs = m.Presentation(io.BytesIO(data))
    charts = series = points = 0
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_chart:
                charts += 1
                for plot in shape.chart.plots:
                    for s in plot.series:
                        series += 1
                        points += len(s.values)
    return {
        "slides": len(prs.slides),
        "charts": charts,
        "series": series,
        "points": points,
    }


def w5_prepare(m: ModuleType, size: int) -> tuple[SimpleNamespace, list[Path]]:
    paths = sorted(
        p for p in UPSTREAM_CORPUS.iterdir() if p.suffix in (".pptx", ".pptm")
    )
    if len(paths) != size:
        raise RuntimeError(f"expected {size} upstream decks, found {len(paths)}")
    return api(m), paths


def w5_op(m: ModuleType, state) -> list[tuple[str, bytes | str]]:
    _, paths = state
    out = []
    for p in paths:
        try:
            prs = m.Presentation(str(p))
            buf = io.BytesIO()
            prs.save(buf)
            out.append((p.name, buf.getvalue()))
        except Exception as e:  # noqa: BLE001 - the outcome class is the evidence
            out.append((p.name, f"{type(e).__name__}"))
    return out


def w5_evidence(m: ModuleType, result) -> dict:
    return {name: (v if isinstance(v, str) else "saved") for name, v in result}


def w5_outputs(result) -> dict[str, bytes]:
    return {name: v for name, v in result if isinstance(v, bytes)}


def _autoshape(m: ModuleType):
    MSO_SHAPE, Emu = api(m).MSO_SHAPE, api(m).Emu
    prs = m.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shape = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Emu(1234567), Emu(765432), Emu(2000000), Emu(1000000)
    )
    return prs, shape


def w6r_plain_prepare(m: ModuleType, n: int):
    prs, shape = _autoshape(m)
    return prs, shape, n


def w6r_inherited_prepare(m: ModuleType, n: int):
    prs = m.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    return prs, slide.shapes.title, n


def w6r_op(m: ModuleType, state) -> tuple[int, str, int]:
    _, shape, n = state
    total = 0
    v = None
    for _ in range(n):
        v = shape.left
        total += v
    return total, type(v).__name__, n


def w6r_evidence(m: ModuleType, result) -> dict:
    total, kind, n = result
    return {"checksum": total, "type": kind, "count": n}


def w6w_op(m: ModuleType, state) -> tuple[list[str], int, Any]:
    _, shape, n = state
    samples = []
    for i in range(n):
        shape.name = "even" if i % 2 == 0 else "odd"
        if i % 10_000 == 0:
            samples.append(shape.name)
    return samples, n, shape


def w6w_evidence(m: ModuleType, result) -> dict:
    samples, n, shape = result
    return {"samples": samples, "count": n, "final": shape.name}


def w7_op(m: ModuleType, state) -> int:
    return len(m.Presentation(state[1]).slides)


def w7_open_op(m: ModuleType, state) -> str:
    return type(m.Presentation(state[1])).__name__


def build_media_deck(path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    from bench.fixtures import _frozen_zip_clock

    prs = Presentation()
    for seed in range(MEDIA_COUNT):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        movie = io.BytesIO(random.Random(seed).randbytes(MOVIE_BYTES))
        slide.shapes.add_movie(movie, 0, 0, Inches(1), Inches(1))
    with _frozen_zip_clock():
        prs.save(str(path))


def media_prepare(m: ModuleType, size: int) -> tuple[str, str]:
    if size != MEDIA_COUNT:
        raise ValueError(f"the media diagnostic uses exactly {MEDIA_COUNT} movies")
    target = Path(os.environ["RUSTY_PPTX_BENCH_MEDIA_OUTPUT"])
    dst = target.with_name(f"{target.stem}-{uuid4().hex}{target.suffix}")
    return os.environ["RUSTY_PPTX_BENCH_MEDIA_DECK"], str(dst)


def media_open(m: ModuleType, state):
    return m.Presentation(state[0])


def media_save(m: ModuleType, state) -> str:
    src, dst = state
    m.Presentation(src).save(dst)
    return dst


@functools.lru_cache(maxsize=1)
def _media_expected(path: str) -> dict[str, str]:
    from zipfile import ZipFile

    expected = {}
    with ZipFile(path) as src:
        for info in src.infolist():
            if info.filename.startswith("ppt/media/") and info.file_size == MOVIE_BYTES:
                digest = hashlib.sha256()
                with src.open(info) as movie:
                    for chunk in iter(lambda: movie.read(1 << 20), b""):
                        digest.update(chunk)
                expected[info.filename] = digest.hexdigest()
    return expected


def media_evidence(m: ModuleType, prs) -> dict:
    expected = _media_expected(os.environ["RUSTY_PPTX_BENCH_MEDIA_DECK"])
    movies = {
        part.partname.membername: hashlib.sha256(part.blob).hexdigest()
        for part in prs.part.package.iter_parts()
        if part.partname.membername in expected
    }
    if len(expected) != MEDIA_COUNT or movies != expected:
        raise ValueError("the loaded movies differ from the media fixture")
    return {"movies": movies}


def media_save_evidence(m: ModuleType, path: str) -> dict:
    return media_evidence(m, m.Presentation(path))


def _size_prepare(m: ModuleType, size: int) -> tuple[SimpleNamespace, int]:
    return api(m), size


def _deck_prepare(m: ModuleType, size: int) -> tuple[SimpleNamespace, str]:
    return api(m), _deck(size)


def _bytes_output(result) -> dict[str, bytes]:
    return {"out.pptx": result}


def _declare(
    wid: str,
    needs: tuple[str, ...],
    prepare: Callable[[ModuleType, int], Any],
    op: Callable[[ModuleType, Any], Any],
    evidence: Callable[[ModuleType, Any], dict],
    outputs: Callable[[Any], dict[str, bytes]],
    *,
    defer_evidence: bool = True,
) -> Workload:
    return Workload(
        wid, _needing(needs, prepare), op, evidence, outputs, needs, defer_evidence
    )


_PRS = ("Presentation",)

WORKLOADS: dict[str, Workload] = {
    w.id: w
    for w in (
        Workload("W0", _w0_unused, _w0_unused, lambda m, r: {}, _no_outputs),
        _declare(
            "W1",
            (*_PRS, "Pt", "Emu", "RGBColor", "Picture"),
            _size_prepare,
            w1_op,
            w1_evidence,
            _bytes_output,
        ),
        _declare(
            "W2",
            (*_PRS, "GroupShape"),
            _deck_prepare,
            w2_op,
            w2_evidence,
            _no_outputs,
        ),
        _declare(
            "W2-lite",
            (*_PRS, "GroupShape"),
            _deck_prepare,
            w2_lite_op,
            w2_evidence,
            _no_outputs,
        ),
        _declare(
            "W3",
            (*_PRS, "RGBColor", "GroupShape"),
            _deck_prepare,
            w3_op,
            w3_evidence,
            lambda r: {"out.pptx": r[0]},
        ),
        _declare(
            "W4",
            (*_PRS, "Emu", "XL_CHART_TYPE", "CategoryChartData"),
            _size_prepare,
            w4_op,
            w4_evidence,
            _bytes_output,
        ),
        _declare("W5", _PRS, w5_prepare, w5_op, w5_evidence, w5_outputs),
        _declare(
            "W6r-plain",
            (*_PRS, "MSO_SHAPE", "Emu"),
            w6r_plain_prepare,
            w6r_op,
            w6r_evidence,
            _no_outputs,
        ),
        _declare(
            "W6r-inherited",
            _PRS,
            w6r_inherited_prepare,
            w6r_op,
            w6r_evidence,
            _no_outputs,
        ),
        _declare(
            "W6w",
            (*_PRS, "MSO_SHAPE", "Emu"),
            w6r_plain_prepare,
            w6w_op,
            w6w_evidence,
            _no_outputs,
            defer_evidence=False,
        ),
        _declare(
            "W7", _PRS, _deck_prepare, w7_op, lambda m, r: {"slides": r}, _no_outputs
        ),
        _declare(
            "W7-open",
            _PRS,
            _deck_prepare,
            w7_open_op,
            lambda m, r: {"type": r},
            _no_outputs,
        ),
        _declare(
            "W7-media-open",
            _PRS,
            media_prepare,
            media_open,
            media_evidence,
            _no_outputs,
            defer_evidence=False,
        ),
        _declare(
            "W7-media-save",
            _PRS,
            media_prepare,
            media_save,
            media_save_evidence,
            lambda path: {"out.pptx": Path(path).read_bytes()},
        ),
    )
}


def __getattr__(name: str):
    """FW1–FW5, run by `bench.fp14_run`. Imported on demand: W0–W7 workers never load them."""
    if name == "FAST_WORKLOADS":
        from bench.fp14_jobs import FAST_WORKLOADS

        return FAST_WORKLOADS
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
