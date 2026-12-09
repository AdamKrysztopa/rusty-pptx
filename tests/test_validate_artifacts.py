from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import zipfile

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import validate_artifacts as va

CORPUS = REPO / "tests" / "corpus" / "upstream"
DECKS = ["minimal.pptx", "dml-fill.pptx", "cht-charts.pptx"]


def make_deck(path, parts):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


def test_manifest_resolves_relative_paths_and_skips_comments(tmp_path):
    (tmp_path / "out").mkdir()
    manifest = tmp_path / "out" / "artifacts.txt"
    manifest.write_text("# header\n\na.pptx\n/abs/b.pptx\n")
    assert va.read_manifest(manifest) == [
        tmp_path / "out" / "a.pptx",
        pathlib.Path("/abs/b.pptx"),
    ]


def test_xml_check_accepts_a_real_deck():
    assert va.check_xml(CORPUS / "minimal.pptx") == []


def test_xml_check_names_the_broken_part(tmp_path):
    deck = make_deck(
        tmp_path / "bad.pptx",
        {
            "[Content_Types].xml": "<Types/>",
            "ppt/slides/slide1.xml": "<p:sld><p:cSld></p:sld>",
        },
    )
    problems = va.check_xml(deck)
    assert len(problems) == 1
    assert "ppt/slides/slide1.xml" in problems[0]


def test_xml_check_reports_a_non_zip(tmp_path):
    junk = tmp_path / "junk.pptx"
    junk.write_bytes(b"not a zip")
    assert "not a zip" in va.check_xml(junk)[0].lower()


def test_xml_check_ignores_non_xml_parts(tmp_path):
    deck = make_deck(tmp_path / "ok.pptx", {"ppt/media/image1.png": b"\x89PNG\x00<<<"})
    assert va.check_xml(deck) == []


def test_assert_counts_rejects_empty_and_short():
    assert va.assert_counts([], min_count=1)
    assert va.assert_counts([pathlib.Path("a")], min_count=2)
    assert va.assert_counts([pathlib.Path("a")], min_count=1) == []


def test_main_fails_on_an_empty_manifest(tmp_path, capsys):
    manifest = tmp_path / "m.txt"
    manifest.write_text("")
    assert va.main([str(manifest), "--min-count", "1"]) == 1
    assert "0 artifact" in capsys.readouterr().err


def test_main_fails_on_a_missing_artifact(tmp_path, capsys):
    manifest = tmp_path / "m.txt"
    manifest.write_text("gone.pptx\n")
    assert va.main([str(manifest), "--only", "xml"]) == 1
    assert "gone.pptx" in capsys.readouterr().err


def test_main_xml_only_passes_on_corpus(tmp_path):
    manifest = tmp_path / "m.txt"
    manifest.write_text("\n".join(str(CORPUS / d) for d in DECKS))
    assert va.main([str(manifest), "--only", "xml", "--min-count", "3"]) == 0


def test_libreoffice_command_is_isolated(tmp_path):
    cmd = va.soffice_command(
        "soffice", tmp_path / "in.pptx", tmp_path / "o", tmp_path / "profile"
    )
    assert cmd[0] == "soffice"
    assert "--headless" in cmd
    assert any(a.startswith("-env:UserInstallation=file://") for a in cmd)
    assert cmd[cmd.index("--convert-to") + 1] == "pdf"
    assert cmd[cmd.index("--outdir") + 1] == str(tmp_path / "o")


def test_libreoffice_times_out(tmp_path):
    fake = tmp_path / "soffice.py"
    fake.write_text("import time\ntime.sleep(30)\n")
    problems = va.check_libreoffice(
        CORPUS / "minimal.pptx", soffice=[sys.executable, str(fake)], timeout=1
    )
    assert problems and "timed out" in problems[0]


def test_libreoffice_flags_missing_pdf(tmp_path):
    fake = tmp_path / "soffice.py"
    fake.write_text("raise SystemExit(0)\n")
    problems = va.check_libreoffice(
        CORPUS / "minimal.pptx", soffice=[sys.executable, str(fake)], timeout=20
    )
    assert problems and "no pdf" in problems[0].lower()


