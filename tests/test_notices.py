"""scripts/check_notices.py: every third-party origin carries its licence, and the wheel lists it."""

from __future__ import annotations

import hashlib
import pathlib
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
LIBFOO = "libfoo licence\n"


def sources(extra: str = "", libfoo_sha: str | None = None) -> str:
    sha = libfoo_sha or hashlib.sha256(LIBFOO.encode()).hexdigest()
    return f"""
[[source]]
name = "libfoo"
kind = "port"
files = ["crates/core/src/foo.rs"]
license_file = "LICENSES/libfoo.txt"
spdx = "MIT"
url = "https://example.invalid/COPYING"
sha256 = "{sha}"

[[source]]
name = "upstream"
kind = "copy"
files = ["python/rusty_pptx/**", "crates/core/templates/*", "crates/core/src/**"]
license_file = "LICENSES/upstream.txt"
spdx = "MIT"
url = "https://example.invalid/LICENSE"
sha256 = "{hashlib.sha256(b"upstream licence" + bytes([10])).hexdigest()}"

[[source]]
name = "own"
kind = "font"
files = ["tests/fonts/*.ttf"]
license_file = "LICENSE"
spdx = "MIT"

[[source]]
name = "forked"
kind = "vendored"
files = ["vendor/forked/**"]
license_file = "LICENSES/upstream.txt"
spdx = "MIT"
generated = "scripts/gen.py"
{extra}"""


LICENSE_FILES = '["LICENSE", "LICENSES/*.txt"]'


def tree(root: pathlib.Path, files: dict[str, str]) -> pathlib.Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    return root


def complete(root: pathlib.Path, **overrides: str | None) -> pathlib.Path:
    files = {
        "pyproject.toml": f"[project]\nname = 'x'\nlicense-files = {LICENSE_FILES}\n",
        "LICENSE": "own licence\n",
        "LICENSES/libfoo.txt": LIBFOO,
        "LICENSES/upstream.txt": "upstream licence\n",
        "LICENSES/SOURCES.toml": sources(),
        "crates/core/src/foo.rs": "//! A port of libfoo 1.0.\n",
        "crates/core/src/plain.rs": "//! Based on the upstream class.\n",
        "crates/core/templates/default.pptx": "deck",
        "contracts/value-type-copies.txt": "# copies\nutil.py  # a note\n",
        "python/rusty_pptx/util.py": "x = 1\n",
        "tests/fonts/Mini.ttf": "font",
        "vendor/forked/lib.rs": "// ported from upstream\n",
    }
    files.update({k: v for k, v in overrides.items()})
    return tree(root, {k: v for k, v in files.items() if v is not None})


def run(root: pathlib.Path) -> tuple[int, str]:
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts/check_notices.py"), "--root", str(root)],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout + done.stderr


def test_a_complete_tree_passes(tmp_path):
    code, out = run(complete(tmp_path))
    assert code == 0, out
    assert "notices: 4 sources, all covered" in out


@pytest.mark.parametrize(
    "files, message",
    [
        pytest.param(
            {"LICENSES/libfoo.txt": None},
            "libfoo: LICENSES/libfoo.txt does not exist",
            id="licence file missing",
        ),
        pytest.param(
            {
                "pyproject.toml": "[project]\nname = 'x'\n"
                "license-files = ['LICENSE', 'LICENSES/upstream.txt']\n"
            },
            "LICENSES/libfoo.txt is not in license-files",
            id="licence file not listed",
        ),
        pytest.param(
            {
                "pyproject.toml": "[project]\nname = 'x'\n"
                "license-files = ['LICENSES/*.txt']\n"
            },
            "LICENSE is not in license-files",
            id="root licence not listed",
        ),
        pytest.param(
            {"LICENSES/stray.txt": "stray\n"},
            "LICENSES/stray.txt belongs to no source",
            id="licence of no source",
        ),
        pytest.param(
            {"LICENSES/fonts/stray.txt": "stray\n"},
            "LICENSES/fonts/stray.txt is not in license-files",
            id="nested licence not listed",
        ),
        pytest.param(
            {
                "pyproject.toml": "[project]\nname = 'x'\n"
                "license-files = ['LICENSE', 'LICENSES/*.txt', 'NOTICE']\n"
            },
            "license-files entry 'NOTICE' matches no file",
            id="stale licence entry",
        ),
        pytest.param(
            {"LICENSES/libfoo.txt": "retyped licence\n"},
            "libfoo: LICENSES/libfoo.txt differs from the recorded sha256",
            id="edited third-party text",
        ),
        pytest.param(
            {"crates/core/src/new.rs": "//! A port of libbar 2.0.\n"},
            "crates/core/src/new.rs claims a port and no source names it",
            id="ported header under a glob only",
        ),
        pytest.param(
            {"crates/core/src/new.rs": "// ported from libbar\n"},
            "crates/core/src/new.rs claims a port and no source names it",
            id="ported from",
        ),
        pytest.param(
            {"crates/core/src/new.rs": "//! Adapted from libbar.\n"},
            "crates/core/src/new.rs claims a port and no source names it",
            id="adapted from",
        ),
        pytest.param(
            {"crates/core/src/new.rs": "//! The walks port libxml2 2.14.\n"},
            "crates/core/src/new.rs claims a port and no source names it",
            id="verb port",
        ),
        pytest.param(
            {"crates/other/src/new.rs": "/// Based on libbar.\n"},
            "crates/other/src/new.rs says 'based on' and no source covers it",
            id="based on, uncovered",
        ),
        pytest.param(
            {"contracts/value-type-copies.txt": "util.py\n../../crates/x.py\n"},
            "verbatim copy",
            id="copy path of no source",
        ),
        pytest.param(
            {"crates/other/templates/new.emf": "icon"},
            "bundled template crates/other/templates/new.emf is covered by no source",
            id="template",
        ),
        pytest.param(
            {"vendor/second/lib.rs": "fn f() {}\n"},
            "vendored file vendor/second/lib.rs is covered by no source",
            id="vendored crate",
        ),
        pytest.param(
            {"assets/New.otf": "font"},
            "font assets/New.otf is covered by no source",
            id="font",
        ),
    ],
)
def test_each_gap_fails(tmp_path, files, message):
    code, out = run(complete(tmp_path, **files))
    assert code == 1, out
    assert message in out, out


