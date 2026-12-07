import ast
import importlib.util
import io
import pathlib
import sys
import tarfile

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "scripts"


def bare_tomllib_imports(path: pathlib.Path) -> list[int]:
    tree = ast.parse(path.read_text("utf-8"))
    guarded = {
        id(node)
        for outer in ast.walk(tree)
        if isinstance(outer, ast.Try)
        for node in outer.body
    }
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        and any(alias.name == "tomllib" for alias in node.names)
        and id(node) not in guarded
    ]


def test_no_module_imports_tomllib_without_a_tomli_fallback():
    bare = {
        str(path.relative_to(REPO)): lines
        for root in (REPO / "tests", SCRIPTS)
        for path in root.rglob("*.py")
        if (lines := bare_tomllib_imports(path))
    }
    assert not bare, f"tomllib is absent before Python 3.11: {bare}"


def load(name: str, monkeypatch):
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SCRIPTS))


@pytest.fixture
def tarfile_without_filters(monkeypatch):
    monkeypatch.delattr(tarfile, "data_filter", raising=False)
    original = tarfile.TarFile.extractall

    def extractall(self, path=".", members=None, *, numeric_owner=False, **kw):
        if kw:
            raise TypeError(
                f"extractall() got an unexpected keyword argument {next(iter(kw))!r}"
            )
        return original(self, path, members, numeric_owner=numeric_owner)

    monkeypatch.setattr(tarfile.TarFile, "extractall", extractall)


def tar_bytes(member: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size = 2
        tar.addfile(info, io.BytesIO(b"ok"))
    return buffer.getvalue()


def test_vendor_upstream_unpacks_on_a_tarfile_without_extraction_filters(
    tmp_path, tarfile_without_filters, monkeypatch
):
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(tar_bytes("pkg/f.txt"))
    dest = tmp_path / "out"
    dest.mkdir()
    load("vendor_upstream", monkeypatch).unpack(archive, dest)
    assert (dest / "pkg" / "f.txt").read_bytes() == b"ok"


def test_check_vendor_unpacks_on_a_tarfile_without_extraction_filters(
    tmp_path, tarfile_without_filters, monkeypatch
):
    module = load("check_vendor", monkeypatch)
    module.unpack(tar_bytes(f"{module.CRATE}/f.txt"), tmp_path)
    assert (tmp_path / module.CRATE / "f.txt").read_bytes() == b"ok"
