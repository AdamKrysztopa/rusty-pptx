"""Opening, reading and saving are distinct outcomes in a damaged package."""

import io
import json
import os
import pathlib
import sys
from types import SimpleNamespace

import pytest

from tests import child_watch
from tests.corpus_mutation.worker import exercise
from tests.oracle.canon import compare
from tests.oracle.harness import default_python, source_hash
from tests.oracle.plugin import MANIFEST_ENV, record_artifacts

ROOT = pathlib.Path(__file__).resolve().parents[2]
MEASURED = pytest.mark.skipif(
    sys.platform not in {"darwin", "linux"},
    reason="child_watch cannot measure memory here",
)


class Saved:
    def save(self, stream):
        stream.write(b"saved")


def test_success_returns_the_saved_bytes():
    outcome, saved = exercise(lambda stream: Saved(), b"input")
    assert outcome == {"status": "ok"}
    assert saved == b"saved"


def test_a_failure_while_reading_is_its_own_phase_and_the_save_is_still_tried():
    def read(opened, seen):
        seen.append("slide 1")
        raise KeyError("slide")

    outcome, data = exercise(lambda stream: Saved(), b"input", use=read)
    assert data == b"saved"
    assert outcome == {
        "status": "raised",
        "phase": "use",
        "type": "KeyError",
        "message": "'slide'",
        "then": {"status": "ok"},
        "seen": "['slide 1']",
    }


def test_two_readings_that_differ_before_the_same_failure_are_not_the_same_result():
    def reader(name):
        def read(opened, seen):
            seen.append(name)
            raise KeyError("slide")

        return read

    first, _ = exercise(lambda stream: Saved(), b"x", use=reader("a"))
    second, _ = exercise(lambda stream: Saved(), b"x", use=reader("b"))
    assert first != second


def test_a_failing_save_after_a_failed_reading_is_kept_beside_it():
    class FailSave:
        def save(self, stream):
            raise ValueError("save failed")

    def read(opened, seen):
        raise KeyError("slide")

    outcome, data = exercise(lambda stream: FailSave(), b"input", use=read)
    assert data is None
    assert outcome["phase"] == "use"
    assert outcome["then"] == {
        "status": "raised",
        "phase": "save",
        "type": "ValueError",
        "message": "save failed",
    }


def test_the_stream_s_own_address_is_not_a_difference_but_other_text_is_kept():
    def fail(stream):
        raise ValueError(f"file {stream!r} is bad; again {stream!r}")

    first, _ = exercise(fail, b"a")
    second, _ = exercise(fail, b"a")
    assert first == second
    assert first["message"] == "file <stream> is bad; again <stream>"

    def lookup(stream):
        raise KeyError("missing object at 0x111.xml")

    assert exercise(lookup, b"a")[0]["message"] == "'missing object at 0x111.xml'"


def test_what_was_read_is_part_of_the_result():
    def read(opened, seen):
        seen.append("a")

    outcome, _ = exercise(lambda stream: Saved(), b"input", use=read)
    assert outcome == {"status": "ok", "seen": "['a']"}


def test_open_and_save_errors_have_separate_phases():
    def fail_open(stream):
        assert isinstance(stream, io.BytesIO)
        raise ValueError("open failed")

    class FailSave:
        def save(self, stream):
            raise ValueError("save failed")

    opened, data = exercise(fail_open, b"input")
    assert data is None
    assert opened == {
        "status": "raised",
        "phase": "open",
        "type": "ValueError",
        "message": "open failed",
    }
    saved, data = exercise(lambda stream: FailSave(), b"input")
    assert data is None
    assert saved == {
        "status": "raised",
        "phase": "save",
        "type": "ValueError",
        "message": "save failed",
    }


@MEASURED
@pytest.mark.parametrize("name", ["cht-charts.pptx", "shp-picture.pptx"])
def test_each_side_roundtrips_a_real_package_in_its_own_environment(tmp_path, name):
    child = ROOT / "tests/corpus_mutation/worker.py"
    deck = ROOT / "tests/corpus/upstream" / name
    for side in ("oracle", "candidate"):
        argv = [default_python(side), "-I", str(child), side, str(deck), str(tmp_path)]
        if side == "candidate":
            argv.append(source_hash())
        verdict = child_watch.run(argv, 60)
        assert verdict.kind == "ok", verdict.stderr
        progress = json.loads((tmp_path / f"progress-{side}.json").read_text())
        assert progress["active"] == "done"
        assert progress["package"] == {"status": "ok"}
        assert progress["presentation"]["status"] == "ok"
        assert progress["presentation"]["seen"]
        assert isinstance(progress["peak_rss"], int) and progress["peak_rss"] > 0
    first = json.loads((tmp_path / "progress-oracle.json").read_text())
    second = json.loads((tmp_path / "progress-candidate.json").read_text())
    assert first["presentation"] == second["presentation"]
    manifest = os.environ.get(MANIFEST_ENV)
    for level in ("package", "presentation"):
        saved = {
            side: (tmp_path / f"{level}-{side}.pptx").read_bytes()
            for side in ("oracle", "candidate")
        }
        assert not compare(saved["oracle"], saved["candidate"])
        if manifest:
            outcomes = {
                side: SimpleNamespace(artifacts={f"out/{level}.pptx": blob})
                for side, blob in saved.items()
            }
            record_artifacts(
                pathlib.Path(manifest),
                f"corpus:{name}:{level}",
                outcomes["oracle"],
                outcomes["candidate"],
            )


@MEASURED
def test_a_side_refuses_to_run_in_the_wrong_interpreter(tmp_path):
    child = ROOT / "tests/corpus_mutation/worker.py"
    deck = ROOT / "tests/corpus/upstream/minimal.pptx"
    wrong = [
        default_python("oracle"),
        "-I",
        str(child),
        "candidate",
        str(deck),
        str(tmp_path),
    ]
    verdict = child_watch.run([*wrong, source_hash()], 60)
    assert verdict.kind != "ok"
    assert "candidate" in verdict.stderr or "rusty_pptx" in verdict.stderr


def test_a_notes_slide_without_a_body_placeholder_does_not_end_the_reading():
    from pptx import Presentation

    from tests.corpus_mutation.worker import walk

    deck = ROOT / "tests" / "corpus" / "real" / "public" / "lo-basic-text.pptx"
    opened = Presentation(str(deck))
    assert any(
        s.has_notes_slide and s.notes_slide.notes_text_frame is None
        for s in opened.slides
    )
    seen = []
    walk(opened, seen)
    assert [s.name for s in opened.slides][-1] in seen
