from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import types
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from bench import (
    fp14_fixtures,
    fp14_jobs,
    fp14_report,
    fp14_run,
    fp14_watch,
    protocol,
)
from tests import child_watch
from tests.oracle import memory_cap

_BIN = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
CANDIDATE = REPO / ".venv-candidate" / _BIN
ORACLE = REPO / ".venv-oracle" / _BIN

# The plan's job table, written out here so the registry cannot define its own expectation.
PLAN = {
    "parse": (("deck300",), "ABC", "FW1"),
    "json": (("deck300",), "ABC", "FW2"),
    "text": (("deck300",), "ABC", None),
    "markdown": (("deck300",), "ABC", None),
    "inventory": (("media",), "ABC", "FW5"),
    "metadata": (("media",), "ABC", None),
    "thumbnail": (("media",), "AC", None),
    "extract_media": (("media",), "ABC", None),
    "chart_data": (("charts",), "ABC", None),
    "search": (("batch100",), "ABC", "FW3"),
    "parse_many": (("batch10",), "ABC", None),
    "to_json_many": (("batch10",), "ABC", None),
    "extract_text_many": (("batch10",), "ABC", None),
    "replace_text": (("deck300",), "ABC", "FW4"),
    "set_core_properties": (("media",), "ABC", None),
    "diff": (("deck300", "edited"), "ABC", None),
    "fill_template": (("template20",), "ABC", None),
    "select_slides": (("deck300",), "ABC", None),
    "split": (("deck300",), "ABC", None),
    "merge": (("merge3",), "ABC", None),
    "parse_effective": (("inherit",), "ABC", None),
}

# Small stand-ins for the two large inputs; every other job runs on its real one.
STAND_IN = {
    "media": ["deck10"],
    "batch10": ["deck10", "deck300"],
    "batch100": ["deck300", "deck10"],
}
STAGED = ("deck10", "deck300", "charts", "inherit", "edited", "template20", "merge3")


@pytest.fixture(scope="module")
def staged(tmp_path_factory):
    root = tmp_path_factory.mktemp("fp14")
    manifest = fp14_fixtures.stage(root, STAGED, sys.executable)
    return root, manifest


def _inputs(job, staged):
    root, manifest = staged
    paths, meta = [], {}
    for name in job.inputs:
        for real in STAND_IN.get(name, [name]):
            paths += fp14_fixtures.input_paths(manifest, root, real)
            meta[name] = manifest[real]["meta"]
    return paths, meta


@pytest.fixture(scope="module")
def expectations(staged, tmp_path_factory):
    cache = {}

    def get(name):
        if name not in cache:
            job = fp14_jobs.JOBS[name]
            paths, meta = _inputs(job, staged)
            folder = tmp_path_factory.mktemp(f"expected-{name}")
            cache[name] = (
                paths,
                folder,
                fp14_jobs.expect(job, paths, meta, folder),
            )
        return cache[name]

    return get


def test_job_registry_is_the_planned_one():
    found = {
        name: (job.inputs, job.sides, job.fw) for name, job in fp14_jobs.JOBS.items()
    }
    assert found == PLAN
    assert fp14_jobs.HEADLINE == tuple(n for n in PLAN if n != "parse_effective")
    assert set(fp14_jobs.SCALE) == {
        (job, deck)
        for job in ("parse", "json")
        for deck in ("deck1000", "deck5000", "media")
    }
    assert fp14_jobs.SUPPLEMENTAL == (("parse_effective", "inherit"),)
    assert set(fp14_jobs.JOBS["thumbnail"].unavailable) == {"B"}


def test_fw_ids_are_discoverable_without_loading_them_into_w_workers():
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); from bench import workloads; "
        "assert 'bench.fp14_jobs' not in sys.modules; "
        "print({k: v.id for k, v in workloads.FAST_WORKLOADS.items()})"
    )
    verdict = child_watch.run([sys.executable, "-I", "-c", code, str(REPO)], 60)
    assert verdict.kind == "ok", verdict.stderr
    assert verdict.stdout.strip() == str(
        {fw: job for job, (_, _, fw) in PLAN.items() if fw}
    )


def test_digest_keeps_types_apart():
    values = [1, 1.0, True, "1", b"1", 0.0, -0.0, None, [], {}]
    assert len({fp14_jobs.digest(v) for v in values}) == len(values)
    assert fp14_jobs.digest({"a": 1, "b": 2}) == fp14_jobs.digest({"b": 2, "a": 1})


def test_side_b_resolves_pptx_to_the_installed_compat_package(tmp_path):
    package = tmp_path / "rusty_pptx"
    package.mkdir()
    (package / "__init__.py").write_text(
        "def Presentation(path):\n    return ('compat', path)\n"
    )
    (package / "util.py").write_text("NAME = 'compat util'\n")
    code = """
import sys
sys.path[:0] = sys.argv[1:]
from bench import fp14_jobs
fp14_jobs.setup_side("B")
import pptx, pptx.util
from pptx import Presentation
print(Presentation("deck")[0], pptx.util.NAME, pptx.__name__,
      fp14_jobs.foreign_modules("B"))
"""
    verdict = child_watch.run(
        [sys.executable, "-I", "-c", code, str(tmp_path), str(REPO)], 60
    )
    assert verdict.kind == "ok", verdict.stderr
    assert verdict.stdout.split() == ["compat", "compat", "util", "rusty_pptx", "[]"]


def test_alias_is_refused_once_the_source_is_imported(monkeypatch):
    monkeypatch.setitem(sys.modules, "pptx", types.ModuleType("pptx"))
    with pytest.raises(RuntimeError, match="already imported"):
        fp14_jobs.setup_side("B")


@pytest.mark.parametrize(
    "side, name, file, real, bad",
    [
        ("A", "rusty_pptx.fast", "/x", "rusty_pptx.fast", True),
        ("A", "pptx", "/e/site-packages/pptx/__init__.py", "pptx", False),
        ("C", "pptx.util", "/e/site-packages/pptx/util.py", "pptx.util", True),
        ("C", "rusty_pptx.fast", "/x", "rusty_pptx.fast", False),
        ("B", "pptx", "/e/site-packages/pptx/__init__.py", "pptx", True),
        ("B", "pptx", "/e/site-packages/rusty_pptx/__init__.py", "rusty_pptx", False),
        ("B", "helper", "/e/site-packages/pptx/api.py", "helper", True),
    ],
)
def test_foreign_modules(side, name, file, real, bad):
    module = types.ModuleType(real)
    module.__file__ = file
    assert fp14_jobs.foreign_modules(side, {name: module}) == ([name] if bad else [])


@pytest.mark.parametrize("name", PLAN)
def test_reference_adapter_produces_a_witnessed_expectation(expectations, name):
    _, _, expected = expectations(name)
    assert expected["problems"] == []
    assert expected["sections"]


WRITERS = (
    "replace_text",
    "set_core_properties",
    "fill_template",
    "select_slides",
    "split",
    "merge",
)


@pytest.mark.parametrize("name", WRITERS)
def test_writer_check_accepts_the_reference_save_and_rejects_the_source(
    expectations, tmp_path, name
):
    job = fp14_jobs.JOBS[name]
    paths, folder, _ = expectations(name)
    dest = tmp_path / "out"
    dest.mkdir()
    result = job.bind("A", paths)(str(dest))
    assert job.verify("A", paths, dest, folder, result) == []
    for path in dest.rglob("*.pptx"):
        path.write_bytes(Path(paths[0]).read_bytes())
    assert job.verify("A", paths, dest, folder, result) != []


def _as_fast_would_save(package: Path) -> None:
    """python-pptx's own save with the two things FAST's package check asks beyond it: no
    thumbnail, and the notes master registered."""
    import re

    from tests.fast import slide_support as ss

    held = ss.Pkg(package)
    rels = held.members["_rels/.rels"]
    kept = re.sub(rb"<Relationship [^>]*thumbnail[^>]*/>", b"", rels)
    assert kept != rels
    replace = {"_rels/.rels": kept}
    pres = held.presentation()
    xml = held.members[pres[1:]]
    for rid, reltype, _, _ in held.rels(pres):
        if reltype == ss.RT_NOTES_MASTER and b"notesMasterIdLst" not in xml:
            entry = (
                b'<p:notesMasterIdLst><p:notesMasterId r:id="'
                + rid.encode()
                + b'"/></p:notesMasterIdLst>'
            )
            head, mark, tail = xml.partition(b"</p:sldMasterIdLst>")
            assert mark
            replace[pres[1:]] = head + mark + entry + tail
    copy = package.with_suffix(".tmp")
    ss.zip_edit(package, copy, replace=replace, remove=("docProps/thumbnail.jpeg",))
    os.replace(copy, package)


def _edit_member(package: Path, name: str, old: bytes, new: bytes) -> None:
    from tests.fast import slide_support as ss

    data = ss.Pkg(package).members[name]
    assert old in data, f"the plant found no {old!r} in {name}"
    copy = package.with_suffix(".tmp")
    ss.zip_edit(package, copy, replace={name: data.replace(old, new, 1)})
    os.replace(copy, package)


PLANTS = {
    "theme": ("ppt/theme/theme1.xml", b'val="4F81BD"', b'val="FF0000"'),
    "layout": (
        "ppt/slideLayouts/slideLayout2.xml",
        b'name="Title and Content"',
        b'name="Title and Content" preserve="1"',
    ),
    "master": (
        "ppt/slideMasters/slideMaster1.xml",
        b"<p:titleStyle>",
        b"<p:titleStyle><!--x-->",
    ),
    "presentation": ("ppt/presentation.xml", b"<p:notesSz ", b'<p:notesSz custom="1" '),
}


@pytest.mark.parametrize("plant", ["theme", "layout", "presentation"])
@pytest.mark.parametrize("name", ["select_slides", "split", "merge"])
def test_a_changed_retained_dependency_fails_the_writer_check(
    expectations, tmp_path, name, plant
):
    job = fp14_jobs.JOBS[name]
    paths, folder, _ = expectations(name)
    dest = tmp_path / "out"
    dest.mkdir()
    job.bind("A", paths)(str(dest))
    outputs = sorted(dest.rglob("*.pptx"))
    for path in outputs:
        _as_fast_would_save(path)
    result = (None, job.expected_report(job.plan_outputs(paths)))
    assert job.verify("C", paths, dest, folder, result) == []
    _edit_member(outputs[-1], *PLANTS[plant])
    found = job.verify("C", paths, dest, folder, result)
    assert any("dependency" in p or "presentation" in p for p in found), found


