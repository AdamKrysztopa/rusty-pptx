import hashlib
import pathlib
import shutil
import subprocess
import sys

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = pytest.importorskip("tomli")

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "vendor_upstream.py"
MANIFEST = pathlib.PurePosixPath("tests/corpus/manifest.toml")
REDISTRIBUTION = {"public", "private-lane", "unverified"}
MEDIA_SUFFIXES = {".png", ".jpeg", ".jpg", ".gif", ".bmp", ".tif", ".tiff"} | {
    ".wmf",
    ".emf",
    ".eps",
    ".mp4",
    ".ttf",
}
FIXTURE_DIRS = (
    "features/steps/test_files/",
    "tests/upstream_unit/src/test_files/",
)
ROW_KEYS = {"path", "sha256", "source", "licence", "redistribution", "purpose"}


def run(root, *args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def rows(root):
    with open(root / MANIFEST, "rb") as f:
        return tomllib.load(f)["file"]


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
        for p in root.rglob("*")
        if p.is_file()
    }


@pytest.fixture
def vendored(tmp_path):
    first = run(tmp_path)
    assert first.returncode == 0, first.stderr
    return tmp_path


def test_idempotent_and_hashes(vendored):
    before = snapshot(vendored)
    second = run(vendored)
    assert second.returncode == 0, second.stderr
    assert second.stdout == "up to date\n"
    assert snapshot(vendored) == before

    manifest = rows(vendored)
    for row in manifest:
        assert set(row) == ROW_KEYS, row
        assert row["redistribution"] in REDISTRIBUTION, row
        assert sha256(vendored / row["path"]) == row["sha256"], row["path"]
    paths = [row["path"] for row in manifest]
    assert paths == sorted(paths)
    assert len(set(paths)) == len(paths)

    on_disk = set(before) - {MANIFEST.as_posix()}
    assert on_disk == set(paths)

    for expected in (
        "tests/test_files/no-core-props.pptx",
        "crates/rusty-pptx-core/templates/default.pptx",
        "LICENSES/python-pptx.txt",
        "features/steps/test_files/extracted-pptx/[Content_Types].xml",
        "tests/upstream_unit/src/test_files/no-core-props.pptx",
        "tests/corpus/upstream/test.pptx",
    ):
        assert expected in paths
    for family in ("Carlito", "NotoSans"):
        for style in ("Regular", "Bold", "Italic", "BoldItalic"):
            assert f"tests/corpus/fonts/{family}-{style}.ttf" in paths
    for style in ("", "-Bold", "-Oblique", "-BoldOblique"):
        assert f"tests/corpus/fonts/DejaVuSans{style}.ttf" in paths

    committed = REPO / MANIFEST
    assert committed.read_bytes() == (vendored / MANIFEST).read_bytes()
    for row in rows(REPO):
        on_repo = REPO / row["path"]
        if on_repo.exists():
            assert sha256(on_repo) == row["sha256"], row["path"]


def test_modified_file_fails_loudly_and_force_restores(vendored):
    target = vendored / "features/steps/helpers.py"
    pristine = target.read_bytes()
    target.write_bytes(pristine + b"# local edit\n")

    result = run(vendored)
    assert result.returncode != 0
    assert "features/steps/helpers.py" in result.stderr
    assert target.read_bytes() == pristine + b"# local edit\n"

    forced = run(vendored, "--force")
    assert forced.returncode == 0, forced.stderr
    assert target.read_bytes() == pristine
    assert run(vendored).stdout == "up to date\n"


def test_private_lane_rows(vendored):
    private = [r for r in rows(vendored) if r["redistribution"] == "private-lane"]
    assert {r["path"] for r in private} == {
        "tests/private/calibriz.ttf",
        "features/steps/test_files/calibriz.ttf",
        "tests/upstream_unit/src/test_files/calibriz.ttf",
    }
    assert {r["sha256"] for r in private} == {
        "f41ccc168a602923e52188ab9940f7a324100bea1e87bb11e096155719b21d65"
    }
    for r in private:
        assert r["source"].startswith("python-pptx-1.0.2 sdist:")
        assert "Microsoft" in r["licence"]


def test_private_lane_not_tracked():
    top = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=REPO,
        check=False,
        capture_output=True,
        text=True,
    )
    if top.returncode != 0:
        pytest.skip("not a git checkout")
    tracked = set(
        subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    )
    private = [r["path"] for r in rows(REPO) if r["redistribution"] == "private-lane"]
    assert private
    for path in private:
        assert path not in tracked, path
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", path], cwd=REPO, check=False
        )
        assert ignored.returncode == 0, f"{path} is not gitignored"
    assert not any(p.endswith(".ttf") and "calibri" in p.lower() for p in tracked)


