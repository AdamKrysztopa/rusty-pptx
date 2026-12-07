"""One side of one damaged package: open and save it at two levels, in this interpreter.

    python -I worker.py SIDE INPUT OUTDIR [SOURCE_HASH]

SIDE is `oracle` (python-pptx, in the oracle environment) or `candidate` (rusty_pptx, in the
candidate environment); neither interpreter can import the other library, and the candidate's
has no lxml to borrow an error text from. The `package` level opens and saves the OPC package;
the `presentation` level opens the same bytes as a presentation, reads slides, shapes, text,
tables, groups, notes, charts and pictures, and saves. Progress, readings and peak memory are
written as they happen, so a crash or a hang leaves its position behind.
"""

from __future__ import annotations

import hashlib
import importlib
import io
import json
import pathlib
import resource
import sys

LEVELS = ("package", "presentation")
LIBRARIES = {"oracle": "pptx", "candidate": "rusty_pptx"}
OTHER = {"oracle": "rusty_pptx", "candidate": "pptx"}
VERSION = "1.0.2"


def outcome(fn, *args):
    """('ok', value) or ('raised', class name, str), as tests/opc/opcsupport.py takes it; this
    interpreter has no pytest, which that module imports."""
    try:
        return ("ok", fn(*args))
    except Exception as exc:  # noqa: BLE001 - the failure itself is the result
        return ("raised", type(exc).__name__, str(exc))


def exercise(opener, data: bytes, phase=lambda value: None, use=None):
    """(result, saved bytes or None). `use(opened, seen)` reads the opened object, appending
    what it finds to `seen`; the save is attempted whether or not the reading raised."""
    stream = io.BytesIO(data)
    phase("open")
    opened = outcome(opener, stream)
    if opened[0] == "raised":
        return _raised("open", opened, stream), None
    package = opened[1]
    seen = []
    failure = None
    if use is not None:
        phase("use")
        used = outcome(use, package, seen)
        if used[0] == "raised":
            failure = _raised("use", used, stream)
    target = io.BytesIO()
    phase("save")
    saved = outcome(package.save, target)
    blob = None
    if saved[0] == "raised":
        later = _raised("save", saved, stream)
        if failure is None:
            failure = later
        else:
            failure["then"] = later
    else:
        blob = target.getvalue()
        if failure is not None:
            failure["then"] = {"status": "ok"}
    result = failure or {"status": "ok"}
    if use is not None:
        result["seen"] = repr(seen)
    return result, blob


def _raised(phase, result, stream):
    """The stream's own address in a message is a different number on every run, not behaviour;
    nothing else in a message is touched."""
    message = result[2].replace(repr(stream), "<stream>")
    return {"status": "raised", "phase": phase, "type": result[1], "message": message}


def walk(prs, seen):
    """What a reader of the deck touches: slides, shapes (groups to their members), text,
    tables, notes, charts and pictures. Each finding is appended before the next is read."""

    def shapes(items):
        for shape in items:
            seen.append((str(shape.shape_type), shape.name, shape.left, shape.top))
            if shape.has_text_frame:
                seen.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    seen.append([cell.text for cell in row.cells])
            if getattr(shape, "has_chart", False) and shape.has_chart:
                chart = shape.chart
                seen.append(
                    (
                        str(chart.chart_type),
                        [list(plot.categories) for plot in chart.plots],
                        [list(series.values) for series in chart.series],
                    )
                )
            if shape.shape_type is not None and str(shape.shape_type).startswith(
                "PICTURE"
            ):
                image = shape.image
                seen.append((image.content_type, hashlib.sha1(image.blob).hexdigest()))
            if hasattr(shape, "shapes") and str(shape.shape_type).startswith("GROUP"):
                shapes(shape.shapes)

    for slide in prs.slides:
        seen.append(slide.name)
        shapes(slide.shapes)
        if slide.has_notes_slide:
            frame = slide.notes_slide.notes_text_frame
            seen.append(None if frame is None else frame.text)


def check_side(side: str, expect_hash: str | None) -> None:
    """Refuse to run in an interpreter that is not the side it says it is."""
    try:
        importlib.import_module(OTHER[side])
    except ImportError:
        pass
    else:
        raise SystemExit(f"the {side} interpreter can import {OTHER[side]}")
    library = importlib.import_module(LIBRARIES[side])
    if "site-packages" not in pathlib.Path(library.__file__).parts:
        raise SystemExit(f"{LIBRARIES[side]} is not installed: {library.__file__}")
    if side == "oracle" and library.__version__ != VERSION:
        raise SystemExit(f"wrong python-pptx: {library.__version__}")
    if side == "candidate":
        native = importlib.import_module("rusty_pptx._native")
        if native.__source_hash__ != expect_hash:
            raise SystemExit("the candidate wheel does not match the checkout")
        try:
            importlib.import_module("lxml")
        except ImportError:
            pass
        else:
            raise SystemExit("the candidate interpreter can import lxml")


def peak_bytes() -> int:
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024


def main(side: str, path: pathlib.Path, output: pathlib.Path, expect_hash=None) -> None:
    data = path.read_bytes()
    progress = {"active": "setup"}

    def write():
        temporary = output / f"progress-{side}.tmp"
        temporary.write_text(json.dumps(progress), encoding="utf-8")
        temporary.replace(output / f"progress-{side}.json")

    write()
    check_side(side, expect_hash)
    library = importlib.import_module(LIBRARIES[side])
    for level in LEVELS:
        if level == "package":
            opener = importlib.import_module(f"{LIBRARIES[side]}.package").Package.open
            use = None
        else:
            opener = library.Presentation
            use = walk
        progress["active"] = level
        write()
        result, saved = exercise(
            opener,
            data,
            lambda phase: progress.update(phase=phase) or write(),
            use,
        )
        progress[level] = result
        if saved is not None:
            (output / f"{level}-{side}.pptx").write_bytes(saved)
        write()
    progress["peak_rss"] = peak_bytes()
    progress["active"] = "done"
    write()


if __name__ == "__main__":
    main(
        sys.argv[1],
        pathlib.Path(sys.argv[2]),
        pathlib.Path(sys.argv[3]),
        *sys.argv[4:5],
    )