@pytest.mark.parametrize(
    "name", ["replace_text", "set_core_properties", "fill_template"]
)
def test_an_extra_output_file_fails_the_writer_check(expectations, tmp_path, name):
    job = fp14_jobs.JOBS[name]
    paths, folder, _ = expectations(name)
    dest = tmp_path / "out"
    dest.mkdir()
    result = job.bind("A", paths)(str(dest))
    (dest / "out.pptx.bak").write_bytes(b"left behind")
    found = job.verify("A", paths, dest, folder, result)
    assert any("outputs" in p for p in found), found


def test_a_changed_value_is_a_mismatch(expectations, tmp_path):
    job = fp14_jobs.JOBS["parse"]
    paths, _, expected = expectations("parse")
    tree = job.bind("A", paths)(str(tmp_path))
    assert fp14_jobs.mismatches(expected, job.evidence(tree, tmp_path)) == []
    tree["slides"][3]["slide_id"] += 1
    assert fp14_jobs.mismatches(expected, job.evidence(tree, tmp_path)) == ["slide:3"]


def _reorderings(tree):
    yield "deck relationships", tree["relationships"]
    yield "parts", tree["parts"]
    yield (
        "part relationships",
        next(p["relationships"] for p in tree["parts"] if len(p["relationships"]) > 1),
    )
    yield (
        "slide relationships",
        next(s["relationships"] for s in tree["slides"] if len(s["relationships"]) > 1),
    )


@pytest.mark.parametrize("name", ["json", "to_json_many"])
def test_reordered_json_arrays_are_a_mismatch(expectations, tmp_path, name):
    job = fp14_jobs.JOBS[name]
    paths, _, expected = expectations(name)
    result = job.bind("A", paths)(str(tmp_path))
    one = result if name == "json" else result[0]
    tree = json.loads(one)

    def mismatches():
        data = json.dumps(tree).encode()
        found = data if name == "json" else [data, *result[1:]]
        return fp14_jobs.mismatches(expected, job.evidence(found, tmp_path))

    assert mismatches() == []
    for what, array in _reorderings(tree):
        array.reverse()
        assert mismatches() != [], what
        array.reverse()
    assert mismatches() == []


def test_the_reference_json_is_the_schema_to_json_emits(staged, tmp_path):
    """`to_json` carries the class tags and writes a non-finite cache value as null."""
    root, manifest = staged
    (source,) = fp14_fixtures.input_paths(manifest, root, "charts")
    deck = tmp_path / "nan.pptx"
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(deck, "w") as out:
        planted = False
        for info in z.infolist():
            data = z.read(info)
            if not planted and info.filename.startswith("ppt/charts/chart"):
                head, mark, tail = data.partition(b"<c:val>")
                before, _, after = tail.partition(b"<c:v>")
                after = b"NaN" + after[after.index(b"</c:v>") :]
                data = head + mark + before + b"<c:v>" + after
                planted = True
            out.writestr(info, data)
    tree = json.loads(fp14_jobs.JOBS["json"].bind("A", [str(deck)])(str(tmp_path)))
    assert tree["_"] == "Deck" and tree["slides"][0]["_"] == "Slide"
    values = [
        series["values"]
        for slide in tree["slides"]
        for shape in slide["shapes"]
        if shape["chart"]
        for plot in shape["chart"]["plots"]
        for series in plot["series"]
    ]
    assert sum(v.count(None) for v in values) == 1


def _counting(monkeypatch, cls, name):
    calls = []
    real = getattr(cls, name)

    def counted(self, *args):
        calls.append(self)
        return real(self, *args)

    monkeypatch.setattr(cls, name, counted)
    return calls


@pytest.mark.parametrize("name", ["parse", "json"])
def test_the_timed_walk_resolves_each_listed_slide_once(
    staged, tmp_path, monkeypatch, name
):
    from pptx.parts.presentation import PresentationPart

    root, manifest = staged
    paths = fp14_fixtures.input_paths(manifest, root, "deck10")
    operation = fp14_jobs.JOBS[name].bind("A", paths)
    resolved = _counting(monkeypatch, PresentationPart, "related_part")
    searched = _counting(monkeypatch, PresentationPart, "slide_id")
    operation(str(tmp_path))
    assert (len(resolved), len(searched)) == (10, 0)


def test_the_chart_reference_takes_slide_ids_from_the_slide_list(
    staged, tmp_path, monkeypatch
):
    from pptx.parts.presentation import PresentationPart

    root, manifest = staged
    paths = fp14_fixtures.input_paths(manifest, root, "charts")
    job = fp14_jobs.JOBS["chart_data"]
    operation = job.bind("A", paths)
    searched = _counting(monkeypatch, PresentationPart, "slide_id")
    result = operation(str(tmp_path))
    assert result and not searched
    assert len({record["slide_id"] for record, _ in result}) > 1
    assert all(r["slide_id"] == 256 + r["slide_index"] for r, _ in result)


def test_fixtures_are_byte_identical_across_builds(staged, tmp_path):
    _, manifest = staged
    again = fp14_fixtures.stage(tmp_path, STAGED, sys.executable)
    assert again == manifest
    assert fp14_fixtures.verify_staged(again, tmp_path) == []
    victim = tmp_path / again["merge3"]["files"][0]["path"]
    victim.write_bytes(victim.read_bytes() + b"\0")
    assert fp14_fixtures.verify_staged(again, tmp_path) != []


def test_corpus_selection_takes_four_per_source_by_trait():
    rows = [
        {
            "id": f"{source}-{at}",
            "source": source,
            "path": f"{source}/{at}.pptx",
            "sha256": f"{at:02}",
            "size": 1,
            "screen": {
                "result": "bad" if at == 9 else "ok",
                "slides": 50 if at == 7 else 1,
                "charts": int(at == 5),
                "notes": int(at == 4),
                "media": int(at == 3),
            },
        }
        for source in fp14_fixtures.CORPUS_SOURCES
        for at in range(10)
    ]
    chosen = fp14_fixtures.select_corpus(rows, {"poi-0": "open: refused"})
    by_source = {
        s: [r["id"] for r in chosen["selected"] if r["source"] == s]
        for s in fp14_fixtures.CORPUS_SOURCES
    }
    assert by_source["libreoffice"] == [f"libreoffice-{at}" for at in (7, 5, 4, 3)]
    assert by_source["poi"] == [f"poi-{at}" for at in (7, 5, 4, 3)]
    assert chosen["eligible"] == {"poi": 8, "libreoffice": 9, "open-xml-sdk": 9}
    assert {"id": "poi-0", "reason": "open: refused"} in chosen["excluded"]


WRITERS = {
    "replace_text",
    "set_core_properties",
    "fill_template",
    "select_slides",
    "split",
    "merge",
}


def _wheel_sample(tmp_path, case, side, name, python, worker=fp14_run.WORKER):
    """One untimed sample through the real worker, whose child verifies a saved output."""
    row = {
        "key": f"wheel/{name}",
        "job": name,
        "expected_digest": fp14_jobs.digest(case["expected"]["sections"]),
    }
    state = {"preimport": set(), "verified": set()}
    sample = fp14_run.Workers(tmp_path, worker=worker, load=lambda: 0.0).sample(
        str(python), side, row, case, "preflight", None, 1, state, quiet=False
    )
    return sample, fp14_run.sample_problem(sample, row=row, reps=1), state


def _wheel_case(expectations, name):
    paths, folder, expected = expectations(name)
    return {"paths": paths, "expected_dir": str(folder), "expected": expected}


@pytest.mark.parametrize(
    "side, name",
    [(side, name) for name, (_, sides, _) in PLAN.items() for side in sides[1:]],
)
def test_installed_wheel_side_matches_the_reference(expectations, tmp_path, side, name):
    assert CANDIDATE.exists(), "build it: scripts/oracle_envs.py candidate --build"
    case = _wheel_case(expectations, name)
    sample, problem, state = _wheel_sample(tmp_path, case, side, name, CANDIDATE)
    assert problem == ("", ""), sample
    assert "-packages" in sample["origins"]["rusty_pptx"]
    assert bool(state["verified"]) == (name in WRITERS)


@pytest.mark.parametrize(
    "side, name",
    [(side, name) for name, (_, sides, _) in PLAN.items() for side in sides],
)
def test_a_worker_after_the_preflight_imports_nothing_while_timed(
    expectations, tmp_path, side, name
):
    python = ORACLE if side == "A" else CANDIDATE
    case = _wheel_case(expectations, name)
    _, problem, state = _wheel_sample(tmp_path, case, side, name, python)
    assert problem == ("", "")
    row = {
        "key": f"wheel/{name}",
        "job": name,
        "expected_digest": fp14_jobs.digest(case["expected"]["sections"]),
    }
    sample = fp14_run.Workers(tmp_path, load=lambda: 0.0).sample(
        str(python), side, row, case, "warmup", 0, 1, state, quiet=False
    )
    assert fp14_run.sample_problem(sample, row=row, reps=1) == ("", "")


def _with_a_dangling_picture(source, target):
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(target, "w") as out:
        broken = 0
        for info in z.infolist():
            data = z.read(info)
            if not broken and info.filename.startswith("ppt/slides/slide"):
                data, broken = re.subn(
                    rb'r:embed="rId\d+"', b'r:embed="rId99"', data, count=1
                )
            out.writestr(info, data)
    assert broken, "the plant found no picture"


@pytest.mark.parametrize("name", ["parse", "json"])
def test_a_fast_diagnostic_is_not_a_difference_from_python_pptx(staged, tmp_path, name):
    root, manifest = staged
    deck = tmp_path / "dangling.pptx"
    _with_a_dangling_picture(
        fp14_fixtures.input_paths(manifest, root, "deck300")[0], deck
    )
    paths = [str(deck)]
    expected = fp14_jobs.expect(fp14_jobs.JOBS[name], paths, {}, tmp_path / "expected")
    case = {"paths": paths, "expected_dir": str(tmp_path), "expected": expected}
    sample, problem, _ = _wheel_sample(tmp_path, case, "C", name, CANDIDATE)
    assert problem == ("", ""), sample


def test_only_the_entries_of_diagnostics_are_outside_the_comparison():
    tree = {"diagnostics": [], "parts": [], "relationships": [], "slides": []}
    for sections in (fp14_jobs.tree_sections, fp14_jobs.json_sections):
        assert sections(dict(tree, diagnostics=[1])) == sections(tree)
        missing = {k: v for k, v in tree.items() if k != "diagnostics"}
        assert sections(missing) != sections(tree)


