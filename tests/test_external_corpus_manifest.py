"""The tracked manifest of the external corpus; the decks themselves are not needed."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import fetch_external_corpus as corpus_script
import screen_external_deck as screener

CORPUS = REPO / "tests" / "corpus" / "external"
FIELDS = {
    "id",
    "source",
    "repo",
    "commit",
    "path",
    "url",
    "sha256",
    "size",
    "license",
    "producer",
    "traits",
    "screen",
}
SCREEN_FIELDS = {
    "ok": {"slides", "shapes", "charts", "tables", "pictures", "notes", "media"},
    "python_pptx_error": {"exception", "message"},
    "zip_bomb_guard": {"uncompressed", "compressed"},
    "timeout": set(),
    "memory": set(),
    "not_a_zip": set(),
}


@pytest.fixture(scope="module")
def manifest():
    return tomllib.loads((CORPUS / "manifest.toml").read_text("utf-8"))


def test_the_sources_are_the_ones_the_script_pins(manifest):
    pins = {s.id: (s.repo, s.commit, s.license) for s in corpus_script.SOURCES}
    assert {
        name: (row["repo"], row["commit"], row["license"])
        for name, row in manifest["sources"].items()
    } == pins
    for row in manifest["sources"].values():
        assert re.fullmatch(r"[0-9a-f]{40}", row["commit"])
        assert row["commit"] in row["license_url"]
        assert row["attribution"]


# A source or a folder lost from a listing would otherwise shrink the corpus unnoticed.
INVENTORY = {"poi": 101, "libreoffice": 460, "open-xml-sdk": 228}


def test_the_inventory_per_source(manifest):
    found = {name: 0 for name in manifest["sources"]}
    for row in manifest["file"]:
        found[row["source"]] += 1
    assert found == INVENTORY


def test_every_entry_has_the_fields_of_the_schema(manifest):
    optional = {"unread_parts", "traits_unread"}
    for row in manifest["file"]:
        assert FIELDS <= set(row) <= FIELDS | optional, row["id"]
        source = manifest["sources"][row["source"]]
        assert row["id"] == f"{row['source']}/{row['path']}"
        assert (row["repo"], row["commit"], row["license"]) == (
            source["repo"],
            source["commit"],
            source["license"],
        )
        assert row["url"].startswith(
            f"https://raw.githubusercontent.com/{row['repo']}/{row['commit']}/"
        )
        assert re.fullmatch(r"[0-9a-f]{64}", row["sha256"])
        assert 0 <= row["size"] <= corpus_script.PER_FILE_CAP
        assert row["producer"]
        assert set(row["traits"]) <= set(screener.TRAITS)
        screen = row["screen"]
        assert set(screen) == {"result"} | SCREEN_FIELDS[screen["result"]], row["id"]
        corpus_script.local_path(CORPUS, row["source"], row["path"])


def test_ids_are_unique_and_the_total_is_under_the_cap(manifest):
    rows = manifest["file"]
    assert len({row["id"].casefold() for row in rows}) == len(rows)
    assert sum(row["size"] for row in rows) <= corpus_script.TOTAL_CAP


def test_the_manifest_holds_no_local_path():
    text = (CORPUS / "manifest.toml").read_text("utf-8")
    assert not re.search(
        r"/(Users|home|private|tmp|var)/", text.replace("https://", "")
    )


def test_the_notice_names_every_source_and_its_licence(manifest):
    notice = (CORPUS / "NOTICE.md").read_text("utf-8")
    for name, row in manifest["sources"].items():
        assert f"(`{name}`): {row['license']}" in notice
        assert f"https://github.com/{row['repo']}" in notice


def test_git_ignores_the_decks_and_keeps_the_manifest():
    def ignored(path: str) -> bool:
        return (
            subprocess.run(
                ["git", "check-ignore", "-q", "--no-index", path], cwd=REPO, check=False
            ).returncode
            == 0
        )

    assert ignored("tests/corpus/external/poi/test-data/slideshow/a.pptx")
    for name in ("manifest.toml", "NOTICE.md", "README.md"):
        assert not ignored(f"tests/corpus/external/{name}")
    tracked = subprocess.run(
        ["git", "ls-files", "tests/corpus/external"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert not [p for p in tracked if p.lower().endswith(corpus_script.SUFFIXES)]
