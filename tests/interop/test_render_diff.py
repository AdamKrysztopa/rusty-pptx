"""Both sides' saves of at least ten decks render alike through LibreOffice and poppler."""

from __future__ import annotations

import json

import pytest

from tests.interop import artifacts, render
from tests.interop.manifest import REPORT_DIR
from tests.interop.real import rewrite

MIN_DECKS = 10

pytestmark = pytest.mark.validity


@pytest.fixture(scope="module")
def decks(corpus_runs, tmp_path_factory):
    """{name: (oracle deck, candidate deck)}: the corpus saves, the W1/W3/W4 outputs and the
    holdout themes' decks."""
    found = {}
    for deck_id, levels in corpus_runs.items():
        run = levels["presentation"]
        found[f"corpus/{deck_id}"] = (run.oracle_save, run.candidate_save)
    root = tmp_path_factory.mktemp("render-sources")
    for candidate, oracle, _ in artifacts.workload_pairs(root):
        found[f"workload/{oracle.stem.split('-')[0]}"] = (oracle, candidate)
    runs = artifacts.holdout_runs(root / "holdout")
    for stem in artifacts.THEMES:
        oracle, candidate = runs[stem]
        names = {p.name: p for p in oracle.outputs if p.suffix in artifacts.PACKAGES}
        for path in candidate.outputs:
            if path.name in names:
                found[f"holdout/{stem}/{path.name}"] = (names[path.name], path)
    return found


@pytest.fixture(scope="module")
def results(decks, tmp_path_factory):
    root = tmp_path_factory.mktemp("renders")
    found = {}
    for index, (name, (oracle, candidate)) in enumerate(decks.items()):
        pages = [
            render.render(deck, root / f"{index:03d}-{side}")
            for side, deck in (("oracle", oracle), ("candidate", candidate))
        ]
        shares, problems = render.compare(*pages)
        found[name] = {"pages": len(pages[0]), "shares": shares, "problems": problems}
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "render-diff.json").write_text(
        json.dumps(
            {
                "tools": render.tool_versions(),
                "dpi": render.DPI,
                "channel_tolerance": render.CHANNEL_TOLERANCE,
                "max_differing_share": render.MAX_DIFFERING_SHARE,
                "decks": found,
            },
            indent=1,
        )
        + "\n",
        "utf-8",
    )
    return found


def test_enough_decks_are_rendered(results):
    assert len(results) >= MIN_DECKS
    assert all(entry["pages"] >= 1 for entry in results.values())


def test_every_deck_renders_alike_on_both_sides(results):
    failed = {n: e["problems"] for n, e in results.items() if e["problems"]}
    assert not failed, failed


def test_the_threshold_sees_a_visible_change(corpus_runs, tmp_path):
    save = corpus_runs["lo-basic-text"]["presentation"].oracle_save.read_bytes()

    def retext(name, data):
        if name == "ppt/slides/slide1.xml":
            assert data.count(b"<a:t>") >= 1
            return data.replace(b"<a:t>", b"<a:t>MMMM ", 1)
        return data

    changed = tmp_path / "changed.pptx"
    changed.write_bytes(rewrite(save, retext))
    same = tmp_path / "same.pptx"
    same.write_bytes(save)
    before = render.render(same, tmp_path / "a")
    after = render.render(changed, tmp_path / "b")
    shares, problems = render.compare(before, after)
    assert problems and max(shares) > render.MAX_DIFFERING_SHARE
    assert render.compare(before, render.render(same, tmp_path / "c"))[1] == []
