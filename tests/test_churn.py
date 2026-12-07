"""Add/delete churn: with the presentation open, the candidate keeps no object python-pptx frees,
its memory has stopped rising over the last third of the run, and both its sampled high-water and
the kernel's peak footprint, through save and reopen, are at or below python-pptx's measured in the
same run. Peak RSS is printed and not judged: it counts mapped library pages, and one `save` raises
the candidate's by 3 MB with no deletion while its peak footprint stays below python-pptx's.
Chart-shape churn also compares the final cycle's footprint and malloc bytes in use.
Empty slides, slides with a textbox, shapes on a slide that stays and attributes set and deleted
on it are judged separately, and so is each other kind of part that is added and dropped
(churn_child.py): slides with notes, a chart, a picture, a film, and slides of a subclass;
a picture or chart dropped from a slide that stays; another presentation's slide related and
dropped; parts made and never related, and ones added to a deleted slide; and slides read from a
file, deleted one by one.

Not part of a lane run: collected only while `RUSTY_PPTX_CHURN_CYCLES` is set (tests/lanes.py),
at most 100000; deck construction remains capped at 10000 slides.

    RUSTY_PPTX_CHURN_CYCLES=10000 uv run python scripts/test.py standard tests/test_churn.py -rA

Each library runs in its own child under the lane's memory ceiling and a wall-clock limit.
"""

from __future__ import annotations

import json
import os
import pathlib

import pytest

from tests import child_watch
from tests.churn_child import KINDS, LOADED_MAX_CYCLES, MOST_CYCLES
from tests.oracle import harness

CHILD = pathlib.Path(__file__).resolve().with_name("churn_child.py")
CYCLES = int(os.environ.get("RUSTY_PPTX_CHURN_CYCLES") or 10_000)
SAMPLES = 100
FLAT = 2 * 2**20
"""Bytes the last third may rise by: allocator noise, under 0.7 KiB per cycle at 10k."""
NOISE = 4 * 2**20
"""Between two runs of one library; the candidate against python-pptx gets none."""
LIBRARIES = {"oracle": "pptx", "candidate": "rusty_pptx"}
PLANT_CYCLES = 3000
LOADED_CYCLES = min(CYCLES, LOADED_MAX_CYCLES)
"""Slides in the deck the `loaded` row reads, one deleted a cycle."""


