"""The discovery script files no difference: not a damaged PostScript-flavoured face, nor an
autohinter residual, nor a mutant that measures as its exact base does."""

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
import font_discovery as fd


def table_directory(tags_lengths):
    out = bytearray(
        b"\x00\x01\x00\x00" + len(tags_lengths).to_bytes(2, "big") + bytes(6)
    )
    for tag, length in tags_lengths:
        out += tag + bytes(4) + (0).to_bytes(4, "big") + length.to_bytes(4, "big")
    return bytes(out) + bytes(64)


AUTOHINTED = table_directory([(b"glyf", 8), (b"loca", 8), (b"head", 54)])
HINTED = table_directory([(b"fpgm", 8), (b"glyf", 8)])
CFF = b"OTTO" + table_directory([(b"CFF ", 8)])[4:]


def test_a_difference_on_an_autohinted_face_is_counted():
    for kinds in ({"value"}, {"verdict"}, {"phase"}, {"message"}, {"panic"}):
        assert fd.known_residual(kinds, AUTOHINTED) is None
        assert fd.known_residual(kinds, HINTED) is None


def test_a_panic_on_a_cff_face_is_counted():
    kinds = fd.classify({"1": []}, {"panic": True})
    assert kinds == {"panic"}
    assert fd.known_residual(kinds, CFF) is None


def test_a_size_a_face_refuses_is_compared_as_that_size_alone():
    refused = "OSError: invalid pixel size"
    cells = [[0, 0, 1, 1]]

    def row(first):
        return {str(size): first if size == 1 else cells for size in fd.SIZES}

    assert fd.classify(row(refused), row(refused)) == set()
    assert fd.classify(row(refused), row(cells)) == {"verdict"}
    assert fd.classify(row(refused), row("OSError: other")) == {"message"}


def test_no_difference_on_a_cff_face_is_filed():
    wrapped = b"ttcf" + bytes(8) + (16).to_bytes(4, "big") + CFF
    for data in (CFF, wrapped):
        for kinds in (
            {"value"},
            {"message"},
            {"verdict"},
            {"phase"},
            {"type"},
            {"panic"},
            {"value", "message"},
        ):
            assert fd.known_residual(kinds, data) is None


def test_a_mutant_that_measures_as_its_base_does_is_never_filed():
    for kinds in ({"value"}, {"message"}, {"verdict"}, {"value", "verdict"}):
        for data in (AUTOHINTED, HINTED, CFF):
            assert fd.known_residual(kinds, data, equivalent=True) is None


def test_equivalence_is_equality_of_the_pillow_outcome_with_the_base():
    base = {"1": [[0, 0, 3, 4]], "12": [[0, 1, 5, 6]]}
    assert fd.equivalent_to_base(base, dict(base))
    assert not fd.equivalent_to_base(base, {"open": "OSError: unknown file format"})
    assert not fd.equivalent_to_base(base, {**base, "1": [[0, 0, 3, 5]]})


def test_a_run_without_out_writes_its_budget_to_a_scratch_path(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(fd.tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(
        sys,
        "argv",
        ["font_discovery.py", "--seconds", "0", "--bases", "Mini-CFF.otf"]
        + ["--seed", "9"],
    )
    assert fd.main() == 0
    written = json.loads(
        (tmp_path / "font_discovery-seed9" / "budget.json").read_text()
    )
    assert written["seed"] == 9
    assert (
        str(tmp_path / "font_discovery-seed9" / "budget.json")
        in capsys.readouterr().out
    )


def test_a_run_writes_its_budget_before_it_starts(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        ["font_discovery.py", "--seconds", "0", "--bases", "Mini-CFF.otf"]
        + ["--seed", "7", "--out", str(tmp_path)],
    )
    assert fd.main() == 0
    written = json.loads((tmp_path / "budget.json").read_text())
    assert written["seed"] == 7 and written["seconds"] == 0
    first = capsys.readouterr().out.splitlines()[0]
    assert '"budget"' in first
