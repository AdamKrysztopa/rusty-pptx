import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import analyze, protocol, run, workloads


@pytest.fixture
def partial(monkeypatch):
    """A module root with `Presentation` and `util` only, as a half-ported library looks."""
    root = types.ModuleType("halfpptx")
    root.__path__ = []
    root.Presentation = lambda *a, **k: None
    util = types.ModuleType("halfpptx.util")
    util.Pt = util.Emu = lambda v: v
    root.util = util
    monkeypatch.setitem(sys.modules, "halfpptx", root)
    monkeypatch.setitem(sys.modules, "halfpptx.util", util)
    workloads._api.cache_clear()
    yield root
    workloads._api.cache_clear()


def test_api_resolves_the_requested_names_only(partial):
    a = workloads.api(partial, "Pt", "Emu")
    assert a.Pt is partial.util.Pt


def test_api_names_the_missing_public_name(partial):
    with pytest.raises(workloads.MissingApi) as e:
        workloads.api(partial, "Pt", "GroupShape")
    assert e.value.api == "halfpptx.shapes.group.GroupShape"


def test_a_bug_inside_an_existing_module_is_not_a_missing_api(partial, monkeypatch):
    broken = types.ModuleType("halfpptx.dml")
    broken.__path__ = []
    monkeypatch.setitem(sys.modules, "halfpptx.dml", broken)
    monkeypatch.setattr(
        workloads.importlib,
        "import_module",
        lambda name: (_ for _ in ()).throw(ModuleNotFoundError("no lxml", name="lxml")),
    )
    with pytest.raises(ModuleNotFoundError, match="lxml"):
        workloads.api(partial, "RGBColor")


@pytest.mark.parametrize(
    "wid, name",
    [
        ("W6r-plain", "halfpptx.enum.shapes.MSO_SHAPE"),
        ("W6w", "halfpptx.enum.shapes.MSO_SHAPE"),
    ],
)
def test_prepare_of_a_workload_needing_a_missing_name_raises_it(partial, wid, name):
    with pytest.raises(workloads.MissingApi) as e:
        workloads.WORKLOADS[wid].prepare(partial, 1)
    assert e.value.api == name


def test_prepare_of_a_workload_needing_nothing_missing_runs(partial):
    partial.Presentation = lambda: types.SimpleNamespace(
        slides=types.SimpleNamespace(
            add_slide=lambda layout: types.SimpleNamespace(
                shapes=types.SimpleNamespace(title=object())
            )
        ),
        slide_layouts=[None] * 7,
    )
    *_, n = workloads.WORKLOADS["W6r-inherited"].prepare(partial, 3)
    assert n == 3


def test_every_declared_need_resolves_on_the_oracle():
    import pptx

    for wl in workloads.WORKLOADS.values():
        workloads.api(pptx, *wl.needs)


def test_workload_needs_cover_what_each_operation_reads():
    expected = {
        "W1": {"Presentation", "Pt", "Emu", "RGBColor", "Picture"},
        "W2": {"Presentation", "GroupShape"},
        "W2-lite": {"Presentation", "GroupShape"},
        "W3": {"Presentation", "RGBColor", "GroupShape"},
        "W4": {"Presentation", "Emu", "XL_CHART_TYPE", "CategoryChartData"},
        "W5": {"Presentation"},
        "W6r-plain": {"Presentation", "MSO_SHAPE", "Emu"},
        "W6r-inherited": {"Presentation"},
        "W6w": {"Presentation", "MSO_SHAPE", "Emu"},
        "W7": {"Presentation"},
        "W7-open": {"Presentation"},
        "W7-media-open": {"Presentation"},
        "W7-media-save": {"Presentation"},
    }
    got = {w: set(wl.needs) for w, wl in workloads.WORKLOADS.items() if w != "W0"}
    assert got == expected


