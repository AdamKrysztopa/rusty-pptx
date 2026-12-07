"""The Unicode generator check must verify every dispatcher."""

import pytest

from scripts import gen_printable


@pytest.mark.parametrize("require_all", [False, True])
def test_printable_checker_rejects_wrong_alpha_dispatch(
    tmp_path, monkeypatch, require_all
):
    tables, minors = gen_printable.committed()
    payload = dict(tables[minors[13]])
    payload["unicode"] = "15.1.0"
    original = gen_printable.OUT.read_text("utf-8")
    changed = original.replace("13 => PY_ALPHA_15_1_0,", "13 => PY_ALPHA_13_0_0,")
    assert changed != original
    path = tmp_path / "py_printable.rs"
    path.write_text(changed, encoding="utf-8")
    monkeypatch.setattr(gen_printable, "OUT", path)
    monkeypatch.setattr(gen_printable, "MINORS", [13])
    monkeypatch.setattr(gen_printable, "probe", lambda minor, required: payload)
    assert gen_printable.check(require_all) == 1