@pytest.mark.parametrize(
    "extra, message",
    [
        pytest.param(
            '\n[[source]]\nname = "gone"\nkind = "port"\nfiles = ["crates/gone.rs"]\n'
            'license_file = "LICENSE"\nspdx = "MIT"\n',
            "gone: crates/gone.rs matches no file",
            id="stale file entry",
        ),
        pytest.param(
            '\n[[source]]\nname = "bad"\nkind = "guess"\nfiles = ["LICENSE"]\n'
            'license_file = "LICENSE"\nspdx = "MIT"\n',
            "bad: kind is one of",
            id="unknown kind",
        ),
        pytest.param(
            '\n[[source]]\nname = "bare"\nkind = "port"\nfiles = ["LICENSE"]\n',
            "bare: missing license_file, spdx",
            id="missing keys",
        ),
        pytest.param(
            '\n[[source]]\nname = "unpinned"\nkind = "port"\nfiles = ["LICENSE"]\n'
            'license_file = "LICENSES/libfoo.txt"\nspdx = "MIT"\n',
            "unpinned: a third-party licence file records its url and sha256",
            id="no provenance",
        ),
    ],
)
def test_a_bad_inventory_fails(tmp_path, extra, message):
    code, out = run(
        complete(tmp_path, **{"LICENSES/SOURCES.toml": sources(extra=extra)})
    )
    assert code == 1, out
    assert message in out, out


FTL = (
    '\n[[source]]\nname = "ft"\nkind = "port"\nfiles = ["LICENSE"]\n'
    'license_file = "LICENSE"\nspdx = "FTL"\n'
)
NOTICE = 'notice = "LICENSES/ft-notice.txt"\n'
CREDIT = "This software is based in part on the work of\nthe FreeType Team.\n"
NOT_LISTING_THE_NOTICE = (
    "[project]\nname = 'x'\n"
    "license-files = ['LICENSE', 'LICENSES/libfoo.txt', 'LICENSES/upstream.txt']\n"
)


def ftl_tree(root: pathlib.Path, extra: str, **files: str) -> pathlib.Path:
    return complete(root, **{"LICENSES/SOURCES.toml": sources(extra=extra), **files})


def test_an_ftl_source_with_its_attribution_passes(tmp_path):
    code, out = run(
        ftl_tree(tmp_path, FTL + NOTICE, **{"LICENSES/ft-notice.txt": CREDIT})
    )
    assert code == 0, out


@pytest.mark.parametrize(
    "extra, files, message",
    [
        pytest.param(
            FTL,
            {},
            "ft: an FTL source names a notice that carries FreeType's attribution",
            id="no notice",
        ),
        pytest.param(
            FTL.replace('"FTL"', '"MIT AND FTL"'),
            {},
            "ft: an FTL source names a notice",
            id="in an expression",
        ),
        pytest.param(
            FTL + NOTICE,
            {},
            "ft: LICENSES/ft-notice.txt does not exist",
            id="notice missing",
        ),
        pytest.param(
            FTL + NOTICE,
            {"LICENSES/ft-notice.txt": "This software uses FreeType.\n"},
            "ft: LICENSES/ft-notice.txt does not say the software is based in part on",
            id="no statement",
        ),
        pytest.param(
            FTL + NOTICE,
            {
                "LICENSES/ft-notice.txt": CREDIT,
                "pyproject.toml": NOT_LISTING_THE_NOTICE,
            },
            "LICENSES/ft-notice.txt is not in license-files",
            id="notice not shipped",
        ),
        pytest.param(
            FTL + 'notice = "LICENSE"\n',
            {},
            "ft: LICENSE does not say",
            id="the licence text is not the notice",
        ),
    ],
)
def test_an_ftl_source_needs_its_attribution(tmp_path, extra, files, message):
    code, out = run(ftl_tree(tmp_path, extra, **files))
    assert code == 1, out
    assert message in out, out


def test_the_shipped_licence_text_alone_is_not_an_attribution(tmp_path):
    """FTL.TXT quotes the requirement, so naming it as the notice must not satisfy the gate."""
    text = (REPO / "LICENSES" / "FreeType-FTL.txt").read_text("utf-8")
    code, out = run(
        ftl_tree(
            tmp_path,
            FTL + NOTICE,
            **{"LICENSES/ft-notice.txt": text},
        )
    )
    assert code == 1, out
    assert "does not say" in out, out


def test_an_inventory_without_sources_fails(tmp_path):
    code, out = run(complete(tmp_path, **{"LICENSES/SOURCES.toml": ""}))
    assert code == 1, out
    assert "no [[source]]" in out


def test_this_repository_is_covered():
    code, out = run(REPO)
    assert code == 0, out


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_an_ignored_file_is_not_an_input(tmp_path):
    root = complete(
        tmp_path, **{".gitignore": "private/\n", "private/calibriz.ttf": "x"}
    )
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    code, out = run(root)
    assert code == 0, out
