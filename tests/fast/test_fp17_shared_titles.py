"""A chart part that many frames name keeps one title, in Rust and in Python: memory does not
grow with title length times frame count."""

from __future__ import annotations

import json
import sys

import pytest

from tests import child_watch
from tests.fast import support

FRAMES, TITLE = 41, 512 << 10
FEW_MIB = 8 << 20
"""One copy of the title costs under 3 MiB, 41 copies over 20 MiB."""

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the probe reads the peak size through `resource`"
)


@pytest.fixture(scope="module")
def decks(tmp_path_factory):
    out = tmp_path_factory.mktemp("shared")
    script = support.REPO / "tests" / "fast" / "make_shared_title_deck.py"
    verdict = child_watch.run(
        [support.oracle_python(), "-I", str(script), str(out)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return out


def probe(mode, path):
    script = support.REPO / "tests" / "fast" / "shared_title_probe.py"
    verdict = child_watch.run(
        [sys.executable, "-I", str(script), mode, str(path)], support.ORACLE_TIMEOUT
    )
    assert verdict.kind == "ok", verdict.stderr[-2000:]
    return json.loads(verdict.stdout)


@pytest.mark.parametrize("mode", ["parse", "chart_data"])
@pytest.mark.parametrize("name", ["slide", "slides"])
def test_a_shared_title_is_held_once(decks, name, mode):
    titled = probe(mode, decks / f"{name}.pptx")
    plain = probe(mode, decks / f"{name}_plain.pptx")
    assert (titled["frames"], titled["length"]) == (FRAMES, FRAMES * TITLE)
    assert (plain["frames"], plain["length"]) == (FRAMES, 0)
    added = titled["grown"] - plain["grown"]
    assert added < FEW_MIB, f"the title added {added / 2**20:.1f} MiB"
    assert titled["objects"] == 1


@pytest.mark.parametrize("name", ["slide", "slides"])
def test_a_shared_label_format_is_held_once(decks, name):
    labelled = probe("labels", decks / f"{name}_labels.pptx")
    plain = probe("labels", decks / f"{name}_plain.pptx")
    assert (labelled["frames"], labelled["length"]) == (FRAMES, FRAMES * TITLE)
    added = labelled["grown"] - plain["grown"]
    assert added < FEW_MIB, f"the format added {added / 2**20:.1f} MiB"
    assert labelled["objects"] == 1