_BAD_SAVE = """
import io, re, sys, zipfile
from pathlib import Path
sys.path.append(__REPO__)
from bench import fp14_jobs, fp14_worker

job = fp14_jobs.JOBS["fill_template"]
real = job.bind


def bind(side, paths):
    operation = real(side, paths)

    def run(dest):
        result = operation(dest)
        package = Path(dest) / "out.pptx"
        source = zipfile.ZipFile(io.BytesIO(package.read_bytes()))
        changed = 0
        with zipfile.ZipFile(package, "w") as out:
            for info in source.infolist():
                data = source.read(info)
                if info.filename.startswith("ppt/charts/chart"):
                    data, count = re.subn(rb"Sheet1![$]B[$]2", b"Sheet1!$Z$2", data)
                    changed += count
                out.writestr(info, data)
        assert changed, "the plant found no series formula"
        return result

    return run


job.bind = bind
raise SystemExit(fp14_worker.main())
"""


def test_a_wheel_that_saves_a_wrong_chart_fails_the_wheel_check(expectations, tmp_path):
    worker = tmp_path / "fp14_bad_save.py"
    worker.write_text(_BAD_SAVE.replace("__REPO__", repr(str(REPO))), encoding="utf-8")
    case = _wheel_case(expectations, "fill_template")
    sample, (kind, why), _ = _wheel_sample(
        tmp_path, case, "C", "fill_template", CANDIDATE, worker
    )
    assert sample["mismatches"] == [] and sample["problems"], sample
    assert kind == "invalid", why


# `3.13:ORACLE:CANDIDATE 3.9:ORACLE:CANDIDATE`, the pinned environments of the runbook, with
# RUSTY_PPTX_FP14_WHEEL the wheel installed in both candidates. Minutes and a few GB of disk.
PINNED = os.environ.get("RUSTY_PPTX_FP14_LANES", "").split()

if PINNED:

    def test_every_adapter_on_its_real_input_with_both_pinned_wheels(tmp_path):
        lanes = fp14_run._lanes(PINNED)
        assert set(lanes) == set(fp14_run.LANES)
        try:
            root = tmp_path / "deck10"
            manifest = fp14_fixtures.stage(root, ["deck10"], lanes["3.13"][0])
            paths = fp14_fixtures.input_paths(manifest, root, "deck10")
            expected = fp14_jobs.expect(
                fp14_jobs.JOBS["parse"], paths, {}, tmp_path / "expected"
            )
            case = {"paths": paths, "expected_dir": str(tmp_path), "expected": expected}
            for lane, (_, candidate) in lanes.items():
                for side in "BC":
                    sample, problem, _ = _wheel_sample(
                        tmp_path, case, side, "parse", candidate
                    )
                    assert problem == ("", ""), (lane, side, sample)
                    counts = sample["counts"]
                    assert counts and all(counts.values()), (lane, side, counts)

            plan = tmp_path / "plan.json"
            code = fp14_run.main(
                ["--prepare", "--plan", str(plan), "--staged", str(tmp_path / "in")]
                + ["--wheel", os.environ["RUSTY_PPTX_FP14_WHEEL"]]
                + ["--groups", "headline", "scale", "supplemental"]
                + [word for lane in PINNED for word in ("--lane", lane)]
            )
            rows = json.loads(plan.read_text())["rows"]
            assert code == 0, [r["blocked"] for r in rows if "blocked" in r]
            assert len(rows) == 54
            for row in rows:
                found = {s: p["status"] for s, p in row["preflight"].items()}
                assert found == dict.fromkeys(row["sides"], "ok"), row["key"]
        finally:
            shutil.rmtree(tmp_path, ignore_errors=True)


# ---- the controller and the worker, through real processes

_STUB = """
import json, os, sys, time
from pathlib import Path
sys.path.append(__REPO__)
from bench import fp14_jobs, fp14_worker

SPIKE = 420
plants = json.loads(Path(__file__).with_name("plants.json").read_text())
spec = json.loads(Path(sys.argv[sys.argv.index("--spec") + 1]).read_text())
side = sys.argv[sys.argv.index("--side") + 1]


def planted(kind):
    return any(
        p["kind"] == kind
        and p["phase"] == spec.get("phase")
        and p.get("side") in (None, side)
        and p.get("block") in (None, spec.get("block"))
        for p in plants
    )


class Stub(fp14_jobs.Job):
    def bind(self, side, paths):
        def operation(dest):
            time.sleep(0.02)
            if planted("fail"):
                raise RuntimeError("planted failure")
            if planted("import"):
                import colorsys
            if planted("spike"):
                held = b"x" * (SPIKE << 20)
                del held
            return 43 if planted("wrong") else 42

        return operation

    def evidence(self, result, dest):
        return {"sections": {"answer": fp14_jobs.digest(result)}}


def wrong_formula(package):
    import io, re, zipfile

    source = zipfile.ZipFile(io.BytesIO(package.read_bytes()))
    target = io.BytesIO()
    changed = 0
    with zipfile.ZipFile(target, "w") as out:
        for info in source.infolist():
            data = source.read(info)
            if info.filename.startswith("ppt/charts/chart"):
                data, count = re.subn(rb"Sheet1!\\$B\\$2", b"Sheet1!$Z$2", data, count=1)
                changed += count
            out.writestr(info, data)
    assert changed, "the plant found no series formula"
    package.write_bytes(target.getvalue())


fill = fp14_jobs.JOBS["fill_template"]
real_bind, real_verify = fill.bind, fill.verify


def bind_fill(side, paths):
    operation = real_bind("A", paths)

    def run(dest):
        result = operation(dest)
        if planted("formula"):
            wrong_formula(Path(dest) / "out.pptx")
        if planted("garbled"):
            garble(Path(dest) / "out.pptx")
        return result

    return run


def bind_json(side, paths):
    operation = real_json("A", paths)

    def run(dest):
        data = operation(dest)
        if planted("reorder"):
            tree = json.loads(data)
            assert len(tree["relationships"]) > 1
            tree["relationships"].reverse()
            data = json.dumps(tree).encode()
        return data[:-1] if planted("truncated") else data

    return run


def bind_extract(side, paths):
    operation = real_extract("A", paths)

    def run(dest):
        result = operation(dest)
        if planted("unwritten"):
            os.remove(os.path.join(dest, result[0]["output_name"]))
        return result

    return run


def garble(package):
    import io, zipfile

    source = zipfile.ZipFile(io.BytesIO(package.read_bytes()))
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w") as out:
        for info in source.infolist():
            name = info.filename
            out.writestr(info, b"<" if name == "ppt/slides/slide1.xml" else source.read(info))
    package.write_bytes(target.getvalue())


def verify_fill(side, *args):
    if planted_verifier("spike"):
        held = b"x" * (SPIKE << 20)
        del held
    if planted_verifier("oom"):
        raise MemoryError("planted")
    return real_verify("A", *args)


def planted_verifier(kind):
    return any(p["kind"] == kind and p["phase"] == "verify" for p in plants)


real_extract = fp14_jobs.JOBS["extract_media"].bind
fp14_jobs.JOBS["extract_media"].bind = bind_extract
real_json = fp14_jobs.JOBS["json"].bind
fp14_jobs.JOBS["json"].bind = bind_json
fill.bind = bind_fill
fill.verify = verify_fill
fp14_jobs.JOBS["stub"] = Stub("stub", ("none",))
fp14_jobs.setup_side = lambda side: None
fp14_jobs.foreign_modules = lambda side, modules=None: []
sys.exit(fp14_worker.main())
"""

KEY = "x/stub/none"


OTHER = "x/stub/other"
HOST = {
    "system": "macOS",
    "release": "26.0",
    "arch": "arm64",
    "cpu": "test",
    "power": "AC",
    "power_mode": None,
}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "1536")
    monkeypatch.setattr(protocol, "MIN_TIMED_SECONDS", 0.015)
    monkeypatch.setattr(protocol, "CALIBRATION_REPS", 2)
    monkeypatch.setattr(protocol, "WARMUPS", 1)
    stub = tmp_path / "fp14_stub_worker.py"
    stub.write_text(_STUB.replace("__REPO__", repr(str(REPO))), encoding="utf-8")
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    def run(
        plants=(),
        *,
        name="r.json",
        after=(),
        workers=None,
        job=None,
        blocks=6,
        key=KEY,
        preflight=False,
        select="all",
        other=False,
    ):
        (tmp_path / "plants.json").write_text(json.dumps(list(plants)))
        if job is None:
            case = {
                "paths": [],
                "expected_dir": str(tmp_path),
                "expected": {
                    "sections": {"answer": fp14_jobs.digest(42)},
                    "problems": [],
                },
            }
        else:
            key, case = f"x/{job[0]}/{job[0]}", job[1]
        plan = {
            "official": True,
            "settings": fp14_run.run_settings(),
            "runner": fp14_run.runner_hashes(),
            "host": dict(HOST),
            "lanes": {
                key.split("/")[0]: {
                    "oracle_python": sys.executable,
                    "candidate_python": sys.executable,
                }
            },
            "rows": [
                {
                    "key": key,
                    "lane": key.split("/")[0],
                    "job": "stub" if job is None else job[0],
                    "unavailable": {},
                    "sides": "ABC",
                    "blocks": blocks,
                    "orders": fp14_run.row_orders("ABC", blocks, key),
                    "expected_digest": fp14_jobs.digest(case["expected"]["sections"]),
                }
            ],
        }
        if other:
            first = plan["rows"][0]
            first["required"] = True
            plan["rows"].append(dict(first, key=OTHER, required=False))
        out = tmp_path / name
        make = workers or fp14_run.Workers
        if preflight:
            (row,) = plan["rows"]
            fp14_run.preflight_rows(
                plan,
                {key: case},
                make(scratch, worker=stub, load=lambda: 0.0, host=lambda: dict(HOST)),
            )
            return row
        code = fp14_run.execute(
            plan,
            {key: case, OTHER: case},
            out,
            make(scratch, worker=stub, load=lambda: 0.0, host=lambda: dict(HOST)),
            diagnostic=False,
            after=list(after),
            meta={"environment": {"os": "macOS-test"}},
            select=select,
        )
        receipt = json.loads(out.read_text())
        return code, receipt, receipt["rows"][key]

    return run


