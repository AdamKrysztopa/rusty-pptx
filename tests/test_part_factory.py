"""PartFactory callbacks, the cases T12's `LoadHook` could not express, against python-pptx:
a `load` that replaces the parse, one that returns a modified element, the package argument,
a registered `XmlPart` subclass, the `blob` setter's message and a failing registry."""

from __future__ import annotations

import io
import pathlib
import subprocess
import sys
import zipfile

import pptx.opc.package as upstream_package
import pptx.oxml as upstream_oxml
import pytest
import rusty_pptx.opc.package as native_package
import rusty_pptx.oxml as native_oxml

CORPUS = pathlib.Path(__file__).resolve().parent / "corpus" / "upstream"
DECK = CORPUS / "minimal.pptx"
CT_MASTER = (
    "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
)
MASTER = "ppt/slideMasters/slideMaster1.xml"
SIDES = pytest.mark.parametrize(
    "side", ["upstream", "native"], ids=["python-pptx", "rusty_pptx"]
)


def modules(side):
    if side == "upstream":
        return upstream_package, upstream_oxml
    return native_package, native_oxml


def deck_with(master_xml: bytes) -> io.BytesIO:
    out = io.BytesIO()
    with zipfile.ZipFile(DECK) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            dst.writestr(item, master_xml if item.filename == MASTER else data)
    out.seek(0)
    return out


class registered:
    """`PartFactory.part_type_for[content_type] = cls` for the duration of a block."""

    def __init__(self, pkg, content_type, cls):
        self.table, self.key, self.cls = (
            pkg.PartFactory.part_type_for,
            content_type,
            cls,
        )

    def __enter__(self):
        self.old = dict(self.table)
        self.table[self.key] = self.cls

    def __exit__(self, *exc):
        self.table.clear()
        self.table.update(self.old)


def master_of(package):
    return next(p for p in package.iter_parts() if "slideMaster1" in str(p.partname))


@SIDES
def test_load_that_replaces_the_parse_accepts_xml_the_parser_would_refuse(side):
    pkg, oxml = modules(side)

    class Lenient(pkg.XmlPart):
        @classmethod
        def load(cls, partname, content_type, package, blob):
            return cls(partname, content_type, package, element=oxml.parse_xml(b"<m/>"))

    with registered(pkg, CT_MASTER, Lenient):
        package = pkg.OpcPackage.open(deck_with(b"<broken"))
        master = master_of(package)
        assert type(master) is Lenient
        assert master.blob.endswith(b"<m/>")
        out = io.BytesIO()
        package.save(out)
    assert zipfile.ZipFile(out).read(MASTER).endswith(b"<m/>")


@SIDES
def test_load_returning_a_modified_element_is_what_the_part_serializes(side):
    pkg, oxml = modules(side)

    class Tagged(pkg.XmlPart):
        @classmethod
        def load(cls, partname, content_type, package, blob):
            element = oxml.parse_xml(blob)
            element.set("loaded-by", "Tagged")
            return cls(partname, content_type, package, element=element)

    with registered(pkg, CT_MASTER, Tagged):
        package = pkg.OpcPackage.open(str(DECK))
        out = io.BytesIO()
        package.save(out)
        assert master_of(package)._element.get("loaded-by") == "Tagged"
    assert b'loaded-by="Tagged"' in zipfile.ZipFile(out).read(MASTER)


@SIDES
def test_load_receives_the_package_being_opened(side):
    pkg, _ = modules(side)
    seen = []

    class Spy(pkg.Part):
        @classmethod
        def load(cls, partname, content_type, package, blob):
            seen.append(package)
            return super().load(partname, content_type, package, blob)

    with registered(pkg, "image/jpeg", Spy):
        package = pkg.OpcPackage.open(str(DECK))
        spies = [p for p in package.iter_parts() if isinstance(p, Spy)]
    assert len(seen) == 1 and seen[0] is package
    assert [p.package for p in spies] == [package]


@SIDES
def test_registered_xml_part_subclass_parses_at_open_and_names_itself_in_errors(side):
    pkg, _ = modules(side)

    class MySlideMaster(pkg.XmlPart):
        pass

    with registered(pkg, CT_MASTER, MySlideMaster):
        with pytest.raises(Exception) as bad:
            pkg.OpcPackage.open(deck_with(b"<broken"))
        assert type(bad.value).__name__ == "XMLSyntaxError"
        package = pkg.OpcPackage.open(str(DECK))
        master = master_of(package)
        assert type(master) is MySlideMaster and master.part is master
        with pytest.raises(AttributeError) as err:
            master.blob = b"x"
        message = str(err.value)
    if sys.version_info >= (3, 11):
        assert message == (
            f"property 'blob' of '{MySlideMaster.__qualname__}' object has no setter"
        )
    elif sys.version_info >= (3, 10):
        assert message == "can't set attribute 'blob'"
    else:
        assert message == "can't set attribute"


