"""scripts/fetch_external_corpus.py against a local fake of GitHub; no network, no corpus."""

from __future__ import annotations

import hashlib
import http.server
import json
import pathlib
import sys
import threading
import urllib.parse

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import fetch_external_corpus as corpus_script
import gen_image_expected

COMMIT = "c" * 40
DECKS = {
    "data/one.pptx": b"first deck",
    "data/sub folder/two (2).potx": b"second deck",
    "data/big.pptx": b"x" * 200,
}


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class FakeGitHub(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        tree = [
            {
                "path": path.removeprefix("data/"),
                "type": "blob",
                "mode": "100644",
                "size": len(data),
                "sha": blob_sha(data),
            }
            for path, data in DECKS.items()
        ]
        tree.append(
            {
                "path": "readme.txt",
                "type": "blob",
                "mode": "100644",
                "size": 1,
                "sha": "0" * 40,
            }
        )
        self.pages = {
            f"/api/repos/o/r/contents?ref={COMMIT}": json.dumps(
                [{"name": "data", "type": "dir", "sha": "d" * 40}]
            ).encode(),
            f"/api/repos/o/r/git/trees/{'d' * 40}?recursive=1": json.dumps(
                {"truncated": False, "tree": tree}
            ).encode(),
        }
        for path, data in DECKS.items():
            self.pages[f"/raw/o/r/{COMMIT}/{urllib.parse.quote(path)}"] = data
        self.requests: list[tuple[str, str]] = []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append((self.path, self.headers["User-Agent"]))
        body = self.server.pages.get(self.path)
        self.send_response(200 if body is not None else 404)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *args):
        pass


@pytest.fixture
def github(monkeypatch):
    server = FakeGitHub()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    monkeypatch.setattr(corpus_script, "API", f"{base}/api")
    monkeypatch.setattr(corpus_script, "RAW", f"{base}/raw")
    monkeypatch.setattr(
        corpus_script,
        "SOURCES",
        (
            corpus_script.Source(
                "fake", "o/r", COMMIT, ("data",), "MIT", "LICENSE", "Fake authors."
            ),
        ),
    )
    monkeypatch.setattr(corpus_script, "PER_FILE_CAP", 100)
    monkeypatch.setattr(
        corpus_script,
        "screen",
        lambda path, python: {
            "producer": "unknown",
            "traits": ["macros"],
            "screen": {"result": "ok", "slides": 1, "charts": False},
        },
    )
    yield server
    server.shutdown()
    server.server_close()


def run(corpus: pathlib.Path, *args: str) -> int:
    return corpus_script.main(["--root", str(corpus), *args])


def load(corpus: pathlib.Path) -> dict:
    return tomllib.loads((corpus / "manifest.toml").read_text("utf-8"))


@pytest.fixture
def updated(github, tmp_path):
    assert run(tmp_path, "--update") == 0
    return tmp_path


def test_update_pins_every_presentation_file_and_records_the_skipped(updated):
    manifest = load(updated)
    assert manifest["sources"]["fake"]["commit"] == COMMIT
    assert manifest["sources"]["fake"]["attribution"] == "Fake authors."
    rows = {row["path"]: row for row in manifest["file"]}
    assert sorted(rows) == ["data/one.pptx", "data/sub folder/two (2).potx"]
    two = rows["data/sub folder/two (2).potx"]
    assert two["id"] == "fake/data/sub folder/two (2).potx"
    assert two["sha256"] == hashlib.sha256(b"second deck").hexdigest()
    assert two["size"] == len(b"second deck")
    assert two["url"].endswith(f"/{COMMIT}/data/sub%20folder/two%20%282%29.potx")
    assert two["license"] == "MIT"
    assert two["traits"] == ["macros"]
    assert two["screen"] == {"result": "ok", "slides": 1, "charts": False}
    [skipped] = manifest["skipped"]
    assert skipped["id"] == "fake/data/big.pptx"
    assert "per-file cap" in skipped["reason"]
    assert (updated / "fake/data/one.pptx").read_bytes() == b"first deck"