class _Unplugged(fp14_run.Workers):
    def sample(self, python, side, row, case, phase, block, *args, **kwargs):
        if phase == "block" and block == 2:
            self.host = lambda: dict(HOST, power="Battery")
        return super().sample(python, side, row, case, phase, block, *args, **kwargs)


def test_a_host_change_during_the_run_cuts_the_block_and_stops(harness):
    code, receipt, row = harness(workers=_Unplugged)
    assert code == 1 and "host" in receipt["stopped"]
    assert (row["attempted"], row["verified"]) == (2, 2)
    assert row["blocks"][-1]["cut"]


def test_a_rows_filter_runs_part_of_one_plan_and_the_receipts_merge(harness):
    code, first, row = harness(select="required", other=True)
    assert code == 0 and row["status"] == "complete", row["reason"]
    held = first["rows"][OTHER]
    assert held["status"] == "deferred" and held["blocks"] == []
    code, second, row = harness(
        select="deferred", other=True, name="r2.json", after=[first]
    )
    assert code == 0 and row["status"] == "deferred" and row["blocks"] == []
    assert second["rows"][OTHER]["status"] == "complete"
    assert second["plan_sha256"] == first["plan_sha256"]
    merged = fp14_report.merge([first, second])["macOS-arm64"]["rows"]
    done = [fp14_report.row_status(merged[key]) for key in first["rows"]]
    assert done == ["complete", "complete"]


def test_the_required_rows_are_the_52_of_the_quiet_window(capsys):
    assert fp14_run.main(["--dry-run", "--rows", "required"]) == 0
    out = capsys.readouterr().out
    assert "52 rows" in out and "corpus" not in out and "effective" not in out


def test_a_clean_run_is_complete_and_follows_the_frozen_order(harness):
    code, receipt, row = harness()
    assert code == 0 and row["status"] == "complete", row["reason"]
    assert (row["planned"], row["attempted"], row["verified"]) == (6, 6, 6)
    assert [b["order"] for b in row["blocks"]] == fp14_run.row_orders("ABC", 6, KEY)
    assert all(sorted(b["samples"]) == ["A", "B", "C"] for b in row["blocks"])
    assert receipt["finished"] and not receipt["diagnostic"]


def test_the_same_wrong_answer_on_every_side_voids_the_row(harness):
    code, _, row = harness([{"kind": "wrong", "phase": "block"}])
    assert code == 1 and row["status"] == "invalid"
    assert "answer" in row["reason"] and row["verified"] == 0
    assert all(s["status"] == "ok" for s in row["preflight"].values())


def test_failed_samples_leave_the_row_incomplete_with_its_block_ids(harness):
    code, _, row = harness(
        [
            {"kind": "fail", "phase": "block", "side": "B", "block": 1},
            {"kind": "fail", "phase": "block", "side": "C", "block": 3},
        ]
    )
    assert code == 1 and row["status"] == "incomplete"
    assert (row["attempted"], row["verified"]) == (6, 4)
    failed = {b["index"]: b["failed"] for b in row["blocks"] if "failed" in b}
    assert set(failed) == {1, 3}
    assert "side B" in failed[1] and "side C" in failed[3]
    assert sorted(row["blocks"][1]["samples"]) == ["A", "B", "C"]


class _CutAtBlockTwo(fp14_run.Workers):
    def sample(self, python, side, row, case, phase, block, *args, **kwargs):
        if phase == "block" and block == 2 and side == row["orders"][2][1]:
            self.deadline = 0
        return super().sample(python, side, row, case, phase, block, *args, **kwargs)


def test_a_deadline_inside_a_block_checkpoints_and_resumes(harness):
    code, first, row = harness(workers=_CutAtBlockTwo)
    assert code == 1 and row["status"] == "incomplete"
    assert first["stopped"] and not first["finished"]
    assert [b["index"] for b in row["blocks"]] == [0, 1, 2]
    assert row["blocks"][2]["cut"] and len(row["blocks"][2]["samples"]) == 1
    assert (row["attempted"], row["verified"]) == (2, 2)

    code, second, resumed = harness(name="r2.json", after=[first])
    assert code == 0 and resumed["status"] == "complete", resumed["reason"]
    assert [b["index"] for b in resumed["blocks"]] == [2, 3, 4, 5]
    assert resumed["reps"] == row["reps"] and not resumed["calibration"]
    assert resumed["verified"] == 6 and second["after"]

    with pytest.raises(fp14_run.Refused, match="two receipts"):
        harness(name="r3.json", after=[first, second, second])


class _SignalledInBlockTwo(fp14_run.Workers):
    def sample(self, python, side, row, case, phase, block, *args, **kwargs):
        if phase == "block" and block == 2 and side == row["orders"][2][2]:
            raise SystemExit(128 + signal.SIGTERM)
        return super().sample(python, side, row, case, phase, block, *args, **kwargs)


def test_a_block_interrupted_by_a_signal_resumes_under_its_id(harness, tmp_path):
    with pytest.raises(SystemExit):
        harness(workers=_SignalledInBlockTwo)
    first = json.loads((tmp_path / "r.json").read_text())
    row = first["rows"][KEY]
    assert (row["attempted"], row["verified"]) == (2, 2)
    code, _, resumed = harness(name="r2.json", after=[first])
    assert code == 0, resumed["reason"]
    assert [b["index"] for b in resumed["blocks"]] == [2, 3, 4, 5]
    assert resumed["verified"] == 6


def test_the_receipt_is_checkpointed_before_the_run_is_set_up(tmp_path):
    out = tmp_path / "r.json"
    row = {
        "key": KEY,
        "blocks": 1,
        "orders": ["ABC"],
        "sides": "ABC",
    }

    def setup():
        assert json.loads(out.read_text())["rows"][KEY]["status"] == "pending"
        raise fp14_run.DeadlineCut("deadline reached during setup")

    code = fp14_run.execute(
        {"official": True, "rows": [row]},
        setup,
        out,
        fp14_run.Workers(tmp_path),
        diagnostic=False,
    )
    receipt = json.loads(out.read_text())
    assert code == 1 and "during setup" in receipt["stopped"]
    assert receipt["rows"][KEY]["status"] == "incomplete"


def test_an_import_during_timing_is_refused(harness):
    code, _, row = harness([{"kind": "import", "phase": "block"}])
    assert code == 1 and row["status"] == "incomplete"
    assert "imported while timed" in row["reason"] and "colorsys" in row["reason"]
    assert row["attempted"] == fp14_run.FAILED_BLOCKS_IN_A_ROW
    assert row["verified"] == 0


def test_a_busy_machine_stops_the_row_without_spending_blocks(harness, monkeypatch):
    monkeypatch.setattr(protocol, "LOAD_WAIT_SECONDS", 0.0)

    class Busy(fp14_run.Workers):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **{**kwargs, "load": lambda: 9.0})

    code, _, row = harness(workers=Busy)
    assert code == 1 and row["status"] == "incomplete"
    assert "load 9.00" in row["reason"] and row["attempted"] == 0


def test_a_saved_chart_pointing_at_the_wrong_range_voids_the_row(harness, expectations):
    paths, folder, expected = expectations("fill_template")
    case = {"paths": paths, "expected_dir": str(folder), "expected": expected}
    code, _, row = harness(
        [{"kind": "formula", "phase": "block"}],
        job=("fill_template", case),
    )
    assert code == 1 and row["status"] == "invalid", row["reason"]
    assert row["preflight"]["A"]["status"] == "ok"
    first = row["blocks"][0]["samples"][row["blocks"][0]["order"][0]]
    assert first["problems"] and not first["mismatches"]


def test_a_reordered_json_relationship_array_voids_the_row(
    harness, staged, tmp_path_factory
):
    root, manifest = staged
    paths = fp14_fixtures.input_paths(manifest, root, "deck10")
    folder = tmp_path_factory.mktemp("expected-json-deck10")
    expected = fp14_jobs.expect(fp14_jobs.JOBS["json"], paths, {}, folder)
    case = {"paths": paths, "expected_dir": str(folder), "expected": expected}
    code, _, row = harness([{"kind": "reorder", "phase": "block"}], job=("json", case))
    assert code == 1 and row["status"] == "invalid", row["reason"]
    assert "deck" in row["reason"]


def _small_case(name, staged, folder):
    root, manifest = staged
    source = "template20" if name == "fill_template" else "deck10"
    paths = fp14_fixtures.input_paths(manifest, root, source)
    expected = fp14_jobs.expect(fp14_jobs.JOBS[name], paths, {}, folder)
    return {"paths": paths, "expected_dir": str(folder), "expected": expected}


@pytest.mark.parametrize(
    "name, kind, word",
    [
        ("extract_media", "unwritten", "malformed"),
        ("json", "truncated", "malformed"),
        ("fill_template", "garbled", "side"),
    ],
)
def test_a_missing_or_malformed_output_voids_the_row(
    harness, staged, tmp_path_factory, name, kind, word
):
    case = _small_case(name, staged, tmp_path_factory.mktemp(f"expected-{kind}"))
    code, _, row = harness([{"kind": kind, "phase": "block"}], job=(name, case))
    assert code == 1 and row["status"] == "invalid", row["reason"]
    assert word in row["reason"]


def test_a_verifier_that_could_not_run_leaves_the_row_incomplete(harness, expectations):
    paths, folder, expected = expectations("fill_template")
    case = {"paths": paths, "expected_dir": str(folder), "expected": expected}
    code, _, row = harness(
        [{"kind": "oom", "phase": "verify"}], job=("fill_template", case)
    )
    assert code == 1 and row["status"] == "incomplete", row["reason"]
    assert "MemoryError" in row["reason"]


@pytest.fixture
def blind_poller(monkeypatch):
    """The watcher never sees the spike, as when it rises and falls between two looks."""
    monkeypatch.setattr(fp14_watch, "footprint", lambda pid: 0)
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "300")


@pytest.mark.parametrize("phase", ["block", "verify"])
def test_a_memory_spike_the_poller_missed_voids_the_row(
    harness, expectations, blind_poller, phase
):
    job = None
    if phase == "verify":
        paths, folder, expected = expectations("fill_template")
        case = {"paths": paths, "expected_dir": str(folder), "expected": expected}
        job = ("fill_template", case)
    code, _, row = harness([{"kind": "spike", "phase": phase}], job=job)
    assert code == 1 and row["status"] == "invalid", row["reason"]
    assert "INVALID-memory" in row["reason"]


def _spawning(code: str) -> list:
    return [sys.executable, "-I", "-c", code]


