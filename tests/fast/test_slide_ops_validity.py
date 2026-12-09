"""Every deck the slide operations write passes the XML, Open XML SDK and LibreOffice checks, and
LibreOffice prints as many pages as the slides taken from the inputs show."""

from __future__ import annotations

import json
import os
import pathlib
import random
import subprocess
import sys

import pytest
from rusty_pptx import fast

from bench import fast_slide_ops as bench
from tests.fast import slide_support as ss
from tests.fast import support

SEED = 20261207
CHECKERS = ("xml", "sdk", "libreoffice")
VALIDATOR = support.REPO / "scripts" / "validate_artifacts.py"
MERGES = {
    "base-other": ("base", "other"),
    "base-theme": ("base", "theme"),
    "base-geometry": ("base", "geometry"),
    "base-moved": ("base", "moved"),
    "base-twice": ("base", "base"),
    "three": ("other", "theme", "geometry"),
    "all": ("base", "other", "theme", "geometry", "moved"),
}


# LibreOffice prints nothing for a deck whose every slide is hidden, whoever wrote it.
ALL_HIDDEN = "split-hidden/slide-0003.pptx"
NOT_PRINTED = (
    ["no pdf produced (exit 0)"],  # LibreOffice 24.2
    ["no pdf produced (exit 1)"],
)
HIDDEN_CONTROL = """
import sys
from pptx import Presentation
prs = Presentation()
prs.slides.add_slide(prs.slide_layouts[6])._element.set("show", "0")
prs.save(sys.argv[1])
"""


def shown(path) -> list[bool]:
    """Whether each slide of an input is visible."""
    package = ss.Pkg(path)
    return [
        package.xml(slide).get("show") not in ("0", "false")
        for slide in package.slides()
    ]


def pages(flags) -> int:
    return max(sum(flags), 1)


def hide(src, dst, slide: int):
    members = ss.read_members(src)
    name = f"ppt/slides/slide{slide}.xml"
    assert members[name].count(b"<p:sld ") == 1
    members[name] = members[name].replace(b"<p:sld ", b'<p:sld show="0" ')
    ss.rewrite_members(src, dst, members)
    return dst


def operation_outputs(decks, work: pathlib.Path) -> dict[str, int]:
    """Write every kind of output; return its name under `work` and the pages it must print."""
    flags = {name: shown(path) for name, path in decks.items()}
    expected: dict[str, int] = {}

    def select(label, name, picks):
        fast.select_slides(decks[name], work / f"{label}.pptx", picks)
        expected[f"{label}.pptx"] = pages(flags[name][i] for i in picks)

    for name in ("base", "other", "theme", "geometry", "moved", "wide"):
        select(f"select-{name}-all", name, range(len(flags[name])))
    select("select-reordered", "base", [6, 0, 2])
    select("select-chart", "base", [3])
    select("select-dropped-links", "base", [1])
    select("select-notes-and-jump", "base", [2, 4])
    select("select-empty", "base", [])
    select("select-hidden", "hidden", [0, 2, 3])
    assert expected["select-hidden.pptx"] == 2

    rng = random.Random(SEED)
    for at in range(6):
        picks = rng.sample(range(7), rng.randint(2, 7))
        select(f"select-seed{at}", "base", picks)
        inner = rng.sample(range(len(picks)), rng.randint(1, len(picks)))
        composed = f"composed-seed{at}.pptx"
        fast.select_slides(work / f"select-seed{at}.pptx", work / composed, inner)
        expected[composed] = pages(flags["base"][picks[i]] for i in inner)

    for name in ("base", "other", "hidden"):
        fast.split(decks[name], work / f"split-{name}")
        for at, flag in enumerate(flags[name], 1):
            expected[f"split-{name}/slide-{at:04d}.pptx"] = pages([flag])

    for label, names in MERGES.items():
        fast.merge([decks[n] for n in names], work / f"merge-{label}.pptx")
        expected[f"merge-{label}.pptx"] = pages(f for n in names for f in flags[n])
    return expected


def benchmark_outputs(work: pathlib.Path, scratch: pathlib.Path) -> dict[str, tuple]:
    """The preflight outputs of the benchmark's full workloads: name under `work`, pages, and
    the input whose own SDK issues the output may repeat."""
    expected = {}
    for name, spec in bench.SPECS["full"].items():
        (scratch / name).mkdir()
        (work / name).mkdir()
        inputs = bench.workload_inputs(spec, scratch / name)
        bench.preflight(spec | {"inputs": [str(p) for p in inputs]}, work / name)
        flags = [shown(p) for p in inputs]
        if spec["op"] == "select":
            made = {"preflight.pptx": pages(flags[0][i] for i in spec["indices"])}
        elif spec["op"] == "split":
            made = {
                f"preflight/slide-{at:04d}.pptx": pages([flag])
                for at, flag in enumerate(flags[0], 1)
            }
        else:
            made = {"preflight.pptx": pages(f for deck in flags for f in deck)}
        for relative, count in made.items():
            expected[f"{name}/{relative}"] = (count, inputs[0])
    assert len(expected) == 302
    return expected


@pytest.mark.validity
def test_slide_operation_outputs_pass_every_validator(tmp_path_factory):
    sources = tmp_path_factory.mktemp("validity-decks")
    decks = ss.build_decks(sources, sdk_clean=True)
    decks["hidden"] = hide(decks["base"], sources / "hidden.pptx", 3)
    work = tmp_path_factory.mktemp("validity-out")
    expected = {
        relative: (count, None)
        for relative, count in operation_outputs(decks, work).items()
    }
    expected |= benchmark_outputs(work, tmp_path_factory.mktemp("validity-bench"))
    assert sorted(p.relative_to(work).as_posix() for p in work.rglob("*.pptx")) == (
        sorted(expected)
    )
    control = sources / "only-hidden.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", "-c", HIDDEN_CONTROL, str(control)], check=True
    )
    assert expected[ALL_HIDDEN] == (1, None)
    expected[ALL_HIDDEN] = (1, control)

    # the inputs as controls, then the outputs
    lines = {str(path): (pages(shown(path)), None) for path in decks.values()}
    lines |= {str(work / name): found for name, found in expected.items()}
    scratch = tmp_path_factory.mktemp("validity-run")
    manifest = scratch / "manifest.txt"
    manifest.write_text(
        "".join(
            f"{path}\t{oracle or ''}\tpages={count}\n"
            for path, (count, oracle) in lines.items()
        ),
        encoding="utf-8",
    )
    report = scratch / "report.json"
    jobs = min(int(os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS", "4")), 4)
    done = subprocess.run(
        [
            sys.executable,
            str(VALIDATOR),
            str(manifest),
            "--min-count",
            str(len(lines)),
            "--jobs",
            str(jobs),
            "--match-oracle",
            "--report",
            str(report),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=3000,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    checked = ", ".join(f"{kind} {len(lines)}" for kind in CHECKERS)
    assert f"{len(lines)} artifact(s) listed; checked: {checked}" in done.stdout

    found = json.loads(report.read_text("utf-8"))
    assert sorted(found) == sorted(lines)
    for path, record in found.items():
        for kind in CHECKERS:
            assert record[kind] is not None, f"{kind} did not check {path}"
        assert record["xml"] == [], path
        assert record["sdk"]["new"] == [], path
        assert record["tolerated"]["xml"] == [], path
        hidden = path == str(work / ALL_HIDDEN)
        assert record["tolerated"]["libreoffice"] in (NOT_PRINTED if hidden else ([],))
        assert record["libreoffice"]["pages"] == (None if hidden else lines[path][0]), (
            path
        )
