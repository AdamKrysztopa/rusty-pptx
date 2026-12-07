"""Fixtures shared by the FAST tests."""

from __future__ import annotations

import subprocess

import pytest
from rusty_pptx import fast

from tests.fast import noncanonical, support
from tests.fast.native_walk import deck_with_changed_text

MAKE = support.REPO / "tests" / "fast" / "make_fixtures.py"


@pytest.fixture(scope="session")
def generated(tmp_path_factory):
    path = tmp_path_factory.mktemp("fast") / "generated.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE), "generated", str(path)], check=True
    )
    return path


MAKE_EXPORTS = support.REPO / "tests" / "fast" / "make_export_deck.py"


@pytest.fixture(scope="session")
def exports_deck(tmp_path_factory):
    path = tmp_path_factory.mktemp("fast-exports") / "exports.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE_EXPORTS), str(path)], check=True
    )
    return path


@pytest.fixture(scope="session")
def reordered_deck(tmp_path_factory):
    path = tmp_path_factory.mktemp("fast-reordered") / "reordered.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE_EXPORTS), "--reordered", str(path)],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def edge_deck(tmp_path_factory):
    """`edge_deck(name)`: the small deck `make_export_deck.py --edge name` writes."""
    made = {}

    def make(name):
        if name not in made:
            path = tmp_path_factory.mktemp(f"fast-edge-{name}") / f"{name}.pptx"
            subprocess.run(
                [
                    support.oracle_python(),
                    "-I",
                    str(MAKE_EXPORTS),
                    "--edge",
                    name,
                    str(path),
                ],
                check=True,
            )
            made[name] = path
        return made[name]

    return make


def build(tmp_path_factory, target):
    path = tmp_path_factory.mktemp("fast") / f"{target}.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE), target, str(path)], check=True
    )
    return path


@pytest.fixture(scope="session")
def fp7_charts(tmp_path_factory):
    return build(tmp_path_factory, "fp7_charts")


@pytest.fixture(scope="session")
def fp7_fonts(tmp_path_factory):
    return build(tmp_path_factory, "fp7_fonts")


@pytest.fixture(scope="session")
def fp7_charts_renamed(fp7_charts, tmp_path_factory):
    target = tmp_path_factory.mktemp("fast") / "charts-custom-name.pptx"
    return noncanonical.deck_with_a_custom_slide_name(fp7_charts, target)


@pytest.fixture(scope="session")
def fp7_fonts_renamed(fp7_fonts, tmp_path_factory):
    target = tmp_path_factory.mktemp("fast") / "fonts-custom-name.pptx"
    return noncanonical.deck_with_a_custom_slide_name(fp7_fonts, target)


@pytest.fixture(scope="session")
def fp6_deck(tmp_path_factory):
    """The deck `make_fp6_deck.py` builds: media, fonts, notes, links, a relocated core
    properties part and a thumbnail."""
    path = tmp_path_factory.mktemp("fast-fp6") / "fp6.pptx"
    subprocess.run(
        [
            support.oracle_python(),
            "-I",
            str(support.REPO / "tests" / "fast" / "make_fp6_deck.py"),
            str(path),
        ],
        check=True,
    )
    return path


MAKE_SEARCH = support.REPO / "tests" / "fast" / "make_search_deck.py"


@pytest.fixture(scope="session")
def search_deck(tmp_path_factory):
    path = tmp_path_factory.mktemp("fast-search") / "search.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE_SEARCH), str(path)], check=True
    )
    return path


@pytest.fixture(scope="session")
def reordered_search_deck(tmp_path_factory):
    path = tmp_path_factory.mktemp("fast-search-reordered") / "reordered.pptx"
    subprocess.run(
        [support.oracle_python(), "-I", str(MAKE_SEARCH), "--reordered", str(path)],
        check=True,
    )
    return path


@pytest.fixture(scope="session")
def corpus_roots(
    generated, exports_deck, reordered_deck, fp6_deck, search_deck, tmp_path_factory
):
    """Top-level native objects reaching every FAST class."""
    tmp = tmp_path_factory.mktemp("corpus")
    roots = [fast.parse(path) for path in [*support.inputs(), generated, exports_deck]]
    for path in (support.CHARTS, generated, exports_deck):
        roots += list(fast.chart_data(path))
    roots += list(fast.extract_text(exports_deck, notes=True))
    changed = deck_with_changed_text(exports_deck, tmp)
    roots.append(fast.diff(exports_deck, reordered_deck))
    roots.append(fast.diff(exports_deck, changed))
    roots.append(fast.diff(exports_deck, changed, by="index"))
    roots.append(fast.inventory(fp6_deck))
    (tmp / "media").mkdir()
    roots += list(fast.extract_media(fp6_deck, tmp / "media"))
    roots += fast.search([search_deck], "café")
    roots.append(fast.replace_text(search_deck, tmp / "replaced.pptx", {"café": "bar"}))
    roots.append(
        fast.fill_template(search_deck, tmp / "filled.pptx", {}, missing="keep")
    )
    selected = fast.select_slides(exports_deck, tmp / "selected.pptx", [0])
    roots.append(selected)
    roots.append(fast.split(exports_deck, tmp / "split"))
    roots.append(fast.merge([exports_deck, exports_deck], tmp / "merged.pptx"))
    return roots