def test_fixture_media_is_unverified(vendored):
    manifest = rows(vendored)
    media = [
        r
        for r in manifest
        if r["path"].startswith(FIXTURE_DIRS)
        and pathlib.PurePosixPath(r["path"]).suffix.lower() in MEDIA_SUFFIXES
        and r["redistribution"] != "private-lane"
    ]
    names = {pathlib.PurePosixPath(r["path"]).name for r in media}
    assert {"sonic.gif", "CVS_LOGO.WMF", "python-powered.png", "cdw-logo.eps"} <= names
    assert {"monty-truth.png", "python-icon.jpeg", "just-two-mice.mp4"} <= names
    for r in media:
        assert r["redistribution"] == "unverified", r["path"]
        assert r["licence"] == "unverified: shipped in python-pptx 1.0.2 MIT sdist"
    flagged = {r["path"] for r in manifest if r["redistribution"] == "unverified"}
    assert flagged == {r["path"] for r in media}


def test_committed_rows_are_tracked():
    if shutil.which("git") is None or not (REPO / ".git").exists():
        pytest.skip("not a git checkout")
    tracked = set(
        subprocess.run(
            ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.splitlines()
    )
    for r in rows(REPO):
        if r["redistribution"] != "private-lane":
            assert r["path"] in tracked, r["path"]


def test_verify_accepts_the_committed_fixtures():
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--verify"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr


def test_verify_flags_a_modified_and_a_missing_fixture(tmp_path):
    rows = tomllib.loads((REPO / MANIFEST).read_text("utf-8"))["file"]
    public = [r for r in rows if r["redistribution"] != "private-lane"][:2]
    shutil.copytree(
        REPO / "tests" / "corpus",
        tmp_path / "tests" / "corpus",
        ignore=shutil.ignore_patterns("external"),
    )
    victim, gone = public
    for row in public:
        target = tmp_path / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / row["path"], target)
    (tmp_path / victim["path"]).write_bytes(b"tampered")
    (tmp_path / gone["path"]).unlink()
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--verify", "--root", str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert f"modified: {victim['path']}" in done.stderr
    assert f"missing: {gone['path']}" in done.stderr


def write_tiny_tree(root, body=b"data"):
    (root / "tests" / "corpus").mkdir(parents=True)
    target = root / "tests" / "x.bin"
    target.write_bytes(body)
    sha = hashlib.sha256(b"data").hexdigest()
    row = (
        f'[[file]]\npath = "tests/x.bin"\nsha256 = "{sha}"\nsource = "s"\nlicence = "l"\n'
        'redistribution = "public"\npurpose = "p"\n'
    )
    (root / MANIFEST).write_text(row)


def test_nothing_is_fetched_when_every_file_verifies(tmp_path, monkeypatch, capsys):
    sys.path.insert(0, str(SCRIPT.parent))
    import vendor_upstream as module

    write_tiny_tree(tmp_path)
    fetched = []

    def fetch(item):
        fetched.append(item.name)
        return tmp_path / "tests/x.bin"

    monkeypatch.setattr(module, "fetch", fetch)
    assert module.main(["--root", str(tmp_path)]) == 0
    assert fetched == []
    assert capsys.readouterr() == ("up to date\n", "")
    written = sorted(
        p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()
    )
    assert written == ["tests/corpus/manifest.toml", "tests/x.bin"]


def test_a_missing_or_changed_file_is_not_up_to_date(tmp_path):
    sys.path.insert(0, str(SCRIPT.parent))
    import vendor_upstream as module

    write_tiny_tree(tmp_path)
    assert module.up_to_date(tmp_path)
    (tmp_path / "tests" / "x.bin").write_bytes(b"other")
    assert not module.up_to_date(tmp_path)
    (tmp_path / "tests" / "x.bin").unlink()
    assert not module.up_to_date(tmp_path)


def test_oracle_environment_excludes_optional_olefile():
    import importlib.util

    sys.path.insert(0, str(SCRIPT.parent))
    import oracle_envs

    assert "olefile" not in oracle_envs.ORACLE_DISTS
    assert importlib.util.find_spec("olefile") is None
    oracle_envs.assert_no_olefile(sys.executable)