def test_sdk_output_parsing():
    out = "build noise\n" + json.dumps(
        {
            "path": "a.pptx",
            "opened": True,
            "errors": [
                {
                    "id": "Sch_X",
                    "description": "bad",
                    "part": "/ppt/x.xml",
                    "node": "/p:sld",
                }
            ],
        }
    )
    parsed = va.parse_sdk_output(out)
    assert list(parsed) == ["a.pptx"]
    assert "Sch_X" in parsed["a.pptx"][0]


@pytest.mark.validity
def test_three_upstream_decks_pass_every_validator(tmp_path):
    manifest = tmp_path / "m.txt"
    manifest.write_text("\n".join(str(CORPUS / d) for d in DECKS))
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "validate_artifacts.py"), str(manifest)]
        + ["--min-count", "3"],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "3 artifact(s)" in done.stdout


def test_bundle_copies_artifacts_with_relative_manifest(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one = make_deck(tmp_path / "a" / "deck.pptx", {"x.xml": "<a/>"})
    two = make_deck(tmp_path / "b" / "deck.pptx", {"x.xml": "<b/>"})
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{one}\n{two}\n")
    out = tmp_path / "bundle"
    assert va.main([str(manifest), "--bundle", str(out), "--min-count", "2"]) == 0
    lines = (out / "manifest.txt").read_text().split()
    assert len(lines) == len(set(lines)) == 2
    assert all(
        not pathlib.Path(line).is_absolute() and (out / line).is_file()
        for line in lines
    )
    assert (
        va.main([str(out / "manifest.txt"), "--only", "xml", "--min-count", "2"]) == 0
    )


def test_bundle_of_nothing_fails(tmp_path):
    manifest = tmp_path / "m.txt"
    manifest.write_text("")
    assert (
        va.main([str(manifest), "--bundle", str(tmp_path / "o"), "--min-count", "1"])
        == 1
    )


def test_baseline_tolerates_only_recorded_signatures():
    issues = [
        "Sch_A /ppt/c.xml /c:x[1]: old problem",
        "Sch_B /ppt/c.xml /c:y[1]: new problem",
    ]
    baseline = {"deck.pptx": ["Sch_A /ppt/c.xml /c:x[1]"]}
    assert va.apply_baseline("deck.pptx", issues, baseline) == [issues[1]]
    assert va.apply_baseline("other.pptx", issues, baseline) == issues


@pytest.mark.validity
def test_recorded_sdk_baseline_makes_the_corpus_pass(tmp_path):
    decks = sorted(CORPUS.glob("*.pptx"))
    manifest = tmp_path / "m.txt"
    manifest.write_text("\n".join(str(d) for d in decks))
    baseline = tmp_path / "b.json"
    assert (
        va.main([str(manifest), "--only", "sdk", "--write-sdk-baseline", str(baseline)])
        == 0
    )
    assert baseline.stat().st_size > 2
    assert (
        va.main([str(manifest), "--only", "sdk", "--sdk-baseline", str(baseline)]) == 0
    )
    assert va.main([str(manifest), "--only", "sdk"]) == 1


def test_pair_manifest_lines_resolve_both_paths(tmp_path):
    manifest = tmp_path / "m.txt"
    manifest.write_text("cand.pptx\toracle.pptx\nlone.pptx\n")
    pairs = va.read_artifacts(manifest)
    assert pairs[0] == va.Artifact(tmp_path / "cand.pptx", tmp_path / "oracle.pptx")
    assert pairs[1] == va.Artifact(tmp_path / "lone.pptx", None)
    assert va.read_manifest(manifest) == [
        tmp_path / "cand.pptx",
        tmp_path / "lone.pptx",
    ]


def test_new_sdk_issues_are_only_those_the_oracle_lacks():
    shared = "Sch_Axis /ppt/charts/chart1.xml /c:axId[1]: negative"
    extra = "Sch_Other /ppt/slides/slide1.xml /p:sp[1]: bad"
    assert va.new_sdk_issues([shared, extra], [shared]) == [extra]
    assert va.new_sdk_issues([shared], [shared, extra]) == []
    assert va.new_sdk_issues([shared], []) == [shared]


def test_bundle_keeps_oracle_pairs(tmp_path):
    cand = make_deck(tmp_path / "c.pptx", {"x.xml": "<a/>"})
    orac = make_deck(tmp_path / "o.pptx", {"x.xml": "<a/>"})
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{cand}\t{orac}\n")
    out = tmp_path / "bundle"
    assert va.main([str(manifest), "--bundle", str(out)]) == 0
    (artifact,) = va.read_artifacts(out / "manifest.txt")
    assert artifact.path.is_file() and artifact.oracle and artifact.oracle.is_file()
    assert artifact.path != artifact.oracle


def test_missing_oracle_artifact_fails(tmp_path, capsys):
    cand = make_deck(tmp_path / "c.pptx", {"x.xml": "<a/>"})
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{cand}\tgone.pptx\n")
    assert va.main([str(manifest), "--only", "xml"]) == 1
    assert "oracle artifact missing" in capsys.readouterr().err


def chart_deck(path, ax_id):
    src = zipfile.ZipFile(CORPUS / "cht-charts.pptx")
    with zipfile.ZipFile(path, "w") as out:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "ppt/charts/chart1.xml" and ax_id is not None:
                data = data.replace(b'<c:axId val="', b'<c:axId val="' + ax_id, 1)
            out.writestr(info, data)
    return path


@pytest.mark.validity
def test_sdk_pair_passes_with_shared_issues_and_fails_on_a_new_one(tmp_path):
    bad = chart_deck(tmp_path / "bad.pptx", b"-")
    clean = CORPUS / "minimal.pptx"
    same = tmp_path / "same.txt"
    same.write_text(f"{bad}\t{bad}\n")
    assert va.main([str(same), "--only", "sdk"]) == 0
    worse = tmp_path / "worse.txt"
    worse.write_text(f"{bad}\t{clean}\n")
    assert va.main([str(worse), "--only", "sdk"]) == 1
    lone = tmp_path / "lone.txt"
    lone.write_text(f"{bad}\n")
    assert va.main([str(lone), "--only", "sdk"]) == 1


def test_a_tool_failure_is_never_cancelled_by_the_oracle():
    failure = va.TOOL_FAILURE + "no result for this file"
    assert va.new_sdk_issues([failure], [failure]) != []
    assert va.new_sdk_issues([failure], []) == [failure]
    assert va.new_sdk_issues([], [failure])
    open_failure = va.TOOL_FAILURE + "bad zip"
    assert va.new_sdk_issues([open_failure], [open_failure])
    assert va.apply_baseline("d.pptx", [failure], {"d.pptx": [failure]}) == [failure]


def test_sdk_output_marks_open_failures_as_tool_failures():
    line = json.dumps(
        {
            "path": "a.pptx",
            "opened": False,
            "errors": [
                {"id": "open", "description": "bad zip", "part": None, "node": None}
            ],
        }
    )
    (issue,) = va.parse_sdk_output(line)["a.pptx"]
    assert va.is_tool_failure(issue)


def test_a_pair_whose_validator_gave_no_result_fails(tmp_path, monkeypatch):
    cand = make_deck(tmp_path / "c.pptx", {"x.xml": "<a/>"})
    orac = make_deck(tmp_path / "o.pptx", {"x.xml": "<a/>"})
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{cand}\t{orac}\n")
    monkeypatch.setattr(
        va,
        "check_sdk",
        lambda paths, timeout: {
            str(p.resolve()): [va.TOOL_FAILURE + "no result for this file"]
            for p in paths
        },
    )
    assert va.main([str(manifest), "--only", "sdk"]) == 1


def test_bundle_counts_pairs_and_leaves_no_orphan(tmp_path, capsys):
    good_c = make_deck(tmp_path / "gc.pptx", {"x.xml": "<a/>"})
    good_o = make_deck(tmp_path / "go.pptx", {"x.xml": "<a/>"})
    lone_c = make_deck(tmp_path / "lc.pptx", {"x.xml": "<a/>"})
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{good_c}\t{good_o}\n{lone_c}\tgone.pptx\n")
    out = tmp_path / "bundle"
    assert va.main([str(manifest), "--bundle", str(out)]) == 1
    assert "bundled 1 of 2 artifact(s)" in capsys.readouterr().out
    copied = sorted(p.name for p in out.iterdir() if p.name != "manifest.txt")
    listed = [
        n
        for line in (out / "manifest.txt").read_text().splitlines()
        for n in line.split("\t")
    ]
    assert copied == sorted(listed)
    assert len(listed) == 2


def test_a_missing_manifest_is_a_clean_failure(tmp_path, capsys):
    assert va.main([str(tmp_path / "never-written.txt")]) == 1
    assert "does not exist" in capsys.readouterr().err


@pytest.mark.validity
def test_harness_manifest_pairs_validate_end_to_end(tmp_path):
    manifest = tmp_path / "artifacts.txt"
    env = {**os.environ, "RUSTY_PPTX_ARTIFACT_MANIFEST": str(manifest)}
    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/oracle/scenarios/test_open.py"]
        + ["--oracle-self", "-q", "-p", "no:cacheprovider"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert ran.returncode == 0, ran.stdout[-800:]
    pairs = va.read_artifacts(manifest)
    assert pairs and all(a.oracle is not None for a in pairs)
    assert va.main([str(manifest), "--min-count", "1"]) == 0


def fake_pdf(pages: int) -> bytes:
    head = f"%PDF-1.7\n1 0 obj\n<</Type/Pages/Count {pages}>>\nendobj\n"
    body = "".join(
        f"{n + 3} 0 obj\n<</Type/Page/Parent 1 0 R>>\nendobj\n" for n in range(pages)
    )
    return (head + body).encode()


def one_page_pdf(title: bytes, stream: bytes = b"") -> bytes:
    objects = (
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Count 1/Kids[3 0 R]>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 100 100]/Contents 5 0 R>>",
        b"<</Title " + title + b">>",
        b"<</Length %d>>\nstream\n" % len(stream) + stream + b"\nendstream",
    )
    pdf = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 6\n0000000000 65535 f \n"
    for offset in offsets:
        pdf += b"%010d 00000 n \n" % offset
    pdf += (
        b"trailer\n<</Size 6/Root 1 0 R/Info 4 0 R>>\nstartxref\n%d\n%%%%EOF\n" % xref
    )
    return bytes(pdf)


def fake_soffice(tmp_path, pdf: bytes | None, name="soffice.py", log=None):
    script = tmp_path / name
    script.write_text(
        "import pathlib, sys\n"
        "argv = sys.argv[1:]\n"
        f"log = {str(log)!r} if {log is not None} else None\n"
        "if log:\n"
        "    open(log, 'a').write('\\t'.join(argv) + '\\n')\n"
        "outdir = pathlib.Path(argv[argv.index('--outdir') + 1])\n"
        "outdir.mkdir(parents=True, exist_ok=True)\n"
        f"pdf = {pdf!r}\n"
        "if pdf is not None:\n"
        "    (outdir / (pathlib.Path(argv[-1]).stem + '.pdf')).write_bytes(pdf)\n",
        "utf-8",
    )
    return [sys.executable, str(script)]


def with_hidden_slide(path, source, slide="ppt/slides/slide1.xml", show="0"):
    with zipfile.ZipFile(source) as src, zipfile.ZipFile(path, "w") as out:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == slide:
                data = data.replace(b"<p:sld ", b'<p:sld show="%s" ' % show.encode(), 1)
                assert b'show="' in data
            out.writestr(info, data)
    return path


def test_pdf_page_count_counts_page_objects_not_the_tree():
    assert va.pdf_page_count(fake_pdf(3)) == 3
    assert va.pdf_page_count(fake_pdf(1)) == 1
    assert va.pdf_page_count(b"%PDF-1.7\n") == 0


@pytest.mark.parametrize("suffix", [b"1", b"-preview", b".png", b"#31"])
def test_pdf_page_count_requires_the_complete_page_name(suffix):
    data = fake_pdf(1) + b"9 0 obj\n<</Type/Page" + suffix + b">>\nendobj\n"
    assert va.pdf_page_count(data) == 1


def test_pdf_page_count_refuses_a_pdf_it_cannot_read():
    with pytest.raises(ValueError, match="object stream"):
        va.pdf_page_count(fake_pdf(2) + b"/Type/ObjStm")


def test_expected_pages_is_the_visible_slides_and_one_for_an_empty_deck():
    assert va.expected_pages(CORPUS / "minimal.pptx") == 1
    assert va.expected_pages(CORPUS / "sld-notes.pptx") == 2


def test_expected_pages_skips_a_hidden_slide(tmp_path):
    hidden = with_hidden_slide(tmp_path / "h.pptx", CORPUS / "sld-notes.pptx")
    assert va.expected_pages(hidden) == 1
    shown = with_hidden_slide(tmp_path / "s.pptx", CORPUS / "sld-notes.pptx", show="1")
    assert va.expected_pages(shown) == 2


def test_expected_pages_refuses_a_deck_it_cannot_read(tmp_path):
    junk = tmp_path / "junk.pptx"
    junk.write_bytes(b"not a zip")
    with pytest.raises(ValueError):
        va.expected_pages(junk)


def test_expected_pages_reports_a_relationship_without_target(tmp_path):
    deck = make_deck(
        tmp_path / "missing-target.pptx",
        {
            "_rels/.rels": (
                f'<Relationships xmlns="{va.NS_RELS}">'
                f'<Relationship Id="rId1" Type="{va.OFFICE_DOCUMENT}"/>'
                "</Relationships>"
            )
        },
    )
    with pytest.raises(ValueError, match=r"missing-target\.pptx: .*rId1.*Target"):
        va.expected_pages(deck)


def test_libreoffice_passes_the_expected_page_count(tmp_path):
    soffice = fake_soffice(tmp_path, fake_pdf(2))
    assert va.check_libreoffice(CORPUS / "sld-notes.pptx", soffice, 20) == []


@pytest.mark.parametrize(
    ("title", "stream"),
    [
        (b"(A \\(title\\) (with /Type /Page))", b""),
        (b"<2f54797065202f50616765>", b"% /Type /Page\n"),
    ],
)
def test_libreoffice_flags_a_wrong_page_count(tmp_path, title, stream):
    soffice = fake_soffice(tmp_path, one_page_pdf(title, stream))
    problems = va.check_libreoffice(CORPUS / "sld-notes.pptx", soffice, 20)
    assert problems and "1 page" in problems[0] and "expected 2" in problems[0]


def test_pdf_page_count_ignores_non_structural_names():
    pdf = one_page_pdf(b"(/ObjStm)")
    assert va.pdf_page_count(pdf + b"\n% <</Type/Page>>\n") == 1


def test_libreoffice_flags_a_pdf_without_pages(tmp_path):
    soffice = fake_soffice(tmp_path, b"%PDF-1.7\n")
    problems = va.check_libreoffice(CORPUS / "minimal.pptx", soffice, 20)
    assert problems and "0 page" in problems[0]


def test_libreoffice_flags_an_empty_pdf(tmp_path):
    soffice = fake_soffice(tmp_path, b"")
    problems = va.check_libreoffice(CORPUS / "minimal.pptx", soffice, 20)
    assert problems and "empty" in problems[0]


def test_libreoffice_takes_an_explicit_page_count(tmp_path):
    soffice = fake_soffice(tmp_path, fake_pdf(3))
    assert va.check_libreoffice(CORPUS / "sld-notes.pptx", soffice, 20, 3) == []
    assert va.check_libreoffice(CORPUS / "sld-notes.pptx", soffice, 20, 2)


def test_each_conversion_has_its_own_profile_and_outdir(tmp_path):
    log = tmp_path / "argv.log"
    soffice = fake_soffice(tmp_path, fake_pdf(1), log=log)
    for _ in range(2):
        assert va.check_libreoffice(CORPUS / "minimal.pptx", soffice, 20) == []
    runs = [line.split("\t") for line in log.read_text().splitlines()]
    profiles = [
        next(a for a in argv if a.startswith("-env:UserInstallation=")) for argv in runs
    ]
    outdirs = [argv[argv.index("--outdir") + 1] for argv in runs]
    assert len(set(profiles)) == len(set(outdirs)) == 2
    assert all(p.startswith("-env:UserInstallation=file:///") for p in profiles)


def test_manifest_pages_field_is_read_and_kept_in_a_bundle(tmp_path):
    manifest = tmp_path / "m.txt"
    cand = make_deck(tmp_path / "c.pptx", {"x.xml": "<a/>"})
    orac = make_deck(tmp_path / "o.pptx", {"x.xml": "<a/>"})
    manifest.write_text(f"{cand}\t{orac}\tpages=4\n{cand}\t\tpages=2\n{cand}\n")
    pairs = va.read_artifacts(manifest)
    assert [(a.oracle is not None, a.pages) for a in pairs] == [
        (True, 4),
        (False, 2),
        (False, None),
    ]
    out = tmp_path / "bundle"
    assert va.main([str(manifest), "--bundle", str(out)]) == 0
    assert [a.pages for a in va.read_artifacts(out / "manifest.txt")] == [4, 2, None]


def test_main_fails_on_a_wrong_page_count(tmp_path, monkeypatch, capsys):
    deck = CORPUS / "sld-notes.pptx"
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{deck}\n")
    monkeypatch.setattr(va, "find_soffice", lambda: fake_soffice(tmp_path, fake_pdf(1)))
    assert va.main([str(manifest), "--only", "libreoffice"]) == 1
    assert "expected 2" in capsys.readouterr().err
    manifest.write_text(f"{deck}\t\tpages=1\n")
    assert va.main([str(manifest), "--only", "libreoffice"]) == 0


@pytest.mark.validity
def test_libreoffice_page_count_matches_the_real_pdf(tmp_path):
    soffice = va.find_soffice()
    for name, pages in (("sld-notes.pptx", 2), ("minimal.pptx", 1)):
        assert va.check_libreoffice(CORPUS / name, soffice, 120) == []
    hidden = with_hidden_slide(tmp_path / "h.pptx", CORPUS / "sld-notes.pptx")
    assert va.check_libreoffice(hidden, soffice, 120) == []
    assert va.check_libreoffice(hidden, soffice, 120, 2)


def test_report_holds_what_each_check_found_per_artifact(tmp_path):
    bad = make_deck(tmp_path / "bad.pptx", {"x.xml": "<a>"})
    good = CORPUS / "minimal.pptx"
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{good}\n{bad}\n")
    report = tmp_path / "report.json"
    argv = [str(manifest), "--only", "xml", "--report", str(report)]
    assert va.main(argv) == 1
    found = json.loads(report.read_text())
    assert found[str(good)] == {
        "oracle": None,
        "xml": [],
        "sdk": None,
        "libreoffice": None,
        "tolerated": {"xml": [], "libreoffice": []},
    }
    assert "x.xml" in found[str(bad)]["xml"][0]


def test_report_has_the_page_count_of_each_conversion(tmp_path, monkeypatch):
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{CORPUS / 'sld-notes.pptx'}\n{CORPUS / 'minimal.pptx'}\n")
    soffice = fake_soffice(tmp_path, fake_pdf(1))
    monkeypatch.setattr(va, "find_soffice", lambda: soffice)
    report = tmp_path / "report.json"
    argv = [str(manifest), "--only", "libreoffice", "--report", str(report)]
    assert va.main(argv) == 1
    found = json.loads(report.read_text())
    pages = {pathlib.Path(k).name: v["libreoffice"]["pages"] for k, v in found.items()}
    assert pages == {"sld-notes.pptx": 1, "minimal.pptx": 1}
    assert found[str(CORPUS / "sld-notes.pptx")]["libreoffice"]["problems"]
    assert not found[str(CORPUS / "minimal.pptx")]["libreoffice"]["problems"]


def test_jobs_run_conversions_side_by_side(tmp_path, monkeypatch):
    marks = tmp_path / "marks"
    marks.mkdir()
    script = tmp_path / "rendezvous.py"
    script.write_text(
        "import pathlib, sys, time\n"
        "argv = sys.argv[1:]\n"
        f"marks = pathlib.Path({str(marks)!r})\n"
        "(marks / argv[-1].replace('/', '_')).write_text('here')\n"
        "end = time.monotonic() + 8\n"
        "while len(list(marks.iterdir())) < 2 and time.monotonic() < end:\n"
        "    time.sleep(0.05)\n"
        "if len(list(marks.iterdir())) < 2:\n"
        "    raise SystemExit(1)\n"
        "outdir = pathlib.Path(argv[argv.index('--outdir') + 1])\n"
        "outdir.mkdir(parents=True, exist_ok=True)\n"
        f"(outdir / (pathlib.Path(argv[-1]).stem + '.pdf')).write_bytes({fake_pdf(1)!r})\n",
        "utf-8",
    )
    monkeypatch.setattr(va, "find_soffice", lambda: [sys.executable, str(script)])
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{CORPUS / 'minimal.pptx'}\n{CORPUS / 'sld-blank.pptx'}\n")
    argv = [str(manifest), "--only", "libreoffice", "--jobs", "2"]
    assert va.main(argv) == 0


def test_match_oracle_tolerates_what_the_oracle_artifact_has_too(tmp_path):
    bad = make_deck(tmp_path / "bad.pptx", {"x.xml": "<a>"})
    also_bad = make_deck(tmp_path / "also.pptx", {"x.xml": "<a>"})
    good = make_deck(tmp_path / "good.pptx", {"x.xml": "<a/>"})
    same = tmp_path / "same.txt"
    same.write_text(f"{bad}\t{also_bad}\n")
    assert va.main([str(same), "--only", "xml"]) == 1
    assert va.main([str(same), "--only", "xml", "--match-oracle"]) == 0
    worse = tmp_path / "worse.txt"
    worse.write_text(f"{bad}\t{good}\n")
    assert va.main([str(worse), "--only", "xml", "--match-oracle"]) == 1
    lone = tmp_path / "lone.txt"
    lone.write_text(f"{bad}\n")
    assert va.main([str(lone), "--only", "xml", "--match-oracle"]) == 1


def test_match_oracle_applies_to_the_libreoffice_verdict_too(tmp_path, monkeypatch):
    cand = make_deck(tmp_path / "c.pptx", {"x.xml": "<a/>"})
    orac = make_deck(tmp_path / "o.pptx", {"x.xml": "<a/>"})
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{cand}\t{orac}\n")
    monkeypatch.setattr(va, "find_soffice", lambda: fake_soffice(tmp_path, None))
    assert va.main([str(manifest), "--only", "libreoffice"]) == 1
    assert va.main([str(manifest), "--only", "libreoffice", "--match-oracle"]) == 0


def exiting(tmp_path, code):
    script = tmp_path / f"exit{code}.py"
    script.write_text(f"raise SystemExit({code})\n", "utf-8")
    return [sys.executable, str(script)]


def sleeping(tmp_path):
    script = tmp_path / "sleeper.py"
    script.write_text("import time\ntime.sleep(30)\n", "utf-8")
    return [sys.executable, str(script)]


@pytest.mark.parametrize(
    "tool",
    [
        "missing",
        "exit 127",
        "killed by a signal",
        "timeout",
        "object stream",
        "empty pdf",
        "not a pdf",
    ],
)
def test_match_oracle_never_cancels_a_tool_failure(tmp_path, monkeypatch, tool):
    soffice = {
        "missing": None,
        "exit 127": exiting(tmp_path, 127),
        "killed by a signal": [
            sys.executable,
            "-c",
            "import os; os.kill(os.getpid(), 9)",
        ],
        "timeout": sleeping(tmp_path),
        "object stream": fake_soffice(tmp_path, fake_pdf(1) + b"/Type/ObjStm"),
        "empty pdf": fake_soffice(tmp_path, b""),
        "not a pdf": fake_soffice(tmp_path, b"PK not a pdf"),
    }[tool]
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{CORPUS / 'minimal.pptx'}\t{CORPUS / 'minimal.pptx'}\n")
    monkeypatch.setattr(va, "find_soffice", lambda: soffice)
    argv = [str(manifest), "--only", "libreoffice", "--timeout", "1"]
    assert va.main(argv) == 1
    assert va.main(argv + ["--match-oracle"]) == 1


def test_a_tool_failure_on_the_oracle_side_alone_fails_the_pair(tmp_path, monkeypatch):
    calls = []

    def once_ok_then_broken(path, soffice, timeout, pages=None):
        calls.append(path.name)
        if path.name == "minimal.pptx":
            return [va.TOOL_FAILURE + "libreoffice timed out after 1s"], None
        return [], 1

    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{CORPUS / 'sld-blank.pptx'}\t{CORPUS / 'minimal.pptx'}\n")
    monkeypatch.setattr(va, "find_soffice", lambda: ["soffice"])
    monkeypatch.setattr(va, "convert_and_count", once_ok_then_broken)
    assert va.main([str(manifest), "--only", "libreoffice", "--match-oracle"]) == 1


def test_match_oracle_still_tolerates_a_conversion_both_sides_cannot_do(
    tmp_path, monkeypatch
):
    manifest = tmp_path / "m.txt"
    manifest.write_text(f"{CORPUS / 'minimal.pptx'}\t{CORPUS / 'minimal.pptx'}\n")
    monkeypatch.setattr(va, "find_soffice", lambda: exiting(tmp_path, 1))
    assert va.main([str(manifest), "--only", "libreoffice"]) == 1
    assert va.main([str(manifest), "--only", "libreoffice", "--match-oracle"]) == 0


def test_new_sdk_issues_counts_repeats_of_one_signature():
    one = "Sch_Axis /ppt/charts/chart1.xml /c:axId[1]: negative"
    two = "Sch_Axis /ppt/charts/chart1.xml /c:axId[1]: another"
    assert va.new_sdk_issues([one], [one]) == []
    assert va.new_sdk_issues([one, two], [one]) == [two]
    assert va.new_sdk_issues([one, two], [two, one]) == []
    assert va.new_sdk_issues([one, one, one], [one, one]) == [one]


@pytest.mark.parametrize("jobs", [1, 4])
def test_match_oracle_converts_a_shared_oracle_once(tmp_path, monkeypatch, jobs):
    oracle = make_deck(tmp_path / "o.pptx", {"x.xml": "<a/>"})
    decks = [make_deck(tmp_path / f"c{n}.pptx", {"x.xml": "<a/>"}) for n in range(6)]
    manifest = tmp_path / "m.txt"
    manifest.write_text(
        "".join(
            f"{deck}\t{oracle}\tpages={1 + n // 4}\n" for n, deck in enumerate(decks)
        )
    )
    log = tmp_path / "argv.log"
    soffice = fake_soffice(tmp_path, fake_pdf(1), log=log)
    monkeypatch.setattr(va, "find_soffice", lambda: soffice)
    report = tmp_path / "report.json"
    argv = [str(manifest), "--only", "libreoffice", "--match-oracle"]
    assert va.main(argv + ["--jobs", str(jobs), "--report", str(report)]) == 0
    converted = [line.split("\t")[-1] for line in log.read_text().splitlines()]
    assert sorted(pathlib.Path(p).name for p in converted) == (
        [f"c{n}.pptx" for n in range(6)] + ["o.pptx"] * 2
    )
    # the verdict of each pair still comes from the oracle checked at that pair's page count
    tolerated = [
        v["tolerated"]["libreoffice"] for v in json.loads(report.read_text()).values()
    ]
    assert tolerated == [[]] * 4 + [["the pdf has 1 page(s), expected 2"]] * 2