def test_the_total_cap_skips_what_no_longer_fits(github, tmp_path, monkeypatch):
    monkeypatch.setattr(corpus_script, "TOTAL_CAP", 12)
    assert run(tmp_path, "--update") == 0
    manifest = load(tmp_path)
    assert [row["path"] for row in manifest["file"]] == ["data/one.pptx"]
    assert any("total cap" in row["reason"] for row in manifest["skipped"])


def test_every_request_has_the_generic_user_agent(github, updated):
    assert github.requests
    assert {agent for _, agent in github.requests} == {"rusty-pptx-corpus-fetch"}


def test_update_refuses_bytes_that_are_not_the_pinned_blob(github, tmp_path, capsys):
    github.pages[f"/raw/o/r/{COMMIT}/data/one.pptx"] = b"other bytes"[:10]
    assert run(tmp_path, "--update") == 1
    assert "data/one.pptx" in capsys.readouterr().err
    assert not (tmp_path / "manifest.toml").exists()


def test_fetch_downloads_what_is_missing_and_then_nothing(github, updated):
    (updated / "fake/data/one.pptx").unlink()
    github.requests.clear()
    assert run(updated) == 0
    assert [path for path, _ in github.requests] == [f"/raw/o/r/{COMMIT}/data/one.pptx"]
    github.requests.clear()
    assert run(updated) == 0
    assert github.requests == []


def test_fetch_keeps_nothing_that_differs_from_the_manifest(github, updated, capsys):
    (updated / "fake/data/one.pptx").unlink()
    github.pages[f"/raw/o/r/{COMMIT}/data/one.pptx"] = b"FIRST DECK"
    assert run(updated) == 1
    assert "data/one.pptx" in capsys.readouterr().err
    assert not (updated / "fake/data/one.pptx").exists()


def test_verify_passes_offline_on_what_was_fetched(github, updated):
    github.requests.clear()
    assert run(updated, "--verify") == 0
    assert github.requests == []


def test_verify_fails_on_a_planted_hash_change(updated, capsys):
    (updated / "fake/data/one.pptx").write_bytes(b"first decK")
    assert run(updated, "--verify") == 1
    assert "modified: fake/data/one.pptx" in capsys.readouterr().err


def test_verify_fails_on_a_changed_manifest_hash(updated, capsys):
    path = updated / "manifest.toml"
    good = hashlib.sha256(b"first deck").hexdigest()
    path.write_text(path.read_text("utf-8").replace(good, "0" * 64), "utf-8")
    assert run(updated, "--verify") == 1
    assert "modified: fake/data/one.pptx" in capsys.readouterr().err


def test_verify_fails_on_a_missing_and_an_unlisted_file(updated, capsys):
    (updated / "fake/data/one.pptx").unlink()
    (updated / "fake/data/extra.pptx").write_bytes(b"stray")
    assert run(updated, "--verify") == 1
    err = capsys.readouterr().err
    assert "missing: fake/data/one.pptx" in err
    assert "unlisted: fake/data/extra.pptx" in err


def test_verify_fails_on_a_manifest_that_lists_nothing(tmp_path, capsys):
    (tmp_path / "manifest.toml").write_text("[sources]\n", "utf-8")
    assert run(tmp_path, "--verify") == 1
    assert "lists no files" in capsys.readouterr().err


@pytest.mark.parametrize(
    "source, path",
    [
        ("fake", "../escape.pptx"),
        ("fake", "/abs.pptx"),
        ("..", "a.pptx"),
        ("fake", "data/json.py"),
        ("fake", "data\\..\\a.pptx"),
    ],
)
def test_a_path_that_could_leave_the_corpus_is_refused(tmp_path, source, path):
    with pytest.raises(corpus_script.CorpusError):
        corpus_script.local_path(tmp_path, source, path)


def test_the_image_expectation_generator_does_not_walk_the_external_corpus(
    tmp_path, monkeypatch
):
    for tier in ("upstream", "external/fake"):
        folder = tmp_path / "tests" / "corpus" / tier
        folder.mkdir(parents=True)
        (folder / "picture.png").write_bytes(b"png")
    monkeypatch.setattr(gen_image_expected, "ROOT", tmp_path)
    assert list(gen_image_expected.corpus_cases()) == [
        "file:tests/corpus/upstream/picture.png"
    ]
