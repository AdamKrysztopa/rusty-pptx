from __future__ import annotations

import datetime as dt
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import types
import zipfile
from xml.etree import ElementTree

import pytest

from tests.oracle import fake_scenarios as fs
from tests.oracle import harness, owners, plugin
from tests.oracle import outcome as outcome_module
from tests.oracle.harness import (
    REPO,
    Side,
    StaleCandidate,
    candidate_side,
    job,
    oracle_side,
    perturb,
    probe,
    ref_of,
    run_jobs,
    run_pair,
    scenario,
    source_hash,
)
from tests.oracle.outcome import (
    CLOCK,
    Encoder,
    HarnessError,
    Outcome,
    compare,
    compare_saved,
    diff_values,
    normalize_clock,
)

FAKES = str(pathlib.Path(__file__).resolve().with_name("fakes"))


def fake(root, python=sys.executable, forbid=()):
    return Side(
        root,
        python,
        root,
        forbid=list(forbid),
        require_site_packages=False,
        extra_path=[FAKES],
    )


A, B = fake("fakelib_a"), fake("fakelib_b")


def outcomes(fn, a=A, b=B, **kw):
    [oa], [ob] = run_pair(a, b, [job(ref_of(fn))], **kw)
    return oa, ob


def diffs(fn, a=A, b=B):
    return compare(*outcomes(fn, a, b))


@pytest.mark.parametrize(
    "fn", [fs.scn_length, fs.scn_pair, fs.scn_fail, fs.scn_save, fs.scn_side_effect]
)
def test_identical_libraries_compare_equal(fn):
    assert diffs(fn, A, A) == []


def test_detects_type_difference():
    oa, ob = outcomes(fs.scn_length)
    value_a, value_b = oa.results[0]["value"], ob.results[0]["value"]
    assert value_a["v"] == value_b["v"] == {"t": "int", "v": 12700}
    assert (value_a["type"], value_b["type"]) == ("pptx.util.Emu", "pptx.util.Pt")
    assert compare(oa, ob) == [
        'results[0](return).value.type: "pptx.util.Emu" != "pptx.util.Pt"'
    ]


def test_detects_list_vs_tuple():
    assert diffs(fs.scn_pair) == ['results[0](return).value.t: "list" != "tuple"']


def test_detects_message_difference():
    assert diffs(fs.scn_fail) == [
        'results[0](raise).raised.args[0].v: "bad value" != "bad value!"',
        'results[0](raise).raised.msg: "bad value" != "bad value!"',
    ]


def test_detects_a_missing_inner_exception_in_the_context_chain():
    ref = ref_of(fs.scn_exception_context)
    oracle, candidate = run_jobs(A, [job(ref), job(ref, translate=False)])
    assert oracle.status == candidate.status == "ok"
    assert oracle.results[0]["raised"]["context"][0]["msg"] == "cleanup write"
    assert any("raised.context" in diff for diff in compare(oracle, candidate))


def test_stderr_is_compared_for_the_job_that_emitted_it():
    ref = ref_of(fs.scn_stderr)
    quiet, loud, later = run_jobs(A, [job(ref), job(ref, noisy=True), job(ref)])
    assert quiet.status == loud.status == later.status == "ok"
    assert quiet.results == loud.results == later.results
    assert compare(quiet, loud) == [
        'stderr: "" != "Python diagnostic\\nnative diagnostic\\r\\n\\udcff"'
    ]
    assert compare(quiet, later) == []


IMAGE_WARNING_CASE = (
    "scenario:tests.oracle.scenarios.test_parts_image:scn_bad_and_unsupported_images"
)
EXIF_WARNING = (
    "PIL/TiffImagePlugin.py:982: UserWarning: Corrupt EXIF data.  "
    "Expecting to read 12 bytes but only got 2. \n"
)
OTHER_WARNING = "PIL/Image.py:982: UserWarning: Another diagnostic\n"


@pytest.mark.parametrize("line", [950, 982])
def test_div_325_compares_equal_for_the_measured_warning(
    differential, monkeypatch, line
):
    case = types.SimpleNamespace(
        key=IMAGE_WARNING_CASE, id="scn_bad_and_unsupported_images"
    )
    oracle = Outcome(stderr=EXIF_WARNING.replace(":982:", f":{line}:"))
    monkeypatch.setattr(
        differential, "outcomes", lambda case: [("scenario", oracle, Outcome())]
    )
    differential.check(case)


@pytest.mark.parametrize(
    "case_key, oracle_stderr, candidate_stderr",
    [
        (
            IMAGE_WARNING_CASE.replace("test_parts_image", "test_other"),
            EXIF_WARNING,
            "",
        ),
        (IMAGE_WARNING_CASE, OTHER_WARNING, ""),
        (IMAGE_WARNING_CASE, EXIF_WARNING + OTHER_WARNING, ""),
        (IMAGE_WARNING_CASE, EXIF_WARNING * 2, ""),
        (IMAGE_WARNING_CASE, EXIF_WARNING.replace(":982:", ":983:"), ""),
        (IMAGE_WARNING_CASE, EXIF_WARNING.replace("got 2", "got 1"), ""),
        (IMAGE_WARNING_CASE, EXIF_WARNING, OTHER_WARNING),
        (IMAGE_WARNING_CASE, "", EXIF_WARNING),
    ],
)
def test_div_325_keeps_other_warning_differences(
    differential, monkeypatch, case_key, oracle_stderr, candidate_stderr
):
    case = types.SimpleNamespace(key=case_key, id="scn_bad_and_unsupported_images")
    oracle = Outcome(stderr=oracle_stderr)
    candidate = Outcome(stderr=candidate_stderr)
    monkeypatch.setattr(
        differential, "outcomes", lambda case: [("scenario", oracle, candidate)]
    )
    with pytest.raises(plugin.DifferenceFound, match=r"\[scenario\] stderr:"):
        differential.check(case)


