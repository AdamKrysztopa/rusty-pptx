"""Standard-lane checks of the helpers the validity-lane interop tests stand on."""

from __future__ import annotations

import io
import pathlib
import zipfile

import pytest
from PIL import Image

from tests.interop import manifest, render
from tests.interop.real import PLANTED, plant, rewrite

DECK = pathlib.Path(__file__).resolve().parents[1] / "corpus/real/public"


def png(path, colour, size=(20, 10)):
    Image.new("RGB", size, colour).save(path)
    return path


def test_identical_pages_do_not_differ(tmp_path):
    page = png(tmp_path / "a.png", (200, 100, 50))
    assert render.differing_share(page, png(tmp_path / "b.png", (200, 100, 50))) == 0


def test_a_difference_within_the_channel_tolerance_is_not_counted(tmp_path):
    a = png(tmp_path / "a.png", (200, 100, 50))
    near = (200 + render.CHANNEL_TOLERANCE, 100, 50)
    assert render.differing_share(a, png(tmp_path / "b.png", near)) == 0


def test_a_difference_past_the_tolerance_in_any_channel_is_counted(tmp_path):
    a = png(tmp_path / "a.png", (200, 100, 50))
    for channel in range(3):
        colour = [200, 100, 50]
        colour[channel] += render.CHANNEL_TOLERANCE + 1
        assert render.differing_share(a, png(tmp_path / "b.png", tuple(colour))) == 1


def test_the_share_is_of_the_pixels_that_differ(tmp_path):
    a = Image.new("RGB", (10, 10), "white")
    b = a.copy()
    for x in range(5):
        b.putpixel((x, 0), (0, 0, 0))
    a.save(tmp_path / "a.png")
    b.save(tmp_path / "b.png")
    assert render.differing_share(tmp_path / "a.png", tmp_path / "b.png") == 0.05


def test_pages_of_another_size_always_differ(tmp_path):
    a = png(tmp_path / "a.png", "white", (10, 10))
    b = png(tmp_path / "b.png", "white", (10, 11))
    assert render.differing_share(a, b) == 1.0


def test_another_page_count_is_a_problem_whatever_the_pages_hold(tmp_path):
    page = png(tmp_path / "a.png", "white")
    shares, problems = render.compare([page], [page, page])
    assert shares == [] and "1 page(s)" in problems[0]


def test_a_page_over_the_limit_is_named(tmp_path):
    page = png(tmp_path / "a.png", "white")
    other = png(tmp_path / "b.png", "black")
    _, problems = render.compare([page, page], [page, other])
    assert len(problems) == 1 and problems[0].startswith("page 2:")


def test_pair_line_carries_the_page_count_only_when_given():
    assert manifest.pair_line("c", "o", None) == "c\to\n"
    assert manifest.pair_line("c", "o", 3) == "c\to\tpages=3\n"


def test_nothing_is_listed_without_the_environment_manifest(tmp_path, monkeypatch):
    monkeypatch.delenv(manifest.ENV, raising=False)
    deck = DECK / "lo-basic-text.pptx"
    assert manifest.append_to_environment("g", [(deck, deck, 2)]) == 0


def test_pairs_are_copied_beside_the_environment_manifest(tmp_path, monkeypatch):
    target = tmp_path / "artifacts.txt"
    target.write_text("")
    monkeypatch.setenv(manifest.ENV, str(target))
    one, two = DECK / "lo-basic-text.pptx", DECK / "lo-tables.pptx"
    assert manifest.append_to_environment("g", [(one, two, 2), (two, one, None)]) == 2
    lines = [line.split("\t") for line in target.read_text().splitlines()]
    assert [len(line) for line in lines] == [3, 2]
    assert lines[0][2] == "pages=2"
    for name in lines[0][:2] + lines[1]:
        path = pathlib.Path(name)
        assert path.is_file() and target.parent in path.parents
    assert pathlib.Path(lines[0][0]).read_bytes() == one.read_bytes()
    assert pathlib.Path(lines[0][1]).read_bytes() == two.read_bytes()


@pytest.mark.parametrize("kind", PLANTED)
def test_a_planted_difference_changes_exactly_one_member(kind):
    data = (DECK / "lo-media-images.pptx").read_bytes()
    planted = plant(data, kind)
    assert planted != data
    with zipfile.ZipFile(DECK / "lo-media-images.pptx") as a:
        before = {i.filename: a.read(i) for i in a.infolist()}
    with zipfile.ZipFile(io.BytesIO(planted)) as b:
        after = {i.filename: b.read(i) for i in b.infolist()}
    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
    assert len(changed) == 1


def test_planting_where_there_is_no_member_to_change_is_refused():
    bare = rewrite((DECK / "lo-basic-text.pptx").read_bytes(), lambda n, d: d)
    with pytest.raises(LookupError):
        plant(
            rewrite(bare, lambda n, d: None if n.startswith("ppt/media/") else d),
            "payload",
        )
    with pytest.raises(ValueError):
        plant(bare, "no such kind")


def test_equal_save_outcomes_must_all_be_clean():
    from tests.interop import artifacts

    clean = {"opened+saved equal": 70, "same exception": 50}
    artifacts.require_clean_outcomes({"cases": 60, "outcomes": clean})
    for bad in (
        "different saved package",
        "different reading",
        "different exception",
        "candidate crash/hang/memory",
    ):
        with pytest.raises(AssertionError, match=bad):
            artifacts.require_clean_outcomes(
                {"cases": 60, "outcomes": {**clean, "same exception": 49, bad: 1}}
            )


def test_every_equal_save_case_is_accounted_for():
    from tests.interop import artifacts

    with pytest.raises(AssertionError, match="119"):
        artifacts.require_clean_outcomes(
            {"cases": 60, "outcomes": {"opened+saved equal": 119}}
        )


def test_strict_differences_names_the_pair_that_differs(tmp_path):
    from tests.interop import artifacts

    deck = DECK / "lo-media-images.pptx"
    changed = tmp_path / "changed.pptx"
    changed.write_bytes(plant(deck.read_bytes(), "payload"))
    assert artifacts.strict_differences([(deck, deck, None)]) == {}
    found = artifacts.strict_differences([(deck, deck, None), (changed, deck, None)])
    assert list(found) == [changed.name]


def test_rendering_that_yields_no_page_is_an_error(tmp_path, monkeypatch):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")
    monkeypatch.setattr(render.va, "convert_pdf", lambda *a: (pdf, []))
    monkeypatch.setattr(render.subprocess, "run", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="no page"):
        render.render(DECK / "lo-tables.pptx", tmp_path / "r")


def test_two_empty_renders_are_a_problem_not_a_match():
    _, problems = render.compare([], [])
    assert problems and "no page" in problems[0]