def test_media_diagnostic_checks_the_loaded_and_saved_movies(tmp_path, monkeypatch):
    import pptx

    src, dst = tmp_path / "source.pptx", tmp_path / "saved.pptx"
    monkeypatch.setattr(workloads, "MOVIE_BYTES", 1024)
    monkeypatch.setenv("RUSTY_PPTX_BENCH_MEDIA_DECK", str(src))
    monkeypatch.setenv("RUSTY_PPTX_BENCH_MEDIA_OUTPUT", str(dst))
    workloads.build_media_deck(src)
    opened = workloads.WORKLOADS["W7-media-open"]
    saved = workloads.WORKLOADS["W7-media-save"]

    evidence = opened.evidence(pptx, opened.op(pptx, opened.prepare(pptx, 6)))
    assert len(evidence["movies"]) == 6
    result = saved.op(pptx, saved.prepare(pptx, 6))
    assert saved.evidence(pptx, result) == evidence
    pptx.Presentation().save(result)
    with pytest.raises(ValueError, match="loaded movies differ"):
        saved.evidence(pptx, result)


def test_child_reports_a_missing_name_as_a_skip(partial, capsys):
    code = run.main(
        ["--child", "--lib", "halfpptx", "--workload", "W6r-plain", "--size", "1"]
    )
    assert code == 0
    sample = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert sample == {"skipped": "missing API: halfpptx.enum.shapes.MSO_SHAPE"}


def test_subprocess_runner_raises_skipped_for_a_skip_sample(monkeypatch, tmp_path):
    done = subprocess.CompletedProcess(
        [], 0, stdout=json.dumps({"skipped": "missing API: x.y.Z"}) + "\n", stderr=""
    )
    monkeypatch.setattr(run.subprocess, "run", lambda *a, **k: done)
    runner = run.subprocess_runner(sys.executable, tmp_path)
    with pytest.raises(run.Skipped, match="missing API: x.y.Z"):
        runner("rusty_pptx", "W1", 200, 1, "calibrate")


class SkippingRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, lib, workload, size, reps, tag):
        self.calls.append((lib, tag))
        if lib == "rusty_pptx":
            raise run.Skipped("missing API: rusty_pptx.shapes.group.GroupShape")
        return {"wall": 0.1, "reps": reps, "rep_walls": [0.1]}


def test_run_workload_records_a_skip_and_stops():
    runner = SkippingRunner()
    rec = run.run_workload("W2", 300, ("pptx", "rusty_pptx"), runner, blocks=2)
    assert rec["skipped"] == (
        "rusty_pptx: missing API: rusty_pptx.shapes.group.GroupShape"
    )
    assert "error" not in rec
    assert rec["blocks"] == []
    assert all(tag == "calibrate" for _, tag in runner.calls)


def test_a_skipped_gate_workload_is_not_a_pass():
    gate = protocol.GATES[0]
    rec = {
        "workload": gate.workload,
        "size": protocol.HEADLINE[gate.workload],
        "libs": {"A": "pptx", "B": "rusty_pptx"},
        "blocks": [],
        "skipped": "rusty_pptx: missing API: a.b.C",
    }
    reason, _, _ = analyze._problems(rec, gate)
    assert "skipped" in reason and "a.b.C" in reason


def test_render_baseline_shows_a_skip():
    rec = {
        "workload": "W2",
        "size": 300,
        "libs": {"A": "pptx"},
        "blocks": [],
        "skipped": "rusty_pptx: missing API: a.b.C",
    }
    text = analyze.render_baseline([rec], "A")
    assert "SKIPPED: rusty_pptx: missing API: a.b.C" in text


@pytest.fixture
def halfway(partial, monkeypatch):
    """`halfpptx` whose Presentation has no `slides`, as T16 had before it landed."""
    mod = types.ModuleType("halfpptx.presentation")
    monkeypatch.setitem(sys.modules, "halfpptx.presentation", mod)

    class Presentation:
        pass

    Presentation.__module__ = "halfpptx.presentation"
    Presentation.__qualname__ = "Presentation"
    mod.Presentation = Presentation
    partial.Presentation = Presentation
    return partial


