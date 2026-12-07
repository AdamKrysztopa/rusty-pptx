"""llms.txt names files that exist, and llms-full.txt is what scripts/gen_llms.py gives."""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
GEN = REPO / "scripts" / "gen_llms.py"
RAW = "https://raw.githubusercontent.com/AdamKrysztopa/rusty-pptx/HEAD/"


def gen(*args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GEN), *args], capture_output=True, text=True, check=False
    )


def test_llms_full_is_current():
    done = gen("--check")
    assert done.returncode == 0, done.stderr


def test_a_drifted_or_absent_file_fails_the_check(tmp_path):
    out = tmp_path / "llms-full.txt"
    assert gen("--check", "--out", str(out)).returncode == 1
    assert gen("--out", str(out)).returncode == 0
    assert gen("--check", "--out", str(out)).returncode == 0
    out.write_bytes(out.read_bytes().replace(b"def parse(", b"def purse(", 1))
    done = gen("--check", "--out", str(out))
    assert done.returncode == 1 and "stale" in done.stderr


def test_llms_txt_follows_the_format_and_links_what_exists():
    text = (REPO / "llms.txt").read_text("utf-8")
    lines = text.splitlines()
    assert lines[0] == "# rusty-pptx"
    assert lines[2].startswith("> ")
    links = re.findall(r"^- \[[^\]]+\]\((\S+)\)", text, re.MULTILINE)
    assert links
    for link in links:
        assert link.startswith(RAW), link
        assert (REPO / link.removeprefix(RAW)).is_file(), link


def test_the_skill_has_its_frontmatter():
    text = (REPO / "docs" / "agents" / "rusty-pptx" / "SKILL.md").read_text("utf-8")
    front = text.split("---\n")[1]
    assert re.search(r"^name: rusty-pptx$", front, re.MULTILINE)
    assert re.search(r"^description: \S.{40,}$", front, re.MULTILINE)