@SIDES
def test_registry_error_propagates_unchanged(side):
    pkg, _ = modules(side)

    class Refusing(dict):
        def __contains__(self, key):
            raise RuntimeError("the registry refuses " + key)

    saved = pkg.PartFactory.part_type_for
    try:
        pkg.PartFactory.part_type_for = Refusing()
        with pytest.raises(RuntimeError, match="the registry refuses"):
            pkg.OpcPackage.open(str(DECK))
    finally:
        pkg.PartFactory.part_type_for = saved


@SIDES
def test_failing_load_stops_the_open_with_its_own_exception(side):
    pkg, _ = modules(side)

    class Failing(pkg.Part):
        @classmethod
        def load(cls, partname, content_type, package, blob):
            raise KeyError("no " + str(partname))

    with registered(pkg, "image/jpeg", Failing), pytest.raises(KeyError) as err:
        pkg.OpcPackage.open(str(DECK))
    assert "no /docProps/thumbnail.jpeg" in str(err.value)


def packuri_of(side):
    import pptx.opc.packuri as upstream_packuri
    import rusty_pptx.opc.packuri as native_packuri

    return (upstream_packuri if side == "upstream" else native_packuri).PackURI


@pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])
def test_blob_truth_callback_can_reenter_part(root):
    """A blob whose `__bool__` reads the part must not find the part locked (a deadlock is
    a timeout, so each side runs in its own process)."""
    code = f"""
import {root}.opc.package as pkg

class Blob:
    def __bool__(self):
        return part.content_type == 'application/x'

part = pkg.Part(None, 'application/x', None, Blob())
assert type(part.blob).__name__ == 'Blob'

class Raising:
    def __bool__(self):
        raise RuntimeError('no truth')

broken = pkg.Part(None, 'application/x', None, Raising())
try:
    broken.blob
except RuntimeError as exc:
    assert str(exc) == 'no truth'
else:
    raise SystemExit('no error')
print('ok')
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0 and done.stdout.strip() == "ok", done.stderr[-800:]


@SIDES
def test_adopting_local_part_preserves_relationship_graph(side):
    pkg, _ = modules(side)
    URI = packuri_of(side)
    package = pkg.OpcPackage(None)
    a = pkg.Part(URI("/one.bin"), "application/octet-stream", None, b"one")
    b = pkg.Part(URI("/two.bin"), "application/octet-stream", None, b"two")
    c = pkg.Part(URI("/three.bin"), "application/octet-stream", None, b"three")
    b.relate_to(c, "urn:grandchild")
    a.relate_to(b, "urn:child")
    held = a.rels
    package.relate_to(a, "urn:root")
    out = io.BytesIO()
    package.save(out)
    names = zipfile.ZipFile(out).namelist()
    assert held is a.rels and len(a.rels) == 1
    assert sorted(names) == sorted(
        [
            "[Content_Types].xml",
            "_rels/.rels",
            "one.bin",
            "_rels/one.bin.rels",
            "two.bin",
            "_rels/two.bin.rels",
            "three.bin",
        ]
    )
    assert a.related_part("rId1") is b and b.related_part("rId1") is c


@SIDES
def test_popped_relationship_retains_its_target(side):
    pkg, _ = modules(side)
    package = pkg.OpcPackage(None)
    rid = package.relate_to("http://old", "urn:external", True)
    rel = package._rels.pop(rid)
    package.relate_to("http://new", "urn:external", True)
    assert rel.target_ref == "http://old"
    assert (rel.rId, rel.reltype, rel.is_external) == (rid, "urn:external", True)
    rid2 = package.relate_to("http://again", "urn:other", True)
    gone = package._rels.pop(rid2)
    assert gone.target_ref == "http://again" and rid2 not in package._rels


@SIDES
def test_save_consults_overridden_blob(side):
    pkg, _ = modules(side)
    URI = packuri_of(side)

    class Custom(pkg.Part):
        calls = 0

        @property
        def blob(self):
            type(self).calls += 1
            return b"override"

    package = pkg.OpcPackage(None)
    part = Custom(URI("/custom.bin"), "application/octet-stream", package, b"original")
    package.relate_to(part, "urn:custom")
    out = io.BytesIO()
    package.save(out)
    assert zipfile.ZipFile(out).read("custom.bin") == b"override"
    assert Custom.calls >= 1

    class Failing(pkg.Part):
        @property
        def blob(self):
            raise RuntimeError("blob refused")

    bad = Failing(URI("/bad.bin"), "application/octet-stream", package, b"x")
    package.relate_to(bad, "urn:bad")
    with pytest.raises(RuntimeError, match="blob refused"):
        package.save(io.BytesIO())