def test_the_watcher_kills_a_grandchild_over_the_ceiling_without_ps(monkeypatch):
    def refuse(root):
        raise AssertionError("the watcher listed the processes with ps")

    monkeypatch.setattr(memory_cap, "processes", refuse)
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "200")
    grandchild = "import time; held = b'x' * (400 << 20); time.sleep(60)"
    found = fp14_watch.run(
        _spawning(
            "import subprocess, sys; "
            f"subprocess.run([sys.executable, '-c', {grandchild!r}])"
        ),
        40,
    )
    assert found.kind == "memory" and "MiB" in found.why, found
    assert found.seconds < 30


def test_a_child_without_a_high_water_mark_is_invalid_memory(monkeypatch):
    real = os.wait4

    def blank(pid, options):
        done, status, _ = real(pid, options)
        return done, status, types.SimpleNamespace(ru_maxrss=0)

    monkeypatch.setattr(os, "wait4", blank)
    assert fp14_watch.run(_spawning("pass"), 30).kind == "invalid-memory"


@pytest.mark.parametrize("name", ["child_peak_bytes", "lifetime_peak_bytes"])
@pytest.mark.parametrize("value", [None, 0, 1537 << 20])
def test_a_sample_without_a_sound_memory_mark_is_invalid_memory(name, value):
    row = {"key": "k", "job": "parse", "expected_digest": "d"}
    sample = _sample("C", 0, row)
    assert fp14_run.sample_problem(sample, row=row, reps=1) == ("", "")
    sample[name] = value
    kind, why = fp14_run.sample_problem(sample, row=row, reps=1)
    assert kind == "memory" and "INVALID-memory" in why


def test_a_builder_over_the_ceiling_stages_nothing(tmp_path, blind_poller, monkeypatch):
    builder = tmp_path / "fp14_builder.py"
    builder.write_text("held = b'x' * (420 << 20)\ndel held\nprint('{}')\n")
    monkeypatch.setattr(fp14_fixtures, "SCRIPT", builder)
    with pytest.raises(RuntimeError, match="invalid-memory"):
        fp14_fixtures.stage(tmp_path / "out", ["deck10"], sys.executable)


def _busy_after(blocks):
    """The load is quiet when each worker starts and high when one in `blocks` ends."""

    class Excursion(fp14_run.Workers):
        def sample(self, python, side, row, case, phase, block, *args, **kwargs):
            readings = iter([0.1, 3.5 if phase == "block" and block in blocks else 0.1])
            self.load = lambda: next(readings)
            return super().sample(
                python, side, row, case, phase, block, *args, **kwargs
            )

    return Excursion


def test_a_load_excursion_makes_its_block_ineligible_and_resumable(harness):
    code, first, row = harness(workers=_busy_after({2}))
    assert code == 1 and row["status"] == "incomplete", row["reason"]
    assert "load 3.50" in row["reason"]
    assert (row["attempted"], row["verified"]) == (5, 5)
    assert not row["blocks"][2].get("verified")
    code, _, resumed = harness(name="r2.json", after=[first])
    assert code == 0 and [b["index"] for b in resumed["blocks"]] == [2]
    assert resumed["verified"] == 6


def test_a_machine_that_stays_busy_stops_the_row(harness):
    code, _, row = harness(workers=_busy_after(set(range(6))))
    assert code == 1 and row["status"] == "incomplete"
    assert len(row["blocks"]) == fp14_run.FAILED_BLOCKS_IN_A_ROW
    assert (row["attempted"], row["verified"]) == (0, 0)


@pytest.mark.parametrize("kind, status", [("wrong", "invalid"), ("fail", "incomplete")])
def test_a_failing_b_preflight_blocks_the_row_and_drops_no_side(harness, kind, status):
    row = harness([{"kind": kind, "phase": "preflight", "side": "B"}], preflight=True)
    assert row["sides"] == "ABC" and not row["unavailable"]
    assert row["blocked"]["status"] == status, row["blocked"]
    assert "side B" in row["blocked"]["reason"]


def test_only_thumbnail_and_the_slide_jobs_may_declare_a_gap():
    gaps = {name for name, job in fp14_jobs.JOBS.items() if job.sides != "ABC"}
    assert gaps == {"thumbnail"}
    assert set(fp14_jobs.GAP_ELIGIBLE) == {
        "thumbnail",
        "select_slides",
        "split",
        "merge",
    }


def test_an_existing_receipt_is_never_overwritten(harness, tmp_path):
    (tmp_path / "r.json").write_text("prior")
    with pytest.raises(fp14_run.Refused, match="overwrite"):
        harness()
    assert (tmp_path / "r.json").read_text() == "prior"


# ---- the matrix and the identities


def test_the_release_matrix_is_balanced_on_both_interpreters():
    rows = fp14_run.matrix()
    assert rows == fp14_run.matrix()
    by_group = {}
    for row in rows:
        by_group.setdefault((row["group"], row["lane"]), []).append(row)
    assert {k: len(v) for k, v in by_group.items()} == {
        (group, lane): count
        for lane in ("3.13", "3.9")
        for group, count in (
            ("headline", 20),
            ("scale", 6),
            ("corpus", 24),
            ("supplemental", 1),
        )
    }
    for row in rows:
        wanted = 6 if row["group"] == "corpus" else 30
        assert row["blocks"] == len(row["orders"]) == wanted
        sides = row["sides"]
        assert sides == ("AC" if row["job"] == "thumbnail" else "ABC")
        for position in range(len(sides)):
            counts = [sum(o[position] == s for o in row["orders"]) for s in sides]
            assert counts == [wanted // len(sides)] * len(sides)
    assert len({tuple(row["orders"]) for row in rows}) > 1
    assert fp14_run.is_official(("3.13", "3.9"), None, fp14_run.GROUPS, 12, None)
    assert not fp14_run.is_official(("3.13",), None, fp14_run.GROUPS, 12, None)
    assert not fp14_run.is_official(("3.13", "3.9"), None, fp14_run.GROUPS, 12, 6)


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"blocks": 0}, "0 blocks"),
        ({"blocks": -3}, "-3 blocks"),
        ({"jobs": ["nothing"]}, "unknown"),
        ({"groups": ()}, "no row"),
        ({"jobs": ["text"], "groups": ("scale",)}, "no row"),
    ],
)
def test_an_empty_or_nonpositive_selection_is_refused(kwargs, message):
    with pytest.raises(fp14_run.Refused, match=message):
        fp14_run.matrix(**kwargs)


def _identities():
    interpreter = {
        "version": "3.13.1",
        "minor": "3.13",
        "build": ["main", "x"],
        "compiler": "clang",
        "base_prefix": "/p",
        "gil": True,
        "lxml": False,
        "pptx": None,
        "rusty_pptx": None,
    }
    oracle = dict(interpreter, lxml=True, pptx={"version": "1.0.2", "origin": "/o"})
    candidate = dict(
        interpreter,
        rusty_pptx={
            "origin": "/c/site-packages/rusty_pptx/__init__.py",
            "native": "/c/site-packages/rusty_pptx/_native.so",
            "native_sha256": "n" * 64,
            "payload_sha256": "p" * 64,
            "source_hash": "s" * 64,
            "profile": "release",
            "opt_level": "3",
            "test_hooks": False,
        },
    )
    wheel = {
        "name": "w.whl",
        "natives": {"rusty_pptx/_native.so": "n" * 64},
        "payload_sha256": "p" * 64,
    }
    return oracle, candidate, wheel


@pytest.mark.parametrize(
    "side, field, value, message",
    [
        ("library", "source_hash", "t" * 64, "stale wheel"),
        ("library", "native_sha256", "m" * 64, "not the one in"),
        ("library", "payload_sha256", "q" * 64, "file for file"),
        ("library", "profile", "debug", "release build"),
        ("library", "test_hooks", True, "test hooks"),
        ("library", "native", "/src/rusty_pptx/_native.so", "site-packages"),
        ("candidate", "pptx", {"version": "1.0.2"}, "has python-pptx"),
        ("candidate", "version", "3.13.2", "differ in version"),
        ("candidate", "gil", False, "free-threaded"),
        ("oracle", "pptx", {"version": "1.0.1"}, "1.0.2"),
        ("oracle", "minor", "3.12", "not 3.13"),
    ],
)
def test_a_stale_or_mixed_identity_is_refused(side, field, value, message):
    oracle, candidate, wheel = _identities()
    assert fp14_run.identity_problems("3.13", oracle, candidate, wheel, "s" * 64) == []
    target = {
        "oracle": oracle,
        "candidate": candidate,
        "library": candidate["rusty_pptx"],
    }[side]
    target[field] = value
    problems = fp14_run.identity_problems("3.13", oracle, candidate, wheel, "s" * 64)
    assert any(message in p for p in problems), problems


_DRIVER = """
import subprocess, sys, time
from pathlib import Path
sys.path.append(__REPO__)
from bench import fp14_run

with fp14_run.owned_scratch(Path(sys.argv[1]), need=0) as scratch:
    (scratch / "deck.pptx").write_bytes(b"deck")
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(scratch / "fp14_c")]
    )
    print(scratch, child.pid, flush=True)
    time.sleep(60)
"""


def _alive(pid: int) -> bool:
    listed = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    return bool(listed) and not listed.startswith("Z")


@pytest.mark.skipif(sys.platform == "win32", reason="FP14 runs on macOS and Linux")
@pytest.mark.parametrize("number", [signal.SIGTERM, getattr(signal, "SIGKILL", 9)])
def test_killing_the_controller_deletes_its_decks_and_workers(tmp_path, number):
    driver = tmp_path / "driver.py"
    driver.write_text(_DRIVER.replace("__REPO__", repr(str(REPO))))
    parent = tmp_path / "scratch"
    parent.mkdir()
    process = subprocess.Popen(
        [sys.executable, str(driver), str(parent)],
        stdout=subprocess.PIPE,
        text=True,
    )
    child = None
    try:
        folder, pid = process.stdout.readline().split()
        child = int(pid)
        assert (Path(folder) / "deck.pptx").exists() and _alive(child)
        process.send_signal(number)
        process.wait(timeout=30)
        for _ in range(300):
            if not Path(folder).exists() and not _alive(child):
                break
            time.sleep(0.1)
        assert not Path(folder).exists() and not _alive(child)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if child is not None and _alive(child):
            os.kill(child, signal.SIGKILL)


