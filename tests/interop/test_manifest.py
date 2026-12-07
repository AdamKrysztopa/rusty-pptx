"""Standard-lane verification of the T34 real-deck corpus manifest."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys
import zipfile

import pytest

_MOD = sys.modules[__name__]

from tests.interop.corpus import (
    EXPORT_RECORDS_PATH,
    MANIFEST_PATH,
    MIN_DECK_COUNT,
    PRIVATE_ENV,
    REAL_CORPUS_DIR,
    REPO,
    REQUIRED_PRODUCERS,
    REQUIRED_TRAITS,
    DeckEntry,
    ExportRecord,
    check_git_privacy,
    check_git_snapshot_integrity,
    load_export_records,
    load_manifest,
    sha256_file,
    verify_export_record,
    verify_public_deck_package,
)


def test_manifest_exists_and_meets_minimum_deck_count():
    manifest = load_manifest(MANIFEST_PATH)
    assert len(manifest.decks) >= MIN_DECK_COUNT, (
        f"expected at least {MIN_DECK_COUNT} corpus decks, found {len(manifest.decks)}"
    )


def test_every_producer_is_covered_or_recorded_missing():
    manifest = load_manifest(MANIFEST_PATH)
    present = {d.producer for d in manifest.decks}
    missing = set(manifest.missing)
    overlap = present & missing
    assert not overlap, f"producers both present and in [missing]: {sorted(overlap)}"
    uncovered = set(REQUIRED_PRODUCERS) - (present | missing)
    assert not uncovered, (
        f"producers neither present nor recorded in [missing]: {sorted(uncovered)}"
    )


def test_required_traits_are_covered():
    manifest = load_manifest(MANIFEST_PATH)
    covered = {trait for d in manifest.decks for trait in d.traits}
    missing = set(REQUIRED_TRAITS) - covered
    assert not missing, f"required traits not covered by any deck: {sorted(missing)}"


def test_public_files_exist_match_hashes_and_have_no_orphans():
    records_path = REAL_CORPUS_DIR / "export-records.toml"
    problems = check_git_snapshot_integrity(
        repo=REPO,
        real_dir=REAL_CORPUS_DIR,
        manifest_path=MANIFEST_PATH,
        records_path=records_path if records_path.is_file() else None,
    )
    assert not problems, "\n".join(problems)


def test_export_records_match_manifest_and_git_index():
    manifest = load_manifest(MANIFEST_PATH)
    records = load_export_records(EXPORT_RECORDS_PATH)
    problems: list[str] = []
    for deck in manifest.decks:
        problems.extend(verify_export_record(deck, records, repo=REPO))
    problems.extend(
        check_git_snapshot_integrity(
            repo=REPO,
            real_dir=REAL_CORPUS_DIR,
            manifest_path=MANIFEST_PATH,
            records_path=EXPORT_RECORDS_PATH,
        )
    )
    assert not problems, "\n".join(problems)


def test_public_decks_match_claimed_core_traits():
    manifest = load_manifest(MANIFEST_PATH)
    records_path = REAL_CORPUS_DIR / "export-records.toml"
    records = load_export_records(records_path) if records_path.is_file() else None
    problems: list[str] = []
    for deck in manifest.decks:
        if deck.redistribution != "public":
            continue
        path = deck.resolve_path(root=REAL_CORPUS_DIR)
        problems.extend(
            verify_public_deck_package(deck, path, records=records, repo=REPO)
        )
    assert not problems, "\n".join(problems)


def test_no_private_deck_is_tracked_by_git():
    manifest = load_manifest(MANIFEST_PATH)
    problems = check_git_privacy(manifest, repo=REPO)
    assert not problems, "\n".join(problems)


def test_private_deck_resolves_under_private_corpus_env(tmp_path, monkeypatch):
    entry = DeckEntry(
        id="priv-sample",
        file="private:sample.pptx",
        sha256="0" * 64,
        producer="powerpoint",
        producer_version="16.94",
        authored="2026-11-27",
        traits=("text",),
        redistribution="private",
        license="confidential",
        source="owner private corpus",
        expected_pages=1,
    )
    monkeypatch.delenv(PRIVATE_ENV, raising=False)
    with pytest.raises(LookupError, match=PRIVATE_ENV):
        entry.resolve_path()
    monkeypatch.setenv(PRIVATE_ENV, str(tmp_path))
    assert entry.resolve_path() == (tmp_path / "real" / "sample.pptx").resolve()


@pytest.mark.parametrize(
    "bad_toml,match",
    [
        ('[missing]\nunknown = "x"\n', "unknown producer"),
        ('[missing]\nkeynote = "  "\n', "non-empty string"),
        (
            (
                '[[deck]]\nid = "a"\nfile = "../escape.pptx"\n'
                f'sha256 = "{"0" * 64}"\n'
                'producer = "libreoffice"\nproducer_version = "26.8"\n'
                'authored = "2026-11-27"\ntraits = ["text"]\n'
                'redistribution = "public"\nlicense = "MIT"\n'
                'source = "authored for rusty-pptx tests, MIT"\nexpected_pages = 1\n'
            ),
            "public file must be a canonical path",
        ),
        (
            (
                '[[deck]]\nid = "a"\nfile = "public/a.pptx"\nsha256 = "not-hex"\n'
                'producer = "libreoffice"\nproducer_version = "26.8"\n'
                'authored = "2026-11-27"\ntraits = ["text"]\n'
                'redistribution = "public"\nlicense = "MIT"\n'
                'source = "authored for rusty-pptx tests, MIT"\nexpected_pages = 1\n'
            ),
            "64 lowercase hex",
        ),
    ],
)
def test_manifest_loader_rejects_invalid_entries(tmp_path, bad_toml, match):
    bad = tmp_path / "manifest.toml"
    bad.write_text(bad_toml, encoding="utf-8")
    with pytest.raises(ValueError, match=match):
        load_manifest(bad)


def _init_git_repo(repo_dir: pathlib.Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.org"], cwd=repo_dir, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)


def _single_deck_manifest(
    *,
    deck_id: str = "d1",
    file_ref: str = "public/d1.pptx",
    sha256: str,
    producer: str = "libreoffice",
    producer_version: str = "26.8.3.1",
    traits: str = '["text"]',
    redistribution: str = "public",
    license_str: str = "MIT",
    source: str = "authored for rusty-pptx tests, MIT",
    expected_pages: int = 1,
    missing_block: str = (
        '[missing]\n"powerpoint" = "m"\n"google-slides" = "m"\n"keynote" = "m"\n'
    ),
) -> str:
    return (
        f"{missing_block}\n"
        "[[deck]]\n"
        f'id = "{deck_id}"\n'
        f'file = "{file_ref}"\n'
        f'sha256 = "{sha256}"\n'
        f'producer = "{producer}"\n'
        f'producer_version = "{producer_version}"\n'
        'authored = "2026-11-27"\n'
        f"traits = {traits}\n"
        f'redistribution = "{redistribution}"\n'
        f'license = "{license_str}"\n'
        f'source = "{source}"\n'
        f"expected_pages = {expected_pages}\n"
    )


def test_i1_relabelled_libreoffice_deck_as_keynote_is_rejected(tmp_path, monkeypatch):
    text = MANIFEST_PATH.read_text("utf-8")
    lines = [line for line in text.splitlines() if not line.startswith('"keynote" =')]
    mutated = "\n".join(lines).replace(
        'producer = "libreoffice"', 'producer = "keynote"', 1
    )
    mutated_manifest = tmp_path / "manifest.toml"
    mutated_manifest.write_text(mutated + "\n", encoding="utf-8")
    monkeypatch.setattr(_MOD, "MANIFEST_PATH", mutated_manifest)
    with pytest.raises(AssertionError, match="(?i)keynote|libreoffice|export record"):
        test_every_producer_is_covered_or_recorded_missing()
        test_public_decks_match_claimed_core_traits()


def test_i2_privacy_gate_rejects_staged_private_copies_repo_wide(tmp_path, monkeypatch):
    secret_bytes = (REAL_CORPUS_DIR / "public" / "lo-basic-text.pptx").read_bytes()
    secret_sha = sha256_file(REAL_CORPUS_DIR / "public" / "lo-basic-text.pptx")
    manifest_text = _single_deck_manifest(
        deck_id="priv-1",
        file_ref="private:secret.pptx",
        sha256=secret_sha,
        redistribution="private",
        license_str="confidential",
        source="owner private corpus",
    )

    for case_path in (
        "tests/private/real/secret.pptx",
        "tests/corpus/real/public/renamed.pptx",
        "docs/zażółć/secret.pptx",
        "docs/renamed_copy.bin",
    ):
        repo = tmp_path / case_path.replace("/", "_")
        repo.mkdir(parents=True)
        _init_git_repo(repo)
        mpath = repo / "tests" / "corpus" / "real" / "manifest.toml"
        mpath.parent.mkdir(parents=True, exist_ok=True)
        mpath.write_text(manifest_text, encoding="utf-8")
        leaked = repo / case_path
        leaked.parent.mkdir(parents=True, exist_ok=True)
        leaked.write_bytes(secret_bytes)
        subprocess.run(["git", "add", "."], cwd=repo, check=True)

        monkeypatch.setattr(_MOD, "REPO", repo)
        monkeypatch.setattr(_MOD, "MANIFEST_PATH", mpath)
        monkeypatch.setattr(_MOD, "REAL_CORPUS_DIR", mpath.parent)
        with pytest.raises(AssertionError):
            test_no_private_deck_is_tracked_by_git()


def test_i3_public_hash_gate_rejects_unstaged_or_corrupt_git_index(
    tmp_path, monkeypatch
):
    deck_bytes = (REAL_CORPUS_DIR / "public" / "lo-basic-text.pptx").read_bytes()
    deck_sha = sha256_file(REAL_CORPUS_DIR / "public" / "lo-basic-text.pptx")
    manifest_text = _single_deck_manifest(sha256=deck_sha, expected_pages=2)

    # Case A: file present on disk with right hash, but removed from Git index
    repo_a = tmp_path / "repo_a"
    repo_a.mkdir()
    _init_git_repo(repo_a)
    real_a = repo_a / "tests" / "corpus" / "real"
    pub_a = real_a / "public"
    pub_a.mkdir(parents=True)
    mpath_a = real_a / "manifest.toml"
    mpath_a.write_text(manifest_text, encoding="utf-8")
    (pub_a / "d1.pptx").write_bytes(deck_bytes)
    subprocess.run(
        ["git", "add", "tests/corpus/real/manifest.toml"], cwd=repo_a, check=True
    )

    monkeypatch.setattr(_MOD, "REPO", repo_a)
    monkeypatch.setattr(_MOD, "REAL_CORPUS_DIR", real_a)
    monkeypatch.setattr(_MOD, "MANIFEST_PATH", mpath_a)
    with pytest.raises(AssertionError, match="(?i)not a regular tracked blob"):
        test_public_files_exist_match_hashes_and_have_no_orphans()

    # Case B: different bytes staged in Git index while valid bytes remain on disk
    repo_b = tmp_path / "repo_b"
    repo_b.mkdir()
    _init_git_repo(repo_b)
    real_b = repo_b / "tests" / "corpus" / "real"
    pub_b = real_b / "public"
    pub_b.mkdir(parents=True)
    mpath_b = real_b / "manifest.toml"
    mpath_b.write_text(manifest_text, encoding="utf-8")
    (pub_b / "d1.pptx").write_bytes(b"corrupt-staged-bytes")
    subprocess.run(["git", "add", "."], cwd=repo_b, check=True)
    (pub_b / "d1.pptx").write_bytes(deck_bytes)

    monkeypatch.setattr(_MOD, "REPO", repo_b)
    monkeypatch.setattr(_MOD, "REAL_CORPUS_DIR", real_b)
    monkeypatch.setattr(_MOD, "MANIFEST_PATH", mpath_b)
    with pytest.raises(AssertionError, match="(?i)Git index blob sha256"):
        test_public_files_exist_match_hashes_and_have_no_orphans()


def test_i4_duplicate_file_or_sha256_is_rejected(tmp_path):
    sha_a = "a" * 64
    sha_b = "b" * 64
    dup_file_toml = _single_deck_manifest(
        deck_id="d1", file_ref="public/same.pptx", sha256=sha_a
    ) + _single_deck_manifest(
        deck_id="d2",
        file_ref="public/same.pptx",
        sha256=sha_b,
        missing_block="",
    )
    p1 = tmp_path / "dup_file.toml"
    p1.write_text(dup_file_toml, encoding="utf-8")
    with pytest.raises(ValueError, match="(?i)duplicate.*file"):
        load_manifest(p1)

    dup_sha_toml = _single_deck_manifest(
        deck_id="d1", file_ref="public/one.pptx", sha256=sha_a
    ) + _single_deck_manifest(
        deck_id="d2",
        file_ref="public/two.pptx",
        sha256=sha_a,
        missing_block="",
    )
    p2 = tmp_path / "dup_sha.toml"
    p2.write_text(dup_sha_toml, encoding="utf-8")
    with pytest.raises(ValueError, match="(?i)duplicate.*sha256"):
        load_manifest(p2)


def test_i5_confidential_licence_and_missing_third_party_evidence_rejected(tmp_path):
    bad = tmp_path / "manifest.toml"
    bad.write_text(
        _single_deck_manifest(
            sha256="c" * 64,
            redistribution="public",
            license_str="confidential",
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="(?i)unapproved license"):
        load_manifest(bad)

    third_party = DeckEntry(
        id="tp-1",
        file="public/tp-1.pptx",
        sha256="d" * 64,
        producer="libreoffice",
        producer_version="26.8.3.1",
        authored="2026-11-27",
        traits=("text",),
        redistribution="public",
        license="CC-BY-4.0",
        source="https://example.org/third-party.pptx",
        expected_pages=1,
    )
    rec = ExportRecord(
        sha256="d" * 64,
        producer="libreoffice",
        producer_version="26.8.3.1",
        method="downloaded",
        verified_at="2026-11-27",
        license="CC-BY-4.0",
        source="https://example.org/third-party.pptx",
        redistribution_evidence="LICENSES/does-not-exist.txt",
    )
    problems = verify_export_record(third_party, {rec.sha256: rec}, repo=REPO)
    assert problems and "LICENSES/" in problems[0]


def test_i6_spoofed_macro_comment_and_unreferenced_slide_part_rejected(
    tmp_path, monkeypatch
):
    real_dir = tmp_path / "real"
    pub_dir = real_dir / "public"
    pub_dir.mkdir(parents=True)

    # Case A: .pptm with regular presentation content type + <!-- macroEnabled --> comment
    src_macro = REAL_CORPUS_DIR / "public" / "pp-macro-basic.pptm"
    src_two = REAL_CORPUS_DIR / "public" / "lo-basic-text.pptx"
    spoof_macro = pub_dir / "spoof-macro.pptm"
    with zipfile.ZipFile(src_macro) as zin, zipfile.ZipFile(spoof_macro, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info)
            if info.filename == "[Content_Types].xml":
                data = data.replace(
                    b"presentation.macroEnabled.main+xml",
                    b"presentation.main+xml",
                )
                data = data.replace(b"</Types>", b"<!-- macroEnabled --></Types>")
            zout.writestr(info, data)
    m_macro = real_dir / "manifest.toml"
    m_macro.write_text(
        _single_deck_manifest(
            deck_id="spoof-macro",
            file_ref="public/spoof-macro.pptm",
            sha256=sha256_file(spoof_macro),
            producer="powerpoint",
            producer_version="16.94",
            traits='["macro"]',
            expected_pages=2,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(_MOD, "REAL_CORPUS_DIR", real_dir)
    monkeypatch.setattr(_MOD, "MANIFEST_PATH", m_macro)
    with pytest.raises(AssertionError, match="(?i)presentation content type"):
        test_public_decks_match_claimed_core_traits()

    # Case B: remove second <p:sldId> from ppt/presentation.xml while leaving slide2.xml in ZIP
    spoof_pages = pub_dir / "spoof-pages.pptx"
    with zipfile.ZipFile(src_two) as zin, zipfile.ZipFile(spoof_pages, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info)
            if info.filename == "ppt/presentation.xml":
                matches = list(re.finditer(rb"<p:sldId\b[^>]*/>", data))
                assert len(matches) == 2
                span = matches[1].span()
                data = data[: span[0]] + data[span[1] :]
            zout.writestr(info, data)
    m_pages = real_dir / "manifest.toml"
    m_pages.write_text(
        _single_deck_manifest(
            deck_id="spoof-pages",
            file_ref="public/spoof-pages.pptx",
            sha256=sha256_file(spoof_pages),
            producer="libreoffice",
            producer_version="26.8.3.1",
            traits='["text"]',
            expected_pages=2,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(_MOD, "MANIFEST_PATH", m_pages)
    with pytest.raises(AssertionError, match="(?i)active slide"):
        test_public_decks_match_claimed_core_traits()

    # Case C: commented-out extLst in XML cannot satisfy the extensions trait
    spoof_ext = pub_dir / "spoof-ext.pptx"
    with zipfile.ZipFile(src_two) as zin, zipfile.ZipFile(spoof_ext, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info)
            if info.filename == "ppt/slides/slide1.xml":
                data = data.replace(
                    b"</p:sld>", b"<!-- <p:extLst><p:ext/></p:extLst> --></p:sld>"
                )
            zout.writestr(info, data)
    m_ext = real_dir / "manifest.toml"
    m_ext.write_text(
        _single_deck_manifest(
            deck_id="spoof-ext",
            file_ref="public/spoof-ext.pptx",
            sha256=sha256_file(spoof_ext),
            producer="libreoffice",
            producer_version="26.8.3.1",
            traits='["extensions"]',
            expected_pages=2,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(_MOD, "MANIFEST_PATH", m_ext)
    with pytest.raises(AssertionError, match="(?i)extLst"):
        test_public_decks_match_claimed_core_traits()


def _deck_with_traits(deck_id: str, traits: tuple[str, ...]) -> DeckEntry:
    deck = next(d for d in load_manifest(MANIFEST_PATH).decks if d.id == deck_id)
    return DeckEntry(**{**deck.__dict__, "traits": traits})


def test_hyperlinks_trait_needs_a_reachable_hyperlink():
    plain = _deck_with_traits("lo-basic-text", ("text", "hyperlinks"))
    problems = verify_public_deck_package(
        plain, plain.resolve_path(root=REAL_CORPUS_DIR)
    )
    assert any("hyperlink" in p for p in problems), problems
    linked = _deck_with_traits("pp-hyperlinks-actions", ("hyperlinks",))
    assert not [
        p
        for p in verify_public_deck_package(
            linked, linked.resolve_path(root=REAL_CORPUS_DIR)
        )
        if "hyperlink" in p
    ]