def test_div_325_still_compares_other_outcomes(differential, monkeypatch):
    case = types.SimpleNamespace(
        key=IMAGE_WARNING_CASE, id="scn_bad_and_unsupported_images"
    )
    oracle = Outcome(stderr=EXIF_WARNING, trace=["return"])
    monkeypatch.setattr(
        differential, "outcomes", lambda case: [("scenario", oracle, Outcome())]
    )
    with pytest.raises(plugin.DifferenceFound, match=r"\[scenario\] trace:"):
        differential.check(case)


def test_detects_extra_saved_file():
    assert diffs(fs.scn_save) == ["extra file on candidate: out/deck.pptx.tmp"]


def test_detects_side_effect_after_error():
    oa, ob = outcomes(fs.scn_side_effect)
    assert oa.results[0] == ob.results[0], "both raise the same error"
    assert compare(oa, ob) == [
        "results[1](return).value.v: 0 != -1",
    ]


def test_attempt_forwards_keywords_named_like_its_own_parameters():
    [outcome] = run_jobs(A, [job(ref_of(fs.scn_attempt_keywords_named_like_its_own))])
    assert outcome.trace[-1] == "return", outcome.results[-1]
    values = [r["value"]["items"] for r in outcome.results[:3]]
    assert [[i["v"] for i in v] for v in values] == [
        ["encode", "fn", "label"],
        ["fn", "label"],
        ["fn", "label"],
    ]


def test_harness_adds_no_reads():
    spy = fake("fakelib_spy")
    [outcome] = run_jobs(spy, [job(ref_of(fs.scn_spy))])
    assert outcome.status == "ok", outcome.info
    assert outcome.artifacts["out/spy.log"] == b"control __repr__\n"
    nested, raised, returned = outcome.results
    a, b = returned["value"]["items"]
    assert (a["ref"], b["ref"]) == (0, 1)
    assert nested["value"]["items"][0] == a
    assert nested["value"]["items"][3] == {
        "t": "sub",
        "type": "pptx.SpyInt",
        "base": "int",
        "v": {"t": "int", "v": 5},
    }
    assert raised["raised"]["args"] == [a]
    assert raised["raised"]["msg"] == "<not rendered: args hold library objects>"


def test_identity_relations_recorded():
    oa, _ = outcomes(fs.scn_identity, A, A)
    relation, returned = oa.results
    assert relation["value"]["v"]["is"] == {"t": "bool", "v": True}
    assert relation["value"]["v"]["hash_eq"] == {"t": "bool", "v": True}
    assert [item["ref"] for item in returned["value"]["items"]] == [0, 0, 1]


def test_candidate_cannot_fall_back_to_pptx(oracle_python, candidate_python):
    with pytest.raises(HarnessError, match="forbidden module 'pptx' is importable"):
        run_jobs(candidate_side(oracle_python), [job(ref_of(fs.scn_noop))])


