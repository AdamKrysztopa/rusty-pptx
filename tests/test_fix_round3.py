"""Fix round 3 selectors: each runs the same script on python-pptx and rusty_pptx in its own process
(a deadlock is a timeout)."""

from __future__ import annotations

import subprocess
import sys

import pytest

ROOTS = pytest.mark.parametrize("root", ["pptx", "rusty_pptx"])

RENAME = """
import io, zipfile
from {root}.opc.package import OpcPackage, Part
from {root}.opc.packuri import PackURI
pkg = OpcPackage(None)
b = Part(PackURI('/b.bin'), 'application/octet-stream', pkg, b'B')
class A(Part):
    @property
    def blob(self):
        b.partname = PackURI('/renamed.bin')
        return b'A'
a = A(PackURI('/a.bin'), 'application/octet-stream', pkg, b'ignored')
rid = a.relate_to(b, 'urn:b')
held = a.rels[rid]
pkg.relate_to(a, 'urn:a')
out = io.BytesIO()
pkg.save(out)
with zipfile.ZipFile(out) as z:
    print('members', z.namelist())
    print('rels', z.read('_rels/a.bin.rels').decode())
print('target_ref', held.target_ref)
"""

# `load_from_xml` replaces the entries of a standalone collection whose values hold Python objects
# with comparison and finalizer callbacks; the replaced entries and the new rows must be handled
# without the collection's lock.
ESCAPES = """
from types import SimpleNamespace
from {root}.opc.package import _Relationships
from {root}.oxml import parse_xml
seen = []
rels = _Relationships('/')
mode = {mode!r}
if mode == 'sort':
    class RelType(str):
        def __lt__(self, other):
            seen.append(len(rels))
            return str.__lt__(self, other)
        def __gt__(self, other):
            seen.append(len(rels))
            return str.__gt__(self, other)
        def __eq__(self, other):
            seen.append(len(rels))
            return str.__eq__(self, other)
        __hash__ = str.__hash__
    rows = [SimpleNamespace(rId='rId%d' % n, reltype=RelType('urn:%d' % (9 - n)),
                            targetMode='External', target_ref='http://x/%d' % n)
            for n in (1, 2, 3, 4)]
    rels.load_from_xml('/', SimpleNamespace(relationship_lst=rows), {{}})
else:
    class Victim(str):
        def __del__(self):
            seen.append(len(rels))
    rels.get_or_add_ext_rel('urn:old', Victim('http://old'))
    rels.get_or_add_ext_rel('urn:older', Victim('http://older'))
    empty = parse_xml('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"/>')
    rels.load_from_xml('/', empty, {{}})
print('ok', mode, seen, flush=True)
"""


def run(script, **fmt):
    done = subprocess.run(
        [sys.executable, "-I", "-c", script.format(**fmt)],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert done.returncode == 0, done.stderr[-600:]
    return done.stdout


@ROOTS
def test_blob_override_rename_precedes_relationship_cache(root):
    out = run(RENAME, root=root)
    assert 'Target="renamed.bin"' in out, out
    assert "target_ref renamed.bin" in out, out


@pytest.mark.parametrize("mode", ["sort", "replace"])
def test_replacement_and_comparison_callbacks_reenter(mode):
    upstream = run(ESCAPES, root="pptx", mode=mode)
    ours = run(ESCAPES, root="rusty_pptx", mode=mode)
    assert ours.startswith("ok"), ours
    assert ours == upstream
