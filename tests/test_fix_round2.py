"""Fix round 2 selectors: each runs the same script on python-pptx and rusty_pptx (a deadlock is a
timeout, so every case has its own process)."""

from __future__ import annotations

import subprocess
import sys

import pytest

ROOTS = pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])

SCRIPTS = {
    "slice-failure": """
from {root}.oxml import parse_xml
a, b = parse_xml('<r><a/><b/><c/></r>'), parse_xml('<s><x/></s>')
x = b[0]
try:
    a[::2] = [x]
except ValueError as e:
    print(str(e))
print('source', [c.tag for c in b], 'parent-preserved', x.getparent() is b)
""",
    "override-order": """
import io, zipfile
from {root}.opc.package import OpcPackage, Part
from {root}.opc.packuri import PackURI
pkg = OpcPackage(None)
a = Part(PackURI('/a.bin'), 'application/octet-stream', pkg, b'original')
class B(Part):
    @property
    def blob(self):
        a.blob = b'changed'
        return b'B'
b = B(PackURI('/b.bin'), 'application/octet-stream', pkg, b'ignored')
pkg.relate_to(a, 'urn:a'); pkg.relate_to(b, 'urn:b')
out = io.BytesIO(); pkg.save(out)
print('saved-a', zipfile.ZipFile(out).read('a.bin'), 'saved-b', zipfile.ZipFile(out).read('b.bin'))
""",
    "override-raises": """
import io, zipfile
from {root}.opc.package import OpcPackage, Part
from {root}.opc.packuri import PackURI
pkg = OpcPackage(None)
class Bad(Part):
    @property
    def blob(self):
        raise RuntimeError('no blob')
a = Part(PackURI('/a.bin'), 'application/octet-stream', pkg, b'a')
bad = Bad(PackURI('/b.bin'), 'application/octet-stream', pkg, b'b')
pkg.relate_to(a, 'urn:a'); pkg.relate_to(bad, 'urn:b')
out = io.BytesIO()
try:
    pkg.save(out)
except RuntimeError as e:
    print('raised', e)
print('members', zipfile.ZipFile(out).namelist())
""",
    "adopt-cached": """
import io, zipfile
from {root}.opc.package import OpcPackage, Part
from {root}.opc.packuri import PackURI
pkg = OpcPackage(None)
a = Part(PackURI('/a.bin'), 'application/octet-stream', None, b'a')
b = Part(PackURI('/b.bin'), 'application/octet-stream', None, b'b')
rid = a.relate_to(b, 'urn:b')
held = a.rels[rid]
print('before', held.target_ref)
pkg.relate_to(a, 'urn:a')
b.partname = PackURI('/renamed.bin')
print('after', held.target_ref)
out = io.BytesIO(); pkg.save(out)
print('rels', zipfile.ZipFile(out).read('_rels/a.bin.rels').decode())
""",
    "adopt-save-cache": """
import io
from {root}.opc.package import OpcPackage, Part
from {root}.opc.packuri import PackURI
pkg = OpcPackage(None)
a = Part(PackURI('/a.bin'), 'application/octet-stream', None, b'a')
b = Part(PackURI('/b.bin'), 'application/octet-stream', None, b'b')
rid = a.relate_to(b, 'urn:b')
held = a.rels[rid]
pkg.relate_to(a, 'urn:a')
pkg.save(io.BytesIO())
b.partname = PackURI('/renamed.bin')
print('after', held.target_ref)
""",
    "bound-pop-save-cache": """
import io
from {root}.opc.package import OpcPackage, Part
from {root}.opc.packuri import PackURI
pkg = OpcPackage(None)
a = Part(PackURI('/a.bin'), 'application/octet-stream', pkg, b'a')
b = Part(PackURI('/b.bin'), 'application/octet-stream', pkg, b'b')
rid = a.relate_to(b, 'urn:b')
pkg.relate_to(a, 'urn:a')
pkg.save(io.BytesIO())
b.partname = PackURI('/renamed.bin')
held = a.rels.pop(rid)
print('after', held.target_ref)
""",
    "relationship-init": """
from {root}.opc.package import _Relationship
seen = []
class Victim:
    def __del__(self):
        seen.append(rel._target)
rel = _Relationship('/', 'rId1', 'urn:t', 'External', Victim())
rel.__init__('/', 'rId1', 'urn:t', 'External', 'http://new')
print('ok', seen)
""",
    "relationships-init": """
from {root}.opc.package import _Relationships
seen = []
class Victim:
    def __del__(self):
        seen.append(len(rels))
rels = _Relationships(Victim())
rels.__init__('/')
print('ok', seen)
""",
    "package-init": """
from {root}.opc.package import OpcPackage
seen = []
class Victim:
    def __del__(self):
        seen.append(pkg._pkg_file)
pkg = OpcPackage(Victim())
pkg.__init__(None)
print('ok', seen)
""",
}


def run(root, mode):
    done = subprocess.run(
        [sys.executable, "-I", "-c", SCRIPTS[mode].format(root=root)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert done.returncode == 0, done.stderr[-600:]
    return done.stdout


@ROOTS
def test_rejected_slice_keeps_source(root):
    out = run(root, "slice-failure")
    assert "source ['x'] parent-preserved True" in out
    assert "attempt to assign sequence of size 1 to extended slice of size 2" in out


@ROOTS
def test_adopted_relationship_preserves_precached_target(root):
    out = run(root, "adopt-cached")
    assert "after b.bin" in out
    assert 'Target="b.bin"' in out


@ROOTS
@pytest.mark.parametrize("mode", ["adopt-save-cache", "bound-pop-save-cache"])
def test_saved_relationship_keeps_lazy_cache(root, mode):
    assert "after b.bin" in run(root, mode)


@ROOTS
def test_blob_override_runs_in_write_order(root):
    out = run(root, "override-order")
    assert "saved-a b'original'" in out
    assert "saved-b b'B'" in out


@ROOTS
def test_blob_override_error_leaves_the_earlier_members_written(root):
    out = run(root, "override-raises")
    assert "raised no blob" in out
    assert "'a.bin'" in out


@ROOTS
@pytest.mark.parametrize(
    "mode", ["relationship-init", "relationships-init", "package-init"]
)
def test_reinitialization_finalizer_can_reenter(root, mode):
    assert "ok" in run(root, mode)