_STOPPING_VERIFIER = """
import sys, time
from pathlib import Path
sys.path.append(__REPO__)
from bench import fast_fill, fp14_worker


def stalled(folder, *args):
    assert list(Path(folder).glob("*.pptx")), "nothing was copied"
    Path(__MARKER__).write_text("verifying")
    time.sleep(60)


fast_fill.verify = stalled
sys.exit(fp14_worker.main())
"""

_VERIFY_DRIVER = """
import json, sys
from pathlib import Path
sys.path.append(__REPO__)
from bench import fp14_run

case, worker, parent = json.loads(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
with fp14_run.owned_scratch(parent, need=0) as scratch:
    fp14_run.Workers(scratch, worker=worker, load=lambda: 0.0).call(
        sys.executable,
        "A",
        {"mode": "sample", "job": "fill_template", "reps": 1, "preimport": [],
         "verified": [], **case},
        120,
    )
"""

_STALLED_BUILDER = """
import sys, time
from pathlib import Path
folder = Path(sys.argv[2])
folder.mkdir(parents=True, exist_ok=True)
(folder / "partial.pptx").write_bytes(b"half a deck")
Path(__MARKER__).write_text("building")
time.sleep(60)
"""

_STAGE_DRIVER = """
import sys
from pathlib import Path
sys.path.append(__REPO__)
from bench import fp14_fixtures, fp14_run

fp14_fixtures.SCRIPT = Path(sys.argv[1])
fp14_run.main(
    ["--stage", sys.argv[2], "--jobs", "fill_template", "--groups", "headline",
     "--lane", f"3.13:{sys.executable}:{sys.executable}"]
)
"""