@pytest.mark.parametrize("mode", ["path", "file"])
def test_candidate_cannot_reach_pptx_behind_the_harness(
    mode, monkeypatch, oracle_python, candidate_python
):
    site = subprocess.run(
        [
            oracle_python,
            "-I",
            "-c",
            "import sysconfig; print(sysconfig.get_paths()['purelib'])",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    monkeypatch.setenv("SNEAKY_SITE", site)
    sneaky = fake("fakelib_sneaky", python=candidate_python, forbid=["pptx"])
    monkeypatch.setenv("SNEAKY_MODE", "")
    [control] = run_jobs(sneaky, [job(ref_of(fs.scn_noop))])
    assert control.status == "ok"
    monkeypatch.setenv("SNEAKY_MODE", mode)
    with pytest.raises(HarnessError, match="forbidden"):
        run_jobs(sneaky, [job(ref_of(fs.scn_noop))])


def test_real_sides_pass_their_guards(oracle_python, candidate_python):
    for side in (oracle_side(oracle_python), candidate_side(candidate_python)):
        [outcome] = run_jobs(side, [job(ref_of(fs.scn_noop))])
        assert outcome.status == "ok"
        assert outcome.results == [{"label": "return", "value": {"t": "none"}}]


def test_oracle_rejects_an_interpreter_with_rusty_pptx(candidate_python):
    with pytest.raises(
        HarnessError, match="forbidden module 'rusty_pptx' is importable"
    ):
        run_jobs(oracle_side(candidate_python), [job(ref_of(fs.scn_noop))])


def test_temp_paths_and_addresses_normalized():
    oa, ob = outcomes(fs.scn_messages, A, A)
    message = oa.results[0]["value"]["msg"]
    assert message == "cannot open <out>/x.bin at <object object at 0x?>"
    assert compare(oa, ob) == []


def test_address_normalization_is_anchored():
    enc = Encoder("pptx", {}, outcome_module.window_start())
    assert (
        enc.text("<Shape object at 0x10a3f>", message=True) == "<Shape object at 0x?>"
    )
    assert (
        enc.text("offset 0x1234 is out of range", message=True)
        == "offset 0x1234 is out of range"
    )


def test_exception_messages_preserve_type_names_and_user_text():
    text = "got <class 'rusty_pptx.util.Pt'> for 'rusty_pptx'"
    for root in ("rusty_pptx", "pptx"):
        enc = Encoder(root, {}, outcome_module.window_start())
        assert enc.text(text, message=True) == text
        assert enc.text(text) == text


def test_clock_values_only_when_nominated_and_format_stays_visible():
    oa, _ = outcomes(fs.scn_clock, A, A)
    values = {r["label"]: r["value"] for r in oa.results}
    assert values["naive"] == {
        "t": "datetime",
        "v": CLOCK,
        "utcoffset": "None",
        "microsecond_set": False,
    }
    assert values["aware"] == {
        "t": "datetime",
        "v": CLOCK,
        "utcoffset": "0:00:00",
        "microsecond_set": False,
    }
    assert values["fraction"]["microsecond_set"] is True
    assert values["old"] == {"t": "datetime", "v": "2001-02-03T04:05:06"}
    assert values["unnominated"]["v"] != CLOCK
    assert diff_values(values["naive"], values["aware"])
    assert diff_values(values["naive"], values["fraction"])


CORE_RELS = (
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Target="docProps/core.xml" '
    'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"/>'
    "</Relationships>"
)
CORE = (
    '<cp:coreProperties xmlns:cp="urn:cp" xmlns:dcterms="http://purl.org/dc/terms/" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    '<dcterms:modified xsi:type="dcterms:W3CDTF">{}</dcterms:modified></cp:coreProperties>'
)


def _package(stamp: str, other: str | None = None, rels: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        if rels:
            z.writestr(zipfile.ZipInfo("_rels/.rels", (2020, 1, 1, 0, 0, 0)), CORE_RELS)
        z.writestr(
            zipfile.ZipInfo("docProps/core.xml", (2020, 1, 1, 0, 0, 0)),
            CORE.format(stamp),
        )
        if other is not None:
            z.writestr(
                zipfile.ZipInfo("docProps/other.xml", (2020, 1, 1, 0, 0, 0)),
                CORE.format(other),
            )
    return buf.getvalue()


def _member(data: bytes, name: str = "docProps/core.xml") -> bytes:
    return zipfile.ZipFile(io.BytesIO(data)).read(name)


WINDOW = (dt.datetime(2026, 1, 1, 10, 0, 0), dt.datetime(2026, 1, 1, 10, 0, 5))


def test_clock_window_masks_core_property_digits_only():
    masked = _member(normalize_clock(_package("2026-01-01T10:00:03Z"), WINDOW))
    assert b">####-##-##T##:##:##Z<" in masked
    ElementTree.fromstring(masked)
    for outside in ("2026-01-01T09:59:59Z", "2026-01-01T10:00:06Z"):
        assert normalize_clock(_package(outside), WINDOW) == _package(outside)


def test_clock_window_keeps_format_differences_visible():
    def core(stamp):
        return _member(normalize_clock(_package(stamp), WINDOW))

    assert core("2026-01-01T10:00:03Z") != core("2026-01-01T10:00:03")
    assert core("2026-01-01T10:00:03Z") != core("2026-01-01T10:00:03.5Z")
    assert core("2026-01-01T10:00:03Z") != core("2026-01-01T11:00:03+01:00")
    assert core("2026-01-01T10:00:03Z") == core("2026-01-01T10:00:04Z")


def test_clock_window_is_limited_to_the_core_properties_part():
    package = _package("2026-01-01T10:00:03Z", other="2026-01-01T10:00:03Z")
    normalized = normalize_clock(package, WINDOW)
    assert _member(normalized, "docProps/other.xml") == _member(
        package, "docProps/other.xml"
    )
    no_rels = _package("2026-01-01T10:00:03Z", rels=False)
    assert normalize_clock(no_rels, WINDOW) == no_rels


def test_saved_packages_go_to_the_canon_comparator():
    deck = (REPO / "tests/corpus/upstream/minimal.pptx").read_bytes()
    other = (REPO / "tests/corpus/upstream/test.pptx").read_bytes()
    assert compare_saved(deck, deck) == []
    found = compare_saved(deck, other)
    assert found and not any("package unreadable" in d for d in found)
    [diff] = compare_saved(b"a", b"b")
    assert diff.startswith("bytes differ")


def test_missing_canon_comparator_is_an_error(monkeypatch):
    real = outcome_module.importlib.util.find_spec
    monkeypatch.setattr(
        outcome_module.importlib.util,
        "find_spec",
        lambda name, *a: None if name == outcome_module.CANON else real(name, *a),
    )
    with pytest.raises(HarnessError, match="comparator"):
        compare_saved(_package("x"), _package("y"))


def test_generated_workbooks_reach_the_comparator(monkeypatch):
    from tests.oracle import canon

    seen = []
    monkeypatch.setattr(
        canon,
        "compare",
        lambda a, b, generated_workbooks: seen.append(generated_workbooks) or [],
    )
    oa, ob = outcomes(fs.scn_workbook)
    assert oa.generated_workbooks == ["ppt/embeddings/Microsoft_Excel_Sheet1.xlsx"]
    assert compare(oa, ob) == []
    assert seen == [frozenset(oa.generated_workbooks)]


def test_job_directory_snapshot():
    oa, ob = outcomes(fs.scn_files)
    assert sorted(oa.artifacts) == []
    assert oa.dirs == ["out/empty/"]
    assert oa.deleted == ["in/sld-blank.pptx"]
    assert compare(oa, ob) == [
        "empty directories: length 1 != 2",
        'empty directories[0]: "out/empty/" != "out/also-empty/"',
        "extra file on candidate: in/minimal.pptx",
    ]


def test_foreign_exception_stand_in_must_not_be_a_library_error():
    oracle_exc = {
        "t": "exc",
        "type": "lxml.etree.XMLSyntaxError",
        "name": "XMLSyntaxError",
        "foreign": True,
        "mro": [
            "lxml.etree.XMLSyntaxError",
            "lxml.etree.ParseError",
            "builtins.SyntaxError",
            "builtins.Exception",
            "builtins.BaseException",
            "builtins.object",
        ],
        "builtin_bases": ["SyntaxError", "Exception", "BaseException", "object"],
        "args": [],
        "msg": "",
        "cause": None,
    }
    good = dict(
        oracle_exc,
        type="pptx.exc.XMLSyntaxError",
        foreign=False,
        mro=[
            "pptx.exc.XMLSyntaxError",
            "builtins.SyntaxError",
            "builtins.Exception",
            "builtins.BaseException",
            "builtins.object",
        ],
    )
    bad = dict(
        good,
        mro=[
            "pptx.exc.XMLSyntaxError",
            "pptx.exc.PythonPptxError",
            "builtins.SyntaxError",
            "builtins.Exception",
            "builtins.BaseException",
            "builtins.object",
        ],
    )
    assert diff_values(oracle_exc, good) == []
    assert diff_values(oracle_exc, bad) == [
        ".mro: stand-in for foreign lxml.etree.XMLSyntaxError derives from ['pptx.exc.PythonPptxError']"
    ]


def test_bad_exit_after_complete_results():
    fine, bad = run_jobs(A, [job(ref_of(fs.scn_noop)), job(ref_of(fs.scn_bad_exit))])
    assert (fine.status, bad.status) == ("ok", "exit")
    assert compare(fine, bad) == [f"candidate run exit: {bad.info}"]
    with pytest.raises(HarnessError, match="oracle run exit"):
        compare(bad, fine)


def test_source_hash_matches_the_installed_candidate(candidate_python):
    meta = probe(candidate_side(candidate_python, expect_source_hash=source_hash()))
    assert meta["source_hash"] == source_hash()


def test_stale_candidate_is_refused(candidate_python, monkeypatch):
    with pytest.raises(StaleCandidate, match="rebuild"):
        probe(candidate_side(candidate_python, expect_source_hash="0" * 64))

    class Config:
        def getoption(self, name):
            return None if name != "--job-timeout" else 60.0

    monkeypatch.setattr(harness, "source_hash", lambda: "0" * 64)
    differential = plugin.Differential(Config())
    differential.candidate = candidate_side(candidate_python)
    with pytest.raises(pytest.UsageError, match="source hash"):
        differential.verify_candidate()


def test_source_hash_follows_file_contents(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "python").mkdir()
    (tmp_path / "python" / "a.py").write_text("x = 1\n")
    (tmp_path / "Cargo.lock").write_text("lock\n")
    first = source_hash(tmp_path)
    (tmp_path / "python" / "a.py").write_text("x = 2\n")
    second = source_hash(tmp_path)
    (tmp_path / "unrelated.txt").write_text("ignored\n")
    assert first != second == source_hash(tmp_path)
    (tmp_path / "Cargo.toml").write_text("[workspace]\n")
    third = source_hash(tmp_path)
    (tmp_path / "rust-toolchain.toml").write_text("[toolchain]\n")
    assert len({second, third, source_hash(tmp_path)}) == 3


def test_source_hash_follows_vendored_crates(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    vendored = tmp_path / "vendor" / "skrifa" / "src" / "lib.rs"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("pub fn a() {}\n")
    first = source_hash(tmp_path)
    vendored.write_text("pub fn b() {}\n")
    assert source_hash(tmp_path) != first


def test_sources_cover_every_local_path_dependency():
    build_rs = (REPO / "crates" / "rusty-pptx-py" / "build.rs").read_text("utf-8")
    listed = re.search(
        r"const SOURCES: \[&str; \d+\] = \[(.*?)\];", build_rs, re.DOTALL
    )
    assert tuple(re.findall(r'"([^"]+)"', listed.group(1))) == harness.SOURCES
    metadata = json.loads(
        subprocess.run(
            ["cargo", "metadata", "--format-version", "1", "--locked", "--offline"],
            cwd=REPO,
            check=True,
            capture_output=True,
        ).stdout
    )
    local = [
        pathlib.Path(p["manifest_path"]).parent.relative_to(REPO)
        for p in metadata["packages"]
        if p["source"] is None
    ]
    assert local
    for directory in local:
        assert directory.parts[0] in harness.SOURCES, directory
    dep_files = sorted((REPO / "target").glob("*/deps/lib_native-*.d")) + sorted(
        (REPO / "target").glob("*/deps/_native-*.d")
    )
    if dep_files:
        newest = max(dep_files, key=lambda p: p.stat().st_mtime)
        first_rule = newest.read_text("utf-8").splitlines()[0]
        raw = first_rule.split(":", 1)[1]
        for token in raw.split():
            p = pathlib.Path(token.rstrip(":"))
            resolved = (REPO / p).resolve() if not p.is_absolute() else p.resolve()
            if not resolved.is_relative_to(REPO):
                continue
            rel = resolved.relative_to(REPO).as_posix()
            if rel.startswith("target/"):
                continue
            assert any(rel == s or rel.startswith(s + "/") for s in harness.SOURCES), (
                f"compiled input {rel!r} missing from SOURCES"
            )


def test_scenario_outside_the_scenario_directory_is_an_error():
    def scn_misplaced(m, out):
        return None

    with pytest.raises(ValueError, match="outside"):
        scenario(scn_misplaced)


def test_perturbation_is_detected():
    oa, ob = outcomes(fs.scn_length, A, A)
    assert compare(oa, ob) == []
    assert compare(oa, perturb(ob))


def test_crash_and_hang_cost_only_their_job():
    jobs = [
        job(ref_of(fs.scn_noop)),
        job("tests.oracle.fake_scenarios:scn_crash"),
        job("tests.oracle.fake_scenarios:scn_hang"),
        job(ref_of(fs.scn_noop)),
    ]
    first, crashed, hung, last = run_jobs(A, jobs, job_timeout=1)
    assert (first.status, crashed.status, hung.status, last.status) == (
        "ok",
        "crash",
        "timeout",
        "ok",
    )


if sys.platform in ("darwin", "linux"):

    @pytest.mark.parametrize("hog", ["scn_hog", "scn_hog_child"])
    def test_a_worker_tree_over_the_memory_ceiling_is_killed(monkeypatch, hog):
        monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "300")
        jobs = [
            job(f"tests.oracle.fake_scenarios:{hog}"),
            job(ref_of(fs.scn_noop)),
        ]
        hogged, after = run_jobs(A, jobs, job_timeout=60)
        assert (hogged.status, after.status) == ("memory", "ok"), hogged.info
        assert "over the ceiling of 300 MB" in hogged.info


def test_oracle_failure_is_a_harness_error():
    [crashed] = run_jobs(A, [job("tests.oracle.fake_scenarios:scn_crash")])
    [fine] = run_jobs(A, [job(ref_of(fs.scn_noop))])
    with pytest.raises(HarnessError, match="oracle run crash"):
        compare(crashed, fine)
    assert compare(fine, crashed) == [f"candidate run crash: {crashed.info}"]


def test_different_fixture_bytes_are_a_harness_error(tmp_path):
    other = tmp_path / "corpus"
    other.mkdir()
    (other / "minimal.pptx").write_bytes(b"not the same")
    a = fake("fakelib_a")
    b = Side(
        "fakelib_a",
        sys.executable,
        "fakelib_a",
        require_site_packages=False,
        extra_path=[FAKES],
        fixtures=str(other),
    )
    oa, ob = outcomes(fs.scn_fixture, a, b)
    with pytest.raises(HarnessError, match="different fixture bytes"):
        compare(oa, ob)


@pytest.mark.parametrize("lane", ["--oracle-self", "--perturb"])
def test_plugin_lanes_pass_on_the_oracle(lane):
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            lane,
            "tests/oracle/scenarios",
            "tests/zoo/test_zoo_sweep.py::test_zoo_sweep",
            "-k",
            "scn_ or pptx.util.Length.pt",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    assert " passed" in proc.stdout and "xfail" not in proc.stdout


def test_owners_rule_order():
    ledger = {
        "r.cited": {"id": "r.cited", "owner": "T17", "evidence": ["x:scn_cited"]},
        "r.open": {"id": "r.open", "owner": "T26", "evidence": []},
        "r.other": {"id": "r.other", "owner": "T19", "evidence": []},
        "r.t30": {"id": "r.t30", "owner": "T30", "evidence": []},
    }
    tables = {
        "T17": {"scenarios": ["shapes_base"]},
        "T17b": {"scenarios": ["shapes_extra"]},
        "T21": {"scenarios": "manifest"},
    }

    def case(id, **kw):
        return types.SimpleNamespace(id=id, rows=(), **kw)

    assert owners.owners_of(
        case("scn_cited", owner="T30", area="shapes_base"), ledger, tables
    ) == {"T30"}
    assert owners.owners_of(case("scn_cited", area="nowhere"), ledger, tables) == {
        "T17"
    }
    assert owners.owners_of(
        case("scn_uncited", area="shapes_base"), ledger, tables
    ) == {"T17"}
    assert owners.owners_of(
        case("scn_uncited", area="shapes_extra"), ledger, tables
    ) == {"T17"}
    assert owners.owners_of(
        types.SimpleNamespace(id="z", rows=("r.open", "r.other")), ledger, tables
    ) == {"T26", "T19"}
    with pytest.raises(owners.NoOwner, match="scn_uncited has no owner"):
        owners.owners_of(case("scn_uncited", area="nowhere"), ledger, tables)
    with pytest.raises(owners.NoOwner):
        owners.owners_of(types.SimpleNamespace(id="z", rows=("gone",)), ledger, tables)


def test_a_zoo_row_missing_from_the_ledger_is_an_error_even_when_another_row_resolves():
    ledger = {"r.open": {"id": "r.open", "owner": "T26", "evidence": []}}
    case = types.SimpleNamespace(id="z", rows=("r.open", "renamed.row"))
    with pytest.raises(owners.NoOwner, match="renamed.row"):
        owners.owners_of(case, ledger, {})


def test_a_declared_scenario_owner_without_public_rows_owns_the_case():
    ledger = {"r": {"id": "r", "owner": "T26", "evidence": []}}
    case = types.SimpleNamespace(id="s", rows=(), owner="T09", area="a")
    assert owners.owners_of(case, ledger, {}) == frozenset({"T09"})


def test_a_task_listing_the_area_owns_it_beside_a_row_owner_that_lists_it_too():
    ledger = {"r": {"id": "r", "owner": "T17", "evidence": []}}
    tables = {"T09": {"scenarios": ["cases"]}, "T17": {"scenarios": ["cases"]}}
    case = types.SimpleNamespace(id="s", rows=(), area="cases", key="scenario:m:s")
    found = owners.owners_of(case, ledger, tables)
    assert found == frozenset({"T09", "T17"})
    state = owners.state_of(case, frozenset({"T17"}), frozenset(), found)
    assert state == owners.DIFFERING


def test_a_scenario_only_task_closed_makes_its_case_owned_and_an_open_one_not():
    case = types.SimpleNamespace(id="s", rows=(), owner="T09", key="k")
    found = owners.owners_of(case, {}, {})
    assert owners.state_of(case, frozenset({"T09"}), frozenset(), found) == owners.OWNED
    assert owners.state_of(case, frozenset(), frozenset(), found) == owners.DIFFERING


def test_a_scenario_with_no_owner_at_all_is_still_refused():
    case = types.SimpleNamespace(id="s", rows=(), area="nobody", key="k")
    with pytest.raises(owners.NoOwner, match="no owner"):
        owners.owners_of(case, {}, {"T09": {"scenarios": ["elsewhere"]}})


def test_the_scenario_decorator_documents_that_a_declared_owner_comes_first():
    assert "takes precedence" in harness.scenario.__doc__


PLANTED = REPO / "tests" / "oracle" / "planted"


def run_planted(
    tmp_path,
    *args,
    ledger=(),
    closed=(),
    passing=(),
    tables=None,
    sides="ab",
    dirname="contracts",
):
    """The candidate lane over tests/oracle/planted with contracts written to tmp_path/dirname."""
    contracts = tmp_path / dirname
    contracts.mkdir(exist_ok=True)
    tables = tables if tables is not None else {"T93": ["cases"]}
    rows = list(ledger)
    (contracts / "public.json").write_text(json.dumps({"rows": rows}), "utf-8")
    (contracts / "closed-tasks.toml").write_text(
        "closed = " + json.dumps(list(closed)) + "\n", "utf-8"
    )
    (contracts / "pending-passing.txt").write_text(
        "".join(f"{k}\n" for k in passing), "utf-8"
    )
    lines = []
    for task, areas in tables.items():
        lines.append(f"[{task}]\nscenarios = {json.dumps(areas)}\n")
    (contracts / "task-evidence.toml").write_text("\n".join(lines), "utf-8")
    env = {
        **os.environ,
        harness.SCENARIO_DIR_ENV: str(PLANTED),
        "RUSTY_PPTX_FAKE_SIDES": sides,
    }
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-rfxX",
            "-p",
            "tests.oracle.fake_lane",
            f"--oracle-contracts={contracts}",
            *args,
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


CASES = "tests.oracle.planted.planted_cases"


def key(name):
    return f"scenario:{CASES}:{name}"


def cited(name, owner="T91", row="r.one"):
    return {"id": row, "owner": owner, "evidence": [name]}


def planted_file(name="planted_cases.py"):
    return str(PLANTED / name)


def test_pending_pass_unlisted_is_xpass_strict(tmp_path):
    proc = run_planted(
        tmp_path, planted_file() + "::scn_agree", ledger=[cited("scn_agree")]
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "XPASS(strict)" in proc.stdout and "1 failed" in proc.stdout


def test_pending_known_to_differ_is_xfailed(tmp_path):
    proc = run_planted(
        tmp_path, planted_file() + "::scn_differs", ledger=[cited("scn_differs")]
    )
    assert proc.returncode == 0, proc.stdout[-2000:]
    assert "1 xfailed" in proc.stdout and "owner task pending" in proc.stdout


def test_listed_pending_that_differs_fails(tmp_path):
    proc = run_planted(
        tmp_path,
        planted_file() + "::scn_differs",
        ledger=[cited("scn_differs")],
        passing=[key("scn_differs")],
    )
    assert proc.returncode == 1, proc.stdout[-2000:]
    assert "1 failed" in proc.stdout and "xfail" not in proc.stdout.splitlines()[-1]


def test_closed_owner_uncited_differs_fails(tmp_path):
    area_owner = {"T92": ["cases"]}
    args = (planted_file() + "::scn_differs",)
    open_owner = run_planted(tmp_path, *args, tables=area_owner)
    assert open_owner.returncode == 0 and "1 xfailed" in open_owner.stdout
    closed_owner = run_planted(tmp_path, *args, tables=area_owner, closed=["T92"])
    assert closed_owner.returncode == 1, closed_owner.stdout[-2000:]
    assert (
        "1 failed" in closed_owner.stdout and "DifferenceFound" in closed_owner.stdout
    )


def test_closing_flag_three_ways(tmp_path):
    args = (planted_file() + "::scn_differs",)
    kw = {"ledger": [cited("scn_differs")]}
    assert "1 xfailed" in run_planted(tmp_path, *args, **kw).stdout
    closing = run_planted(tmp_path, "--closing=T91", *args, **kw)
    assert closing.returncode == 1 and "1 failed" in closing.stdout, closing.stdout
    unknown = run_planted(tmp_path, "--closing=T77", *args, **kw)
    assert unknown.returncode == 4, unknown.stdout
    assert "T77" in unknown.stderr + unknown.stdout and "owns nothing" in (
        unknown.stderr + unknown.stdout
    )


def test_closing_names_the_owner_of_a_row_or_of_a_scenario_area_only(tmp_path):
    args = (planted_file() + "::scn_differs",)
    kw = {"tables": {"T93": ["cases"], "T94": []}}
    evidence_only = run_planted(tmp_path, "--closing=T94", *args, **kw)
    assert evidence_only.returncode == 4, evidence_only.stdout
    assert "T94" in evidence_only.stdout + evidence_only.stderr
    assert "owns nothing" in evidence_only.stdout + evidence_only.stderr
    by_area = run_planted(tmp_path, "--closing=T93", *args, **kw)
    assert by_area.returncode == 1 and "1 failed" in by_area.stdout, by_area.stdout


def test_a_sub_task_closes_through_its_parent(tmp_path):
    args = (planted_file() + "::scn_differs",)
    sub = run_planted(tmp_path, "--closing=T91a", *args, ledger=[cited("scn_differs")])
    assert sub.returncode == 1 and "1 failed" in sub.stdout, sub.stdout + sub.stderr


def test_a_closing_tasks_own_ratchet_entry_is_not_stale(tmp_path):
    module = "tests.oracle.planted.planted_closing"
    listed = [f"scenario:{module}:scn_ratchet"]
    kw = {"ledger": [cited("scn_ratchet")], "passing": listed}
    whole = planted_file("planted_closing.py")
    plain = run_planted(tmp_path, whole, **kw)
    assert plain.returncode == 0 and "1 passed" in plain.stdout, plain.stdout
    closing = run_planted(tmp_path, "--closing=T91", whole, **kw)
    assert closing.returncode == 0 and "1 passed" in closing.stdout, (
        closing.stdout + closing.stderr
    )


def test_a_contracts_directory_is_read_where_it_is_named(tmp_path):
    proc = run_planted(
        tmp_path,
        planted_file() + "::scn_differs",
        ledger=[cited("scn_differs")],
        dirname="fake",
    )
    assert proc.returncode == 0 and "1 xfailed" in proc.stdout, (
        proc.stdout + proc.stderr
    )


def test_row_owned_case_follows_its_rows_owners(tmp_path):
    ledger = [{"id": "r.open", "owner": "T91", "evidence": []}]
    args = (planted_file("planted_rows.py"),)
    assert "1 xfailed" in run_planted(tmp_path, *args, ledger=ledger).stdout
    closed = run_planted(tmp_path, *args, ledger=ledger, closed=["T91"])
    assert closed.returncode == 1 and "1 failed" in closed.stdout, closed.stdout


@pytest.mark.parametrize(
    ("options", "stale"),
    [
        ({}, True),
        ({"--lane": "wheel"}, False),
        ({"-k": "scn_agree"}, False),
        ({"--rows": "T91"}, False),
    ],
)
def test_the_stale_check_runs_only_over_a_whole_standard_collection(options, stale):
    base = {"-k": "", "-m": "", "--rows": "", "--deselect": [], "--lane": "standard"}
    config = types.SimpleNamespace(
        getoption=lambda name: {**base, **options}[name],
        args=[str(REPO / "tests" / "oracle" / "planted")],
    )
    d = object.__new__(plugin.Differential)
    d.config = config
    key = "scenario:tests.oracle.planted.planted_cases:scn_gone"
    found = d.stale_entries([], frozenset({key}), set())
    assert bool(found) is stale, found


@pytest.mark.parametrize(
    "key",
    [
        "swep:removed.case",
        "scenario:not_a_collected_module:scn_removed",
        "scenario:tests.oracle.planted.planted_cases",
        "scenario:tests.oracle.planted.planted_cases:",
        "setter:",
        "no kind at all",
    ],
)
@pytest.mark.parametrize(
    "options", [{}, {"--lane": "wheel"}, {"-k": "scn_agree"}, {"--rows": "T91"}]
)
def test_a_malformed_or_unplaceable_ratchet_key_is_an_error_in_every_run(key, options):
    base = {"-k": "", "-m": "", "--rows": "", "--deselect": [], "--lane": "standard"}
    config = types.SimpleNamespace(
        getoption=lambda name: {**base, **options}[name],
        args=[str(REPO / "tests" / "oracle" / "planted")],
    )
    d = object.__new__(plugin.Differential)
    d.config = config
    assert d.stale_entries([], frozenset({key}), set()), key


def _differential(args, **options):
    base = {"-k": "", "-m": "", "--rows": "", "--deselect": [], "--lane": "standard"}
    config = types.SimpleNamespace(
        getoption=lambda name: {**base, **options}[name], args=args
    )
    d = object.__new__(plugin.Differential)
    d.config = config
    return d


@pytest.mark.parametrize(
    "args",
    [[], [str(REPO / "tests")], [str(REPO / "tests" / "oracle" / "planted")]],
)
@pytest.mark.parametrize("options", [{}, {"--lane": "wheel"}, {"-k": "scn_agree"}])
def test_a_ratchet_key_of_an_existing_module_outside_the_test_tree_is_an_error(
    args, options
):
    key = "scenario:scripts.ci_receipt:scn_removed"
    found = _differential(args, **options).stale_entries([], frozenset({key}), set())
    assert found and "scn_removed" in found[0], found


@pytest.mark.parametrize("args", [[], [str(REPO / "tests")]])
def test_a_ratchet_key_of_an_existing_test_module_that_yields_no_case_is_stale(args):
    key = "scenario:tests.test_ci_receipt:scn_removed"
    found = _differential(args).stale_entries([], frozenset({key}), set())
    assert found and "stale" in found[0], found


def test_a_run_narrowed_to_one_file_does_not_call_another_modules_entry_stale():
    key = "scenario:tests.oracle.planted.planted_closing:scn_ratchet"
    narrowed = [str(PLANTED / "planted_cases.py")]
    assert _differential(narrowed).stale_entries([], frozenset({key}), set()) == []


def test_stale_ratchet_and_no_owner_are_collection_errors(tmp_path):
    whole = planted_file()
    stale = run_planted(tmp_path, whole, passing=[key("scn_gone")])
    assert stale.returncode == 4, stale.stdout + stale.stderr
    assert (
        "stale" in stale.stdout + stale.stderr
        and "scn_gone" in stale.stdout + stale.stderr
    )
    owned = run_planted(tmp_path, whole, closed=["T93"], passing=[key("scn_agree")])
    assert owned.returncode == 4 and "stale" in owned.stdout + owned.stderr
    twice = run_planted(tmp_path, whole, passing=[key("scn_agree")] * 2)
    assert twice.returncode == 4 and "twice" in twice.stdout + twice.stderr
    nobody = run_planted(tmp_path, whole, tables={"T93": ["elsewhere"]})
    assert nobody.returncode == 4, nobody.stdout + nobody.stderr
    assert "scn_agree has no owner" in nobody.stdout + nobody.stderr


@pytest.mark.parametrize("name", ["scn_unencodable", "scn_missing_fixture"])
def test_harness_fault_is_never_a_scenario_outcome(name):
    with pytest.raises(HarnessError, match="harness fault"):
        run_jobs(A, [job(f"tests.oracle.fake_scenarios:{name}")])


def test_value_types_encode_exactly(oracle_python):
    [outcome] = run_jobs(oracle_side(oracle_python), [job(ref_of(fs.scn_value_types))])
    length, member, color = outcome.results[0]["value"]["items"]
    assert length == {
        "t": "sub",
        "type": "pptx.util.Emu",
        "base": "int",
        "v": {"t": "int", "v": 914400},
    }
    assert member["type"] == "pptx.enum.shapes.MSO_AUTO_SHAPE_TYPE"
    assert (member["name"], member["value"]) == ("RECTANGLE", {"t": "int", "v": 1})
    assert member["attrs"]["xml_value"] == {"t": "str", "v": "rect"}
    assert color["type"] == "pptx.dml.color.RGBColor"
    assert [i["v"] for i in color["v"]["items"]] == [1, 2, 3]


def test_generated_workbook_values_compare_by_facts():
    oa, oa2 = outcomes(fs.scn_generated_xlsx, A, A)
    assert oa.results[0]["value"] == {"t": "workbook", "file": "out/workbook-0.xlsx"}
    assert oa.artifacts["out/workbook-0.xlsx"] != oa2.artifacts["out/workbook-0.xlsx"]
    assert compare(oa, oa2) == []
    [diff] = diffs(fs.scn_generated_xlsx)
    assert diff.startswith("file out/workbook-0.xlsx: workbook ") and "value" in diff


def test_new_core_properties_compare_equal_across_seconds(oracle_python):
    side = Side(
        "oracle",
        oracle_python,
        "pptx",
        forbid=["rusty_pptx"],
        fixtures=str(REPO / "tests" / "test_files"),
    )
    [first] = run_jobs(side, [job(ref_of(fs.scn_default_core_properties))])
    time.sleep(1.1)
    [second] = run_jobs(side, [job(ref_of(fs.scn_default_core_properties))])
    assert first.results[0]["value"]["v"] == CLOCK
    assert first.artifacts["out/saved.pptx"] != second.artifacts["out/saved.pptx"]
    assert compare(first, second) == []


def test_artifact_manifest_lists_saved_pairs(tmp_path):
    manifest = tmp_path / "artifacts.tsv"
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--oracle-self",
            "tests/oracle/scenarios/test_open.py",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, plugin.MANIFEST_ENV: str(manifest)},
    )
    assert proc.returncode == 0, proc.stdout[-3000:]
    [line] = manifest.read_text("utf-8").splitlines()
    candidate_path, oracle_path = map(pathlib.Path, line.split("\t"))
    assert candidate_path.is_absolute() and oracle_path.is_absolute()
    assert candidate_path.parts[-3:] == ("candidate", "out", "minimal.pptx")
    assert oracle_path.parts[-3:] == ("oracle", "out", "minimal.pptx")
    assert zipfile.is_zipfile(candidate_path) and zipfile.is_zipfile(oracle_path)


def test_batch_exit_no_single_job_reproduces():
    jobs = [job(ref_of(fs.scn_arm)), job(ref_of(fs.scn_exit_if_armed))]
    armed, leaving = run_jobs(A, jobs)
    assert (armed.status, leaving.status) == ("exit", "exit")
    assert "a batch of 2 jobs exited 5" in leaving.info
    [fine] = run_jobs(A, [job(ref_of(fs.scn_noop))])
    assert compare(fine, leaving) == [f"candidate run exit: {leaving.info}"]
    with pytest.raises(HarnessError, match="oracle run exit"):
        compare(leaving, fine)


def test_snapshot_records_removed_job_directories():
    [outcome] = run_jobs(A, [job(ref_of(fs.scn_remove_dirs))])
    assert outcome.deleted == ["in/", "out/", "in/minimal.pptx"]


@pytest.mark.parametrize(
    ("text", "zone", "expected"),
    [
        ("2026-01-01T10:00:03.5", "Z", dt.datetime(2026, 1, 1, 10, 0, 3, 500000)),
        ("2026-01-01T10:00:03.25", None, dt.datetime(2026, 1, 1, 10, 0, 3, 250000)),
        ("2026-01-01T10:00:03.1234567", "Z", dt.datetime(2026, 1, 1, 10, 0, 3, 123456)),
        (
            "2026-01-01T11:00:03",
            "+01:00",
            dt.datetime(
                2026, 1, 1, 11, 0, 3, tzinfo=dt.timezone(dt.timedelta(hours=1))
            ),
        ),
        (
            "2026-01-01T09:30:03",
            "-00:30",
            dt.datetime(
                2026, 1, 1, 9, 30, 3, tzinfo=dt.timezone(-dt.timedelta(minutes=30))
            ),
        ),
    ],
)
def test_core_stamps_parse_without_fromisoformat(text, zone, expected):
    assert outcome_module._stamp_time(text, zone) == expected


def test_artifact_manifest_skips_scratch_files_that_are_not_packages(tmp_path):
    saved = types.SimpleNamespace(
        artifacts={"out/a.pptx": b"zip", "in/a.png": b"png", "out/log.txt": b"t"}
    )
    manifest = tmp_path / "artifacts.tsv"
    plugin.record_artifacts(manifest, "case", saved, saved)
    [line] = manifest.read_text("utf-8").splitlines()
    assert all(path.endswith("a.pptx") for path in line.split("\t"))


def test_facade_helpers_that_forward_kwargs_take_their_own_parameters_positional_only():
    import inspect

    offenders = []
    for name, fn in inspect.getmembers(harness.Facade, inspect.isfunction):
        params = list(inspect.signature(fn).parameters.values())[1:]
        if not any(p.kind is p.VAR_KEYWORD for p in params):
            continue
        offenders += [
            f"{name}({p.name})"
            for p in params
            if p.kind not in (p.POSITIONAL_ONLY, p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
    assert not offenders, offenders


def planted_case(name):
    return planted_file() + "::" + name


@pytest.mark.parametrize("lane", [(), ("--oracle-self",), ("--perturb",)])
def test_died_early_fails_in_all_three_lanes(tmp_path, lane):
    proc = run_planted(
        tmp_path, *lane, planted_case("scn_dies_first_line"), sides="aa", closed=["T93"]
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out[-2000:]
    assert "ScenarioDied" in out and "raised builtins.IndexError" in out
    assert "after no label on python-pptx" in out and "1 failed" in out


def test_died_early_fails_even_when_pending(tmp_path):
    proc = run_planted(
        tmp_path,
        planted_case("scn_dies_first_line"),
        ledger=[cited("scn_dies_first_line")],
    )
    assert proc.returncode == 1 and "ScenarioDied" in proc.stdout, proc.stdout[-2000:]
    assert "xfail" not in proc.stdout.splitlines()[-1]


def test_ends_in_raise_declared(tmp_path):
    def run(name):
        return run_planted(tmp_path, planted_case(name), sides="aa", closed=["T93"])

    ok = run("scn_declared_raise_ok")
    assert ok.returncode == 0 and "1 passed" in ok.stdout, ok.stdout[-2000:]
    early = run("scn_declared_raise_dies_early")
    assert early.returncode == 1 and "ScenarioDied" in early.stdout
    assert "declares ends_in_raise='b'" in early.stdout
    returns = run("scn_declared_raise_returns")
    assert returns.returncode == 1 and "declares ends_in_raise='b'" in returns.stdout


def test_min_results_floor(tmp_path):
    def run(name):
        return run_planted(tmp_path, planted_case(name), sides="aa", closed=["T93"])

    assert run("scn_enough_results").returncode == 0
    short = run("scn_returns_early")
    assert short.returncode == 1 and "min_results=2" in short.stdout, short.stdout


def test_no_pending_refuses_a_collected_pending_case(tmp_path):
    """The whole-ledger gate asks the cases a run collects, whatever spelled their owner;
    `--closing` does not close one."""
    args = ("--collect-only", "--no-pending", planted_file() + "::scn_differs")
    for closing in ((), ("--closing=T92",)):
        found = run_planted(tmp_path, *closing, *args, tables={"T92": ["cases"]})
        said = found.stdout + found.stderr
        assert found.returncode == 4, said
        assert f"1 pending case(s) collected, e.g. {key('scn_differs')}" in said
    closed = run_planted(tmp_path, *args, tables={"T92": ["cases"]}, closed=["T92"])
    assert closed.returncode == 0, closed.stdout + closed.stderr
    assert "differential cases collected: 1, pending: 0" in closed.stdout