def test_missing_object_api_is_a_named_skip(halfway, capsys):
    code = run.main(
        ["--child", "--lib", "halfpptx", "--workload", "W6r-inherited", "--size", "1"]
    )
    assert code == 0
    sample = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert sample == {
        "skipped": "missing API: halfpptx.presentation.Presentation.slides"
    }


def test_missing_member_names_class_and_attribute(halfway):
    with pytest.raises(AttributeError) as e:
        halfway.Presentation().slides  # noqa: B018
    missing = workloads.missing_member(e.value, "halfpptx")
    assert missing.api == "halfpptx.presentation.Presentation.slides"


def test_missing_member_of_a_class_and_of_a_module(halfway):
    with pytest.raises(AttributeError) as c:
        halfway.Presentation.slides  # noqa: B018
    assert (
        workloads.missing_member(c.value, "halfpptx").api
        == "halfpptx.presentation.Presentation.slides"
    )
    with pytest.raises(AttributeError) as m:
        halfway.util.GroupShape  # noqa: B018
    assert (
        workloads.missing_member(m.value, "halfpptx").api == "halfpptx.util.GroupShape"
    )


def test_an_attribute_error_on_a_foreign_object_is_not_a_missing_api(halfway):
    with pytest.raises(AttributeError) as e:
        b"".nope  # noqa: B018
    assert workloads.missing_member(e.value, "halfpptx") is None


def test_the_oracle_never_skips_on_a_missing_member():
    import pptx

    with pytest.raises(AttributeError) as e:
        pptx.Presentation().nope  # noqa: B018
    assert workloads.missing_member(e.value, "pptx") is None


def test_a_bug_in_the_harness_on_a_candidate_object_outside_the_library_still_fails(
    halfway, capsys
):
    halfway.Presentation = lambda: object()
    with pytest.raises(AttributeError):
        run.main(
            [
                "--child",
                "--lib",
                "halfpptx",
                "--workload",
                "W6r-inherited",
                "--size",
                "1",
            ]
        )


def test_w2_lite_is_w2_without_tables():
    import pptx

    full, lite = workloads.WORKLOADS["W2"], workloads.WORKLOADS["W2-lite"]
    assert lite.needs == full.needs
    assert "W2-lite" not in {gate.workload for gate in protocol.GATES}
    state = lite.prepare(pptx, 10)
    texts_full, kinds_full = full.op(pptx, state)
    texts_lite, kinds_lite = lite.op(pptx, state)
    assert kinds_lite == kinds_full
    table_runs = len(texts_full) - len(texts_lite)
    assert table_runs > 0
    rest = iter(texts_full)
    assert all(any(t == u for u in rest) for t in texts_lite)
    evidence = lite.evidence(pptx, (texts_lite, kinds_lite))
    assert evidence["runs"] == len(texts_lite)
    assert set(evidence) == {"runs", "digest", "kinds"}


def test_media_save_has_a_fresh_destination_for_every_operation(tmp_path, monkeypatch):
    import pptx

    src = tmp_path / "source.pptx"
    pptx.Presentation().save(str(src))
    monkeypatch.setenv("RUSTY_PPTX_BENCH_MEDIA_DECK", str(src))
    monkeypatch.setenv("RUSTY_PPTX_BENCH_MEDIA_OUTPUT", str(tmp_path / "save.pptx"))
    wl = workloads.WORKLOADS["W7-media-save"]
    warm = wl.op(pptx, wl.prepare(pptx, 6))
    first = wl.prepare(pptx, 6)
    assert not Path(first[1]).exists()
    measured = wl.op(pptx, first)
    assert measured != warm
    assert not Path(wl.prepare(pptx, 6)[1]).exists()