def _interrupt_when(marker: Path, command: list, number: int, env: dict) -> None:
    process = subprocess.Popen(command, env=env, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(600):
            if marker.exists() or process.poll() is not None:
                break
            time.sleep(0.05)
        assert marker.exists(), process.stderr.read() if process.poll() else "slow"
        process.send_signal(number)
        process.wait(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stderr.close()
    time.sleep(0.5)


def _scripts(tmp_path, **sources) -> dict:
    out = {}
    for name, source in sources.items():
        out[name] = tmp_path / f"fp14_{name}.py"
        text = source.replace("__REPO__", repr(str(REPO)))
        out[name].write_text(text.replace("__MARKER__", repr(str(tmp_path / "marker"))))
    return out


@pytest.mark.skipif(sys.platform == "win32", reason="FP14 runs on macOS and Linux")
@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_interrupting_a_real_verification_leaves_no_deck(
    expectations, tmp_path, number
):
    paths, folder, expected = expectations("fill_template")
    case = {
        "paths": paths,
        "expected_dir": str(folder),
        "expected": {"sections": expected["sections"]},
    }
    made = _scripts(tmp_path, worker=_STOPPING_VERIFIER, driver=_VERIFY_DRIVER)
    parent, system = tmp_path / "scratch", tmp_path / "system-tmp"
    parent.mkdir()
    system.mkdir()
    _interrupt_when(
        tmp_path / "marker",
        [sys.executable, str(made["driver"]), json.dumps(case)]
        + [str(made["worker"]), str(parent)],
        number,
        {**os.environ, "TMPDIR": str(system), "RUSTY_PPTX_MEMORY_MB": "1536"},
    )
    assert list(parent.iterdir()) == []
    assert list(system.rglob("*.pptx")) == []


@pytest.mark.skipif(sys.platform == "win32", reason="FP14 runs on macOS and Linux")
@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_interrupting_a_stage_build_publishes_nothing(tmp_path, number):
    made = _scripts(tmp_path, builder=_STALLED_BUILDER, driver=_STAGE_DRIVER)
    folder = tmp_path / "out" / "staged"
    folder.parent.mkdir()
    _interrupt_when(
        tmp_path / "marker",
        [sys.executable, str(made["driver"]), str(made["builder"]), str(folder)],
        number,
        {**os.environ, "RUSTY_PPTX_MEMORY_MB": "1536"},
    )
    assert list(folder.parent.iterdir()) == []


def test_prepare_then_smoke_through_the_command_line(tmp_path, monkeypatch, capsys):
    import pptx

    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "1536")
    monkeypatch.setattr(protocol, "MIN_TIMED_SECONDS", 0.001)
    monkeypatch.setattr(protocol, "CALIBRATION_REPS", 1)
    monkeypatch.setattr(protocol, "WARMUPS", 1)
    (tmp_path / "plants.json").write_text("[]")
    stub = tmp_path / "fp14_stub_worker.py"
    stub.write_text(_STUB.replace("__REPO__", repr(str(REPO))), encoding="utf-8")

    class Stubbed(fp14_run.Workers):
        def __init__(self, scratch, deadline=None):
            super().__init__(scratch, stub, deadline, load=lambda: 0.0)

    identity = {
        "3.13": {
            "oracle_python": sys.executable,
            "candidate_python": sys.executable,
            "oracle": {"pptx": {"origin": pptx.__file__}},
            "candidate": {
                "rusty_pptx": {"origin": "/not-imported", "source_hash": "s"}
            },
        }
    }
    monkeypatch.setattr(fp14_run, "Workers", Stubbed)
    monkeypatch.setattr(fp14_run, "lane_identities", lambda *args: identity)
    wheel = tmp_path / "rusty_pptx-0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as package:
        package.writestr("rusty_pptx/_native.so", b"native")
    parent = tmp_path / "scratch"
    parent.mkdir()
    plan, out = tmp_path / "plan.json", tmp_path / "receipt.json"
    staged = tmp_path / "staged"
    scratch = ["--scratch", str(parent)]

    code = fp14_run.main(
        ["--prepare", "--plan", str(plan), "--wheel", str(wheel)]
        + ["--staged", str(staged)]
        + ["--lane", f"3.13:{sys.executable}:{sys.executable}"]
        + ["--jobs", "fill_template", "--groups", "headline", "--blocks", "2"]
        + ["--no-corpus", *scratch]
    )
    assert code == 0, capsys.readouterr()
    frozen = json.loads(plan.read_text())
    (row,) = frozen["rows"]
    assert not frozen["official"] and "blocked" not in row and row["sides"] == "ABC"
    assert frozen["fixtures"]["template20"]["files"][0]["sha256"]

    assert (staged / "fixtures" / "template20" / "template20.pptx").is_file()

    def refuse(*args, **kwargs):
        raise AssertionError("an official run built or expected something")

    monkeypatch.setattr(fp14_fixtures, "stage", refuse)
    smoke = ["--plan", str(plan), "--out", str(out), "--staged", str(staged), *scratch]
    assert fp14_run.main(["--official", "--deadline", "23:59", *smoke]) == 2
    assert not out.exists()
    assert fp14_run.main(["--smoke", *smoke]) == 0, out.read_text()[-3000:]
    receipt = json.loads(out.read_text())
    assert receipt["diagnostic"] and "expected" not in receipt["plan"]
    assert receipt["rows"][row["key"]]["verified"] == 2
    assert list(parent.iterdir()) == []

    with monkeypatch.context() as moved:
        elsewhere = dict(fp14_run.host_identity(), power="Battery")
        moved.setattr(fp14_run, "host_identity", lambda: elsewhere)
        refused = ["--smoke", *smoke[:2], "--staged", str(staged), *scratch]
        assert fp14_run.main([*refused, "--out", str(tmp_path / "z")]) == 2
        assert "host" in capsys.readouterr().err
        assert not (tmp_path / "z").exists()

    deck = staged / "fixtures" / "template20" / "template20.pptx"
    original = deck.read_bytes()
    deck.write_bytes(original + b"\0")
    again = ["--smoke", *smoke[:2], "--staged", str(staged), *scratch]
    assert fp14_run.main([*again, "--out", str(tmp_path / "y")]) == 2
    assert "staged" in capsys.readouterr().err
    deck.write_bytes(original)

    frozen["runner"]["bench/fp14_jobs.py"] = "0" * 64
    plan.write_text(json.dumps(frozen))
    assert fp14_run.main([*again, "--out", str(tmp_path / "x")]) == 2
    assert "runner changed" in capsys.readouterr().err


def test_the_documented_standalone_stage_command_parses_and_stages(tmp_path):
    folder = tmp_path / "staged"
    done = subprocess.run(
        [sys.executable, "-m", "bench.fp14_run", "--stage", str(folder)]
        + ["--lane", f"3.13:{sys.executable}:{sys.executable}"]
        + ["--jobs", "fill_template", "--groups", "headline"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert (folder / "manifest.json").is_file()
    assert (folder / "template20" / "template20.pptx").is_file()


# ---- the report

MIB = 2**20
TIMES = {"A": 2_000_000_000, "B": 500_000_000, "C": 100_000_000}
PEAKS = {"A": 200 * MIB, "B": 100 * MIB, "C": 50 * MIB}


def _sample(side, at, row):
    return {
        "side": side,
        "block": at,
        "row": row["key"],
        "job": row["job"],
        "phase": "block",
        "status": "ok",
        "digest": "d",
        "mismatches": [],
        "problems": [],
        "foreign": [],
        "imported_while_timed": [],
        "origins": {},
        "wall_ns": [TIMES[side]],
        "cpu_ns": [TIMES[side]],
        "peak_rss_bytes": PEAKS[side],
        "child_peak_bytes": 60 * MIB,
        "lifetime_peak_bytes": 60 * MIB,
        "reps": 1,
        "load": [0.5, 0.5],
    }


def _receipt(rows=None, corpus=None, diagnostic=False, plan_sha="p"):
    rows = rows if rows is not None else fp14_report.family()
    rows = [dict(row, expected_digest="d") for row in rows]
    records = {
        row["key"]: {
            "status": "complete",
            "reason": "",
            "reps": {side: 1 for side in row["sides"]},
            "blocks": [
                {
                    "index": at,
                    "order": order,
                    "verified": True,
                    "samples": {side: _sample(side, at, row) for side in order},
                }
                for at, order in enumerate(row["orders"])
            ],
        }
        for row in rows
    }
    return {
        "kind": "fp14-receipt",
        "schema": 1,
        "diagnostic": diagnostic,
        "plan_sha256": plan_sha,
        "plan": {
            "rows": rows,
            "settings": fp14_run.run_settings(),
            "runner": fp14_run.runner_hashes(),
            "host": dict(HOST),
            "corpus": corpus,
            "environment": {"os": "macOS-26.0-arm64"},
            "wheel": {"name": "w.whl", "sha256": "h"},
            "source_hash": "s",
            "lanes": {
                lane: {
                    "candidate": {"version": f"{lane}.1 (main)"},
                    "oracle": {"pptx": {"version": "1.0.2"}},
                }
                for lane in ("3.13", "3.9")
            },
        },
        "host": dict(HOST),
        "invocation": {"started": "now", "ended": "later"},
        "finished": True,
        "stopped": "",
        "rows": records,
    }


@pytest.fixture
def few_resamples(monkeypatch):
    monkeypatch.setattr(protocol, "BOOTSTRAP_RESAMPLES", 400)


def _dispositions(receipt):
    summary = fp14_report.summarise([receipt])["macOS-arm64"]
    return {job: v["disposition"] for job, v in summary["dispositions"].items()}


def _report(tmp_path, *receipts):
    paths = []
    for at, receipt in enumerate(receipts):
        paths.append(str(tmp_path / f"receipt{at}.json"))
        Path(paths[-1]).write_text(json.dumps(receipt))
    page = tmp_path / "page.md"
    page.unlink(missing_ok=True)
    return fp14_report.main([*paths, "--markdown", str(page)]), page


def test_every_job_passes_only_with_the_whole_family(tmp_path, few_resamples):
    code, page = _report(tmp_path, _receipt())
    assert code == 0 and "REMOVE" not in page.read_text()
    assert set(_dispositions(_receipt()).values()) == {"PASS"}
    only = [r for r in fp14_report.family() if r["lane"] == "3.13"]
    assert set(_dispositions(_receipt(only)).values()) == {"UNPROVEN"}


@pytest.mark.parametrize("field, value", [("arch", "x86_64"), ("system", "Linux")])
def test_only_the_macos_arm64_cohort_carries_a_release_disposition(
    tmp_path, few_resamples, field, value
):
    receipt = _receipt()
    receipt["host"] = receipt["plan"]["host"] = dict(HOST, **{field: value})
    code, page = _report(tmp_path, receipt)
    (cohort,) = fp14_report.summarise([receipt]).values()
    assert code == 1 and cohort["dispositions"] == {}
    assert "PASS" not in page.read_text()


@pytest.mark.parametrize(
    "message, mutate",
    [
        ("another host", lambda r: r.update(host=dict(HOST, power="Battery"))),
        ("another host", lambda r: r.pop("host")),
        (
            "harness code",
            lambda r: r["plan"]["runner"].update({"tests/fast/oracle_tree.py": "0"}),
        ),
        ("protocol", lambda r: r["plan"]["settings"].update(max_load=8.0)),
    ],
)
def test_a_receipt_of_other_measurement_conditions_is_refused(
    tmp_path, capsys, few_resamples, message, mutate
):
    receipt = _receipt()
    mutate(receipt)
    code, _ = _report(tmp_path, receipt)
    assert code == 2 and message in capsys.readouterr().err


def _imported(path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            package = path.relative_to(REPO).parts[: -node.level] if node.level else ()
            module = ".".join([*package, *filter(None, [node.module])])
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                if called == "reference_module":
                    yield f"tests.fast.{first.value}"
                elif called == "import_module":
                    yield first.value


def test_every_file_the_harness_can_execute_is_frozen():
    todo = sorted((REPO / "bench").glob("fp14_*.py"))
    reached = set(todo)
    while todo:
        path = todo.pop()
        for name in _imported(path):
            relative = name.replace(".", "/") + ".py"
            for found in (REPO / relative, REPO / "tests" / "fast" / relative):
                if found.is_file() and found not in reached:
                    reached.add(found)
                    todo.append(found)
    names = {path.relative_to(REPO).as_posix() for path in reached}
    assert {"tests/fast/oracle_tree.py", "tests/child_watch.py"} <= names
    assert names - set(fp14_run.runner_hashes()) == {"bench/fp14_text.py"}


def test_a_measured_miss_removes_only_its_job(tmp_path, few_resamples):
    receipt = _receipt()
    for block in receipt["rows"]["3.9/parse/deck300"]["blocks"]:
        block["samples"]["C"]["wall_ns"] = [TIMES["A"] // 5]
    for block in receipt["rows"]["3.13/split/deck300"]["blocks"]:
        block["samples"]["C"]["peak_rss_bytes"] = PEAKS["A"] + MIB
    found = _dispositions(receipt)
    assert {job for job, d in found.items() if d != "PASS"} == {"parse", "split"}
    assert found["parse"] == found["split"] == "REMOVE FROM RELEASE"
    code, page = _report(tmp_path, receipt)
    assert code == 1 and "3.9/parse/deck300: 5×" in page.read_text()


def test_a_hypothesis_holm_blocked_is_unproven_and_the_one_that_stopped_it_missed(
    few_resamples,
):
    """Ten of thirty blocks under the floor give p = 0.049: over the 0.025 of its own step
    for the first such row, under the 0.05 of its own step for the second."""
    receipt = _receipt()
    for key in ("3.13/parse/deck300", "3.13/json/deck300"):
        for block in receipt["rows"][key]["blocks"]:
            factor = 5 if block["index"] < 10 else 20
            block["samples"]["C"]["wall_ns"] = [TIMES["A"] // factor]
    summary = fp14_report.summarise([receipt])["macOS-arm64"]
    first = summary["gates"]["3.13/parse/deck300"]["time"]
    second = summary["gates"]["3.13/json/deck300"]["time"]
    assert first["status"] == "missed"
    assert second["status"] == "unproven" and "Holm" in second["reason"]
    assert first["bound"] == second["bound"] == pytest.approx(5.0)
    found = {job: v["disposition"] for job, v in summary["dispositions"].items()}
    assert (found["parse"], found["json"]) == ("REMOVE FROM RELEASE", "UNPROVEN")


def test_a_missing_block_or_a_diagnostic_run_proves_nothing(few_resamples):
    receipt = _receipt()
    record = receipt["rows"]["3.13/search/batch100"]
    del record["blocks"][7]["verified"]
    record["status"], record["reason"] = "incomplete", "block 7: side C failed"
    summary = fp14_report.summarise([receipt])["macOS-arm64"]
    assert summary["dispositions"]["search"]["disposition"] == "UNPROVEN"
    assert summary["rows"]["3.13/search/batch100"]["ratios"] == {}
    assert summary["rows"]["3.13/search/batch100"]["verified"] == 29
    assert set(_dispositions(_receipt(diagnostic=True)).values()) == {"UNPROVEN"}


def test_a_wrong_row_prints_no_number(tmp_path, few_resamples):
    receipt = _receipt()
    record = receipt["rows"]["3.13/diff/deck300+edited"]
    record["status"], record["reason"] = "invalid", "block 3: side C: ['moved']"
    summary = fp14_report.summarise([receipt])["macOS-arm64"]
    numbers = summary["rows"]["3.13/diff/deck300+edited"]
    assert numbers["sides"] == numbers["ratios"] == {}
    assert summary["dispositions"]["diff"]["disposition"] == "INVALID"
    code, page = _report(tmp_path, receipt)
    table = page.read_text().split("#### CPython 3.13 · deck300+edited")[1]
    assert code == 1
    assert table.split("\n")[4].count("—") == 12


INCONSISTENT = {
    "repetitions overstated": {"reps": 100},
    "repetitions off the frozen count": {
        "reps": 2,
        "wall_ns": [TIMES["C"]] * 2,
        "cpu_ns": [TIMES["C"]] * 2,
    },
    "no cpu reading": {"cpu_ns": []},
    "a zero reading": {"wall_ns": [0]},
    "too short": {"wall_ns": [1_000_000]},
    "no peak": {"peak_rss_bytes": 0},
    "a timed import": {"imported_while_timed": ["colorsys"]},
    "a foreign module": {"foreign": ["pptx"]},
    "3 GiB held": {"lifetime_peak_bytes": 3 << 30},
    "no child mark": {"child_peak_bytes": 0},
    "a busy end": {"load": [0.5, 3.5]},
    "no load": {"load": []},
    "another answer": {"digest": "e"},
    "another row": {"row": "3.9/parse/deck300"},
    "another side": {"side": "B"},
}


@pytest.mark.parametrize("kind", INCONSISTENT)
def test_a_verified_block_with_inconsistent_raw_evidence_is_refused(
    tmp_path, capsys, few_resamples, kind
):
    receipt = _receipt()
    record = receipt["rows"]["3.13/parse/deck300"]
    change = INCONSISTENT[kind]
    if kind == "repetitions overstated":
        record["reps"]["C"] = 100
    for block in record["blocks"]:
        block["samples"]["C"].update(change)
    code, page = _report(tmp_path, receipt)
    assert code == 2 and not page.exists(), kind
    assert "3.13/parse/deck300" in capsys.readouterr().err


def test_the_report_refuses_a_row_that_dropped_a_required_side(
    tmp_path, capsys, few_resamples
):
    rows = [dict(r) for r in fp14_report.family()]
    row = next(r for r in rows if r["key"] == "3.13/parse/deck300")
    row["sides"] = "AC"
    row["orders"] = fp14_run.row_orders("AC", row["blocks"], row["key"])
    code, page = _report(tmp_path, _receipt(rows))
    assert code == 2 and not page.exists()
    assert "3.13/parse/deck300" in capsys.readouterr().err


@pytest.mark.parametrize(
    "where, status, disposition",
    [
        ("receipt", "wrong", "INVALID"),
        ("receipt", "memory", "INVALID"),
        ("receipt", "error", "UNPROVEN"),
        ("plan", "wrong", "INVALID"),
        ("plan", "error", "UNPROVEN"),
    ],
)
def test_the_report_judges_a_b_preflight_from_its_record(
    few_resamples, where, status, disposition
):
    key = "3.13/parse/deck300"
    receipt = _receipt()
    sample = {"side": "B", "status": status}
    if where == "receipt":
        receipt["rows"][key]["preflight"] = {"B": sample}
    else:
        next(r for r in receipt["plan"]["rows"] if r["key"] == key)["preflight"] = {
            "B": sample
        }
    summary = fp14_report.summarise([receipt])["macOS-arm64"]
    assert summary["gates"][key]["disposition"] == disposition


def _tamper(kind):
    first, second = _receipt(), _receipt()
    row = first["rows"]["3.13/parse/deck300"]
    if kind == "the same blocks twice":
        return [first, second]
    if kind == "two plans":
        return [first, _receipt(plan_sha="q")]
    if kind == "a diagnostic receipt":
        return [first, _receipt(diagnostic=True)]
    if kind == "a block listed twice":
        row["blocks"].append(row["blocks"][0])
    if kind == "a side missing":
        del row["blocks"][0]["samples"]["B"]
    if kind == "an order off schedule":
        row["blocks"][0]["order"] = row["blocks"][0]["order"][::-1]
    if kind == "a wrong sample called verified":
        row["blocks"][0]["samples"]["C"]["mismatches"] = ["slide:1"]
    return [first]


@pytest.mark.parametrize(
    "kind",
    [
        "the same blocks twice",
        "two plans",
        "a diagnostic receipt",
        "a block listed twice",
        "a side missing",
        "an order off schedule",
        "a wrong sample called verified",
    ],
)
def test_receipts_that_cannot_be_combined_are_refused(tmp_path, kind, capsys):
    code, page = _report(tmp_path, *_tamper(kind))
    assert code == 2 and not page.exists()
    assert "refused" in capsys.readouterr().err


def test_the_corpus_mean_is_withheld_unless_every_deck_is_verified(few_resamples):
    rows = fp14_run.matrix(groups=("corpus",), corpus=2)
    frozen = {"selected": [{}, {}], "eligible": {"poi": 5}}
    receipt = _receipt(rows, frozen)
    faster = receipt["rows"]["3.13/parse/corpus-01"]
    faster["reps"]["C"] = 4
    for block in faster["blocks"]:
        sample = block["samples"]["C"]
        sample["reps"] = 4
        sample["wall_ns"] = sample["cpu_ns"] = [TIMES["A"] // 80] * 4
    broken = receipt["rows"]["3.9/json/corpus-00"]
    broken["status"], broken["reason"] = "invalid", "wrong"
    entries = {
        (e["lane"], e["job"]): e
        for e in fp14_report.summarise([receipt])["macOS-arm64"]["corpus"]
    }
    assert entries["3.13", "parse"]["ratios"]["C"]["time"] == pytest.approx(
        (1 / 20 * 1 / 80) ** 0.5
    )
    assert entries["3.9", "json"]["ratios"] == {}
    assert (entries["3.9", "json"]["verified"], entries["3.9", "json"]["eligible"]) == (
        1,
        5,
    )


def test_a_row_with_no_timed_block_is_unavailable_not_zero(tmp_path, few_resamples):
    key = "3.13/json/deck5000"
    receipt = _receipt()
    receipt["rows"][key] = {
        "status": "invalid",
        "reason": "side A: INVALID-memory: high-water mark 1628 MiB, ceiling 1536 MiB",
        "reps": {},
        "blocks": [],
    }
    code, page = _report(tmp_path, receipt)
    (line,) = [
        found
        for found in page.read_text("utf-8").splitlines()
        if found.startswith("| json | INVALID |")
    ]
    assert code == 1 and "0×" not in line
    assert (
        f"{key}: {fp14_report.TEXT['unavailable']} — "
        f"{fp14_report.TEXT['a_over_ceiling']}: high-water mark 1628 MiB, "
        "ceiling 1536 MiB |"
    ) in line


def test_the_report_words_a_declared_gap_as_the_job_does_now(tmp_path, few_resamples):
    receipt = _receipt()
    key = "3.13/thumbnail/media"
    row = next(r for r in receipt["plan"]["rows"] if r["key"] == key)
    row["unavailable"] = {"B": "the words the plan froze"}
    _, page = _report(tmp_path, receipt)
    text = page.read_text("utf-8")
    now = fp14_jobs.JOBS["thumbnail"].unavailable["B"]
    assert f"- `{key}`: B — {now}\n" in text
    assert "the words the plan froze" not in text


def test_the_results_table_lists_every_headline_job_passed_or_not(few_resamples):
    receipt = _receipt()
    receipt["invocation"]["started"] = "2026-01-02T03:04:05+00:00"
    for block in receipt["rows"]["3.9/parse/deck300"]["blocks"]:
        block["samples"]["C"]["wall_ns"] = [TIMES["A"] // 5]
    body = fp14_report.results(fp14_report.summarise([receipt]))
    for job in fp14_jobs.HEADLINE:
        assert len(re.findall(rf"(?m)^\| {job}(?: \([^|]*\))? \|", body)) == 2, job
    removed = fp14_report.TEXT["verdict_REMOVE FROM RELEASE"]
    assert f"\n| parse | deck300 | 4.0x | 5.0x | 0.25 | {removed} |\n" in body
    assert f"\n- parse ({removed}): 3.9/parse/deck300: " in body
    assert "2026-01-02" in body


def test_the_generated_section_is_the_only_part_of_a_page_replaced(tmp_path):
    page = tmp_path / "page.md"
    page.write_text(f"kept\n{fp14_report.START}\nold\n{fp14_report.END}\nalso kept\n")
    fp14_report.write_markdown(page, "new\n")
    assert page.read_text() == (
        f"kept\n{fp14_report.START}\nnew\n{fp14_report.END}\nalso kept\n"
    )
    page.write_text("hand written")
    with pytest.raises(fp14_run.Refused):
        fp14_report.write_markdown(page, "new\n")
    assert page.read_text() == "hand written"


def _as_passing(receipt):
    """The surviving samples of a run, given numbers that clear both floors."""
    for record in receipt["rows"].values():
        record["reps"] = {side: 1 for side in "ABC"}
        for block in record["blocks"]:
            for side, sample in block["samples"].items():
                if sample["status"] == "ok":
                    sample["wall_ns"] = [TIMES[side]]
                    sample["cpu_ns"] = [TIMES[side]]
                    sample["reps"] = 1
                    sample["peak_rss_bytes"] = PEAKS[side]
    return receipt


@pytest.mark.parametrize(
    "plants, disposition",
    [
        ([], "PASS"),
        (
            [
                {"kind": "fail", "phase": "block", "side": "B", "block": 1},
                {"kind": "fail", "phase": "block", "side": "C", "block": 3},
            ],
            "UNPROVEN",
        ),
        ([{"kind": "wrong", "phase": "block", "block": 29}], "INVALID"),
    ],
)
def test_a_real_run_with_a_planted_fault_cannot_pass_the_gate(
    harness, few_resamples, plants, disposition
):
    key = "3.13/parse/deck300"
    _, receipt, _ = harness(plants, blocks=30, key=key)
    summary = fp14_report.summarise([_as_passing(receipt)])["macOS-arm64"]
    assert summary["gates"][key]["disposition"] == disposition


class _Timed(fp14_run.Workers):
    """No processes: every repetition takes what `ms(phase, rep, reps)` says."""

    def __init__(self, ms):
        super().__init__(Path("."), load=lambda: 0.0)
        self.ms = ms

    def sample(self, python, side, row, case, phase, block, reps, state, quiet=True):
        wall = [int(self.ms(phase, rep, reps) * 1e6) for rep in range(reps)]
        return {
            "status": "ok",
            "row": row["key"],
            "job": row["job"],
            "side": side,
            "phase": phase,
            "block": block,
            "reps": reps,
            "wall_ns": wall,
            "cpu_ns": wall,
            "digest": row["expected_digest"],
            "mismatches": [],
            "problems": [],
            "foreign": [],
            "imported_while_timed": [],
            "child_peak_bytes": MIB,
            "lifetime_peak_bytes": MIB,
            "peak_rss_bytes": MIB,
            "load": [0.0, 0.0],
        }


def _timed_row(workers, record=None, blocks=6):
    row = {
        "key": KEY,
        "lane": "x",
        "job": "stub",
        "sides": "ABC",
        "blocks": blocks,
        "orders": fp14_run.row_orders("ABC", blocks, KEY),
        "expected_digest": "d",
    }
    plan = {"lanes": {"x": {"oracle_python": "a", "candidate_python": "c"}}}
    record = {} if record is None else record
    record.update(
        status="pending",
        reason="",
        reps={},
        preflight={},
        calibration={},
        warmups=[],
        blocks=[],
    )
    fp14_run.run_row(plan, row, {}, workers, record, ({}, {}, ""), lambda: None)
    return record


def _slow_first_repetitions(phase, rep, reps):
    """The first calibration repetition is short, the next three are slow."""
    if phase == "calibration" and rep < 4:
        return (12, 46, 46, 46)[rep]
    return 23


def _slow_calibration_process(phase, rep, reps):
    return 43 if phase == "calibration" else 28


@pytest.mark.parametrize("ms", [_slow_first_repetitions, _slow_calibration_process])
def test_slow_calibration_repetitions_do_not_freeze_short_blocks(ms):
    record = _timed_row(_Timed(ms))
    assert record["status"] == "complete", record["reason"]
    for block in record["blocks"]:
        for sample in block["samples"].values():
            assert sum(sample["wall_ns"]) >= protocol.MIN_TIMED_SECONDS * 1e9


def test_the_count_comes_from_the_fastest_repetition_but_the_first():
    record = _timed_row(_Timed(_slow_first_repetitions))
    assert record["reps"] == {"A": 6, "B": 6, "C": 6}
    assert len(record["warmups"]) == protocol.WARMUPS * 3  # one round was enough


def test_a_count_barely_over_the_minimum_on_the_warm_ups_is_raised():
    # 3 repetitions calibrated at 42 ms run at 34 ms: 102 ms, 2% over the minimum
    ms = {"calibration": 42}
    record = _timed_row(_Timed(lambda phase, rep, reps: ms.get(phase, 34)))
    assert record["reps"] == {"A": 4, "B": 4, "C": 4}


def test_counts_that_were_not_checked_are_not_frozen():
    class CutWhileChecking(_Timed):
        def sample(self, python, side, row, case, phase, block, reps, state):
            if phase == "warmup" and reps > 3:
                raise fp14_run.DeadlineCut("cut while checking the raised counts")
            return super().sample(python, side, row, case, phase, block, reps, state)

    record = {}
    with pytest.raises(fp14_run.DeadlineCut):
        _timed_row(CutWhileChecking(_slow_calibration_process), record)
    assert record["reps"] == {}


def test_a_count_that_never_clears_the_minimum_leaves_the_row_incomplete():
    # repetitions that speed up as fast as the count grows: every block takes 60 ms
    record = _timed_row(_Timed(lambda phase, rep, reps: 60 / reps))
    assert record["status"] == "incomplete" and "112.5 ms" in record["reason"]
    assert record["reps"] == {} and record["blocks"] == []


def test_a_plan_freezes_the_calibration_rule():
    settings = fp14_run.run_settings()
    assert settings["calibration_cold"] == 1 and settings["count_rounds"] == 4
    assert settings["warmup_headroom"] == 1.125
