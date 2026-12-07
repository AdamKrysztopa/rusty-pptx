import io
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bench import fixtures, protocol


@pytest.mark.parametrize(
    "name", [n for n, f in protocol.FIXTURES.items() if f.committed]
)
def test_committed_fixtures_match_both_pins(name):
    data = fixtures.path(name).read_bytes()
    spec = protocol.FIXTURES[name]
    assert fixtures.content_digest(data) == spec.content_sha256
    assert fixtures.sha256(data) == spec.file_sha256


def test_on_demand_fixture_on_disk_is_checked_by_content_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(fixtures, "FIXTURE_DIR", tmp_path)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
    (tmp_path / "deck1000.pptx").write_bytes(buf.getvalue())
    with pytest.raises(SystemExit, match="content digest"):
        fixtures.ensure("deck1000")


def test_unpinned_fixture_is_refused(monkeypatch):
    spec = protocol.FIXTURES["deck10"]
    monkeypatch.setitem(
        protocol.FIXTURES,
        "deck10",
        protocol.Fixture(spec.slides, spec.seed, True, "", ""),
    )
    with pytest.raises(SystemExit, match="no content hash"):
        fixtures.ensure("deck10")


def test_content_digest_ignores_zip_metadata():
    a, b = io.BytesIO(), io.BytesIO()
    for buf, level in ((a, 1), (b, 9)):
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=level) as z:
            z.writestr("x.xml", "<a>" + "b" * 1000 + "</a>")
    assert a.getvalue() != b.getvalue()
    assert fixtures.content_digest(a.getvalue()) == fixtures.content_digest(
        b.getvalue()
    )