def churn(side: str, cycles: int, *extra: str, source_hash: str | None = None) -> dict:
    assert 1 <= cycles <= MOST_CYCLES, f"{cycles} cycles: at most {MOST_CYCLES}"
    every = max(cycles // SAMPLES, 1)
    argv = [harness.default_python(side), "-I", str(CHILD), LIBRARIES[side]]
    env = os.environ.copy()
    env.pop("RUSTY_PPTX_CHURN_SOURCE_HASH", None)
    if source_hash is not None:
        env["RUSTY_PPTX_CHURN_SOURCE_HASH"] = source_hash
    verdict = child_watch.run(
        [*argv, str(cycles), str(every), *extra],
        min(1800.0, max(600.0, cycles * 0.05)),
        env=env,
    )
    assert verdict.kind == "ok", f"{side}: {verdict.kind}\n{verdict.stderr[-3000:]}"
    report = json.loads(verdict.stdout.splitlines()[-1])
    assert report["samples"][-1][0] == cycles, f"{side}: missing cycle {cycles}"
    report["seconds"] = round(verdict.seconds, 1)
    return report


def high_water(report: dict) -> int:
    return max(held for _, held in report["samples"] + report.get("after", []))


def last_third(report: dict) -> list:
    return report["samples"][len(report["samples"]) * 2 // 3 :]


def late_rise(report: dict) -> float:
    """The least-squares line through the last third of the samples, over that third."""
    tail = last_third(report)
    mean_x = sum(x for x, _ in tail) / len(tail)
    mean_y = sum(y for _, y in tail) / len(tail)
    spread = sum((x - mean_x) ** 2 for x, _ in tail)
    slope = sum((x - mean_x) * (y - mean_y) for x, y in tail) / spread
    return slope * (tail[-1][0] - tail[0][0])


def late_rate(report: dict) -> float:
    """`late_rise` in bytes per cycle."""
    tail = last_third(report)
    return late_rise(report) / (tail[-1][0] - tail[0][0])


def summary(report: dict) -> str:
    return (
        f"{report['library']}: high-water {high_water(report) / 1e6:.1f} MB, peak "
        f"{report['peak'] / 1e6:.1f} MB (RSS {report['peak_rss'] / 1e6:.1f}), last third rose "
        f"{late_rise(report) / 1e6:+.2f} MB ({late_rate(report):.0f} B/cycle), live "
        f"{report['live']}, {report['seconds']} s"
    )


def judge(reference: dict, subject: dict, noise: int = 0) -> dict:
    """What `subject` does worse than `reference`, one entry per independent failure. A
    footprint the platform does not give (it reads 0) is a failure of its own, not a pass."""
    found = {}
    unread = [
        f"{report['library']}: {name}"
        for report in (reference, subject)
        for name, held in (
            (
                "footprint",
                min(held for _, held in report["samples"] + report.get("after", [])),
            ),
            ("peak", report["peak"]),
        )
        if not held
    ]
    if unread:
        found["unmeasured"] = unread
    extra = {
        name: count - reference["live"][name]
        for name, count in subject["live"].items()
        if count > reference["live"][name]
    }
    if extra:
        found["retained"] = extra
    if late_rise(subject) > FLAT:
        found["grows"] = round(late_rate(subject))
    higher = {
        name: (measure(subject), measure(reference))
        for name, measure in (
            ("high_water", high_water),
            ("peak", lambda r: r["peak"]),
        )
        if measure(subject) > measure(reference) + noise
    }
    if higher:
        found["higher"] = higher
    return found


class Findings(AssertionError):
    """The candidate's memory findings, and nothing else."""


@pytest.mark.parametrize(
    "plant, found",
    [
        ("retain-part", {"retained"}),
        ("bloat", {"higher"}),
        ("leak", {"grows", "higher"}),
    ],
)
def test_a_planted_fault_gets_its_own_verdict(plant, found):
    """On python-pptx, which frees deleted slides: the same run with the fault planted."""
    clean = churn("oracle", PLANT_CYCLES, "slides-full")
    planted = churn("oracle", PLANT_CYCLES, "slides-full", plant)
    shown = f"{summary(clean)}\n{summary(planted)}"
    assert judge(clean, clean) == {}, shown
    assert set(judge(clean, planted, NOISE)) == found, shown


@pytest.mark.parametrize("cycles", [0, MOST_CYCLES + 1])
def test_the_child_refuses_a_count_outside_the_limit(cycles):
    argv = [harness.default_python("oracle"), "-I", str(CHILD), "pptx"]
    verdict = child_watch.run([*argv, str(cycles), "1"], 60)
    assert (verdict.kind, verdict.code) == ("error", 2), verdict.stderr[-1000:]


def test_long_churn_is_allowed():
    from tests import churn_child

    assert churn_child.MOST_CYCLES == 100_000


def test_large_decks_are_not_built(monkeypatch):
    from tests import churn_child

    monkeypatch.setattr(
        churn_child,
        "build_deck",
        lambda *args: pytest.fail("materialized a large deck"),
    )
    assert (
        churn_child.main(["child", "pptx", "100000", "0", "build-deck", "deck=x"]) == 2
    )


@pytest.fixture(scope="module")
def heavy_deck(tmp_path_factory) -> pathlib.Path:
    """Built by python-pptx in a process of its own, so neither measured child has used the
    memory the building takes."""
    path = tmp_path_factory.mktemp("churn") / "heavy.pptx"
    argv = [harness.default_python("oracle"), "-I", str(CHILD), "pptx"]
    argv += [str(LOADED_CYCLES + 1), "0", "build-deck", f"deck={path}"]
    verdict = child_watch.run(argv, 600)
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return path


@pytest.mark.parametrize("kind", KINDS)
def test_churn_stays_at_or_below_upstream(kind, request):
    cycles, more = CYCLES, []
    if kind == "loaded":
        cycles = LOADED_CYCLES
        more = [f"deck={request.getfixturevalue('heavy_deck')}"]
    oracle = churn("oracle", cycles, kind, *more)
    candidate = churn("candidate", cycles, kind, *more)
    shown = f"{kind}, {cycles} cycles\n{summary(oracle)}\n{summary(candidate)}"
    for key in ("slides", "shapes", "parts"):
        assert candidate[key] == oracle[key], key
    assert len(candidate["samples"]) == len(oracle["samples"]) >= 30
    assert late_rise(oracle) <= FLAT, shown
    found = judge(oracle, candidate)
    if kind == "chart-shape":
        final = (candidate["samples"][-1][1], oracle["samples"][-1][1])
        shown += f"\nfinal footprint: {final[0]} against {final[1]}"
        if final[0] > final[1]:
            found["final footprint"] = final
    if kind in {"loaded", "chart-shape"}:
        used = (candidate["in_use"], oracle["in_use"])
        shown += f"\nin use after: {used[0]} against {used[1]}"
        if not all(used):
            found.setdefault("unmeasured", []).append("malloc bytes in use")
        elif used[0] > used[1]:
            found["in_use"] = used
    print(shown)
    if found:
        raise Findings(f"{found}\n{shown}")
