"""Reproduce the chart writer goldens with the pinned python-pptx oracle."""

import shutil
import subprocess
import sys

from scripts import dump_chart_writer_goldens as goldens


def test_check_depends_on_fixture_bytes_and_not_generator_source(tmp_path):
    fixtures = tmp_path / goldens.OUT.relative_to(goldens.REPO)
    shutil.copytree(goldens.OUT, fixtures)
    script = tmp_path / "scripts/dump_chart_writer_goldens.py"
    script.parent.mkdir()
    shutil.copyfile(goldens.__file__, script)

    def check():
        return subprocess.run(
            [sys.executable, "-I", str(script), "--check"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    original = check()
    assert original.returncode == 0, (original.stdout, original.stderr)
    with script.open("a", encoding="utf-8") as stream:
        stream.write("\n# Editorial change with no effect on the generated files.\n")
    edited = check()
    assert edited.returncode == 0, (edited.stdout, edited.stderr)

    name = "xml/area__one.xml"
    fixture = fixtures / name
    fixture.write_bytes(fixture.read_bytes() + b"\n")
    stale = check()
    assert stale.returncode == 1
    assert stale.stdout == ""
    assert stale.stderr == f"dump_chart_writer_goldens: {name} is stale\n"


def test_check_rejects_a_nested_templates_json(tmp_path, monkeypatch, capsys):
    fixtures = tmp_path / "chart_writer"
    shutil.copytree(goldens.OUT, fixtures)
    monkeypatch.setattr(goldens, "OUT", fixtures)
    assert goldens.main(["--check"]) == 0
    shutil.copyfile(fixtures / "templates.json", fixtures / "rewrite/templates.json")
    assert goldens.main(["--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        captured.err == "dump_chart_writer_goldens: rewrite/templates.json is stale\n"
    )
