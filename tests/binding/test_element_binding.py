"""The element and part bindings through the handle: what a read costs (R24) and identity across
moves (R25)."""

from __future__ import annotations

import gc
import pathlib
import subprocess
import sys
import threading
import weakref

import pytest
from rusty_pptx.opc.package import OpcPackage, XmlPart
from rusty_pptx.oxml import parse_xml
from rusty_pptx.oxml.ns import nsdecls

from tests.binding_support import native

REPO = pathlib.Path(__file__).resolve().parents[2]
CORPUS = REPO / "tests" / "corpus" / "upstream"
READS = 20_000
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def deck(name="dml-fill.pptx"):
    package = OpcPackage.open(str(CORPUS / name))
    slide = next(
        p for p in package.iter_parts() if str(p.partname).startswith("/ppt/slides/")
    )
    return package, slide


def counted(fn):
    nat = native()
    fn()
    nat._handle_stats_reset()
    for _ in range(READS):
        fn()
    return nat._handle_stats()


def test_element_reads_take_one_lock_entry_and_no_gil_release():
    _, slide = deck()
    tree = slide._element[0][0]
    sp = tree[2]
    holder = [sp, sp[0], sp[0][0]]
    cnv = holder[2]
    for label, fn, allocs in (
        ("get", lambda: cnv.get("name"), 2),
        ("text", lambda: cnv.text, 0),
        ("len", lambda: len(tree), 0),
        ("index of an interned child", lambda: tree[2], 0),
    ):
        stats = counted(fn)
        print(label, stats)
        assert stats["fast"] == READS, label
        assert stats["contended"] == stats["detached"] == 0, label
        assert stats["rust_allocs"] <= allocs * READS, label
    assert holder
    first_tag = cnv.tag
    stats = counted(lambda: cnv.tag)
    assert cnv.tag is first_tag
    assert stats["fast"] == stats["contended"] == stats["detached"] == 0, (
        "a held element answers its tag from the wrapper"
    )
    assert stats["rust_allocs"] == 0
    content_type = slide.content_type
    stats = counted(lambda: slide.content_type)
    assert slide.content_type is content_type
    assert stats["fast"] == stats["contended"] == stats["detached"] == 0
    assert stats["rust_allocs"] == 0
    stats = counted(lambda: slide._element)
    assert stats["fast"] == 0 and stats["rust_allocs"] == 0, (
        "the root is kept by its part"
    )


def test_a_relationship_read_after_the_first_costs_no_lock_entry():
    _, slide = deck()
    first = slide.rels["rId1"]
    stats = counted(lambda: slide.rels["rId1"])
    print(stats)
    assert stats["fast"] == 0 and stats["detached"] == 0
    assert slide.rels["rId1"] is first


def test_binding_a_generated_shape_method_does_not_copy_its_name():
    shape = parse_xml(f"<p:sp {nsdecls('p')}/>")
    stats = counted(lambda: shape.get_or_add_txBody)
    assert stats["rust_allocs"] == 0
    body = shape.get_or_add_txBody()
    assert body is shape.txBody


def test_installing_xml_descriptors_does_not_copy_declaration_names():
    # Repeat the import's registration in an isolated interpreter. Removing the descriptors
    # ensures the measured pass actually installs them, even if it learns to skip existing ones.
    code = """
import sys

from rusty_pptx import _native

kinds = {'_GeneratedFunction', '_GeneratedProperty', '_HandProperty'}
classes = {
    cls for name, module in tuple(sys.modules.items())
    if name.startswith('rusty_pptx.oxml') and module is not None
    for cls in vars(module).values() if isinstance(cls, type)
}
descriptors = [
    (cls, name, type(descriptor))
    for cls in classes for name, descriptor in vars(cls).items()
    if type(descriptor).__name__ in kinds
]
assert {cls.__name__ for _, _, cls in descriptors} == kinds
for cls, name, _ in descriptors:
    delattr(cls, name)

_native._handle_stats_reset()
_native._apply_docstrings('rusty_pptx')
allocations = _native._handle_stats()['rust_allocs']

assert all(type(vars(cls).get(name)) is kind for cls, name, kind in descriptors)
# The declaration walk currently needs 284 Rust allocations, mostly for module paths.
# Leave room for new declarations, while catching a copy for each property in either family.
assert allocations <= 320, f'XML descriptor registration made {allocations} Rust allocations'
"""
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr


def test_a_wrapper_miss_takes_one_lock_entry_like_a_hit():
    _, slide = deck()
    tree = slide._element[0][0]
    parent_held = tree[2]
    held = [parent_held[0]]
    stats = counted(lambda: held[0].getparent())
    assert stats["fast"] == READS, "the parent is held: one entry per call"
    held.clear()
    gc.collect()
    stats = counted(lambda: parent_held[0])
    assert stats["fast"] == READS, (
        "a dropped wrapper is rebuilt with its pin from the lookup"
    )


def test_iterator_wrapper_miss_uses_one_lock_entry():
    _, slide = deck()
    tree = slide._element[0][0]
    kinds = (
        ("iterchildren", lambda: tree.iterchildren()),
        ("reversed", lambda: reversed(tree)),
        ("iterchildren with a tag", lambda: tree.iterchildren(P + "sp")),
        (
            "iterchildren with a tag skipping the first",
            lambda: tree.iterchildren(P + "pic"),
        ),
    )
    for label, make in kinds:
        stats = counted(make)
        print(label, stats)
        assert stats["fast"] == READS, label
    iterator = iter(tree)
    first = next(iterator)
    del first
    gc.collect()

    def step():
        local = iter(tree)
        next(local)
        next(local)

    stats = counted(step)
    assert stats["fast"] == 3 * READS, "one entry to start and one for each advance"
    assert iterator is not None


def test_move_between_packages_keeps_the_wrapper_and_rekeys_the_registry():
    nat = native()
    _, a = deck("dml-fill.pptx")
    _, b = deck("ph-inherit-props.pptx")
    a_tree, b_tree = a._element[0][0], b._element[0][0]
    shape = a_tree[2]
    inner = shape[0][0]
    tag, name = inner.tag, inner.get("name")
    before = nat._registry_size()
    b_tree.append(shape)
    assert shape.getparent() is b_tree and b_tree[-1] is shape
    assert shape[0][0] is inner and inner.tag == tag and inner.get("name") == name
    assert nat._registry_size() <= before + 2
    assert shape not in list(a_tree)
    a_tree.append(shape)
    assert shape.getparent() is a_tree and a_tree[-1] is shape and shape[0][0] is inner


def test_move_between_parts_of_one_package_keeps_the_wrapper():
    package = OpcPackage.open(str(CORPUS / "dml-fill.pptx"))
    slides = [
        p for p in package.iter_parts() if str(p.partname).startswith("/ppt/slides/")
    ]
    first, second = slides[0]._element[0][0], slides[1]._element[0][0]
    shape = first[2]
    inner = shape[0]
    second.insert(0, shape)
    assert shape.getparent() is second and second[0] is shape and shape[0] is inner
    again = package.main_document_part
    assert again.package is package


def test_whole_tree_of_a_parsed_element_becomes_a_part_and_its_wrappers_follow():
    from rusty_pptx.opc.packuri import PackURI

    package = OpcPackage("unused")
    root = parse_xml(f"<a {nsdecls('p')}><p:b/></a>")
    child = root[0]
    xml_part = XmlPart(PackURI("/ppt/x.xml"), "application/xml", package, root)
    assert xml_part._element is root and root[0] is child
    child.set("k", "v")
    assert b'k="v"' in xml_part.blob
    package.relate_to(xml_part, "http://example.com/rt")
    assert xml_part in list(package.iter_parts())


def test_elements_are_collected_without_the_gc_and_keep_no_cycle():
    _, slide = deck()
    gc.collect()
    gc.disable()
    try:
        el = slide._element[0][0][2]
        import weakref

        ref = weakref.ref(el)
        del el
        assert ref() is None
    finally:
        gc.enable()


def test_threads_reading_while_another_thread_edits():
    _, slide = deck()
    tree = slide._element[0][0]
    stop = threading.Event()
    errors = []

    def reader():
        try:
            while not stop.is_set():
                for child in tree:
                    _ = (child.tag, len(child))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def editor():
        try:
            for i in range(200):
                extra = parse_xml(f"<p:sp {nsdecls('p')}/>")
                tree.append(extra)
                tree.remove(extra)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    readers = [threading.Thread(target=reader) for _ in range(3)]
    for t in readers:
        t.start()
    editor()
    stop.set()
    for t in readers:
        t.join(timeout=30)
    assert not errors and not any(t.is_alive() for t in readers)


_ADOPTION_MEMORY = """
import gc
import mmap
import os
import sys
from rusty_pptx.oxml import parse_xml
from tests.oracle.memory_cap import footprint

def memory():
    gc.collect()
    held = footprint(os.getpid())
    assert held > 0, "could not measure the child process"
    return held

def allocated(megabytes):
    block = mmap.mmap(-1, megabytes << 20)
    for offset in range(0, len(block), mmap.PAGESIZE):
        block[offset] = 1
    return block

def check(retain):
    def cycle(back):
        a = parse_xml("<source><child><leaf/></child></source>")
        b = parse_xml("<destination/>")
        child, leaf = a[0], a[0][0]
        b.append(child)
        assert b[0] is child and child[0] is leaf and child.getparent() is b
        if back:
            a.append(child)
            assert a[0] is child and child.getparent() is a

    if retain:
        with allocated(64):
            pass
    for i in range(4_000):
        cycle(i % 2)
    warm = memory()
    retained = allocated(16) if retain else None
    for i in range(16_000):
        cycle(i % 2)
    grown = memory() - warm
    assert grown < 6 * 1024 * 1024, f"adoption memory grew by {grown} bytes"
    if retained is not None:
        retained.close()

check(sys.argv[1] == "retain")
"""


def _adoption_memory(retain: bool):
    return subprocess.run(
        [sys.executable, "-c", _ADOPTION_MEMORY, "retain" if retain else "normal"],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.skipif(sys.platform not in ("darwin", "linux"), reason="no live footprint")
def test_adoption_homes_are_reclaimed():
    result = _adoption_memory(retain=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(sys.platform not in ("darwin", "linux"), reason="no live footprint")
def test_adoption_gate_detects_retention_below_an_earlier_peak():
    result = _adoption_memory(retain=True)
    assert result.returncode != 0
    assert "adoption memory grew by" in result.stderr, result.stderr


def one_child():
    return parse_xml(f"<p:spTree {nsdecls('p')}><p:sp/></p:spTree>")


def test_weakref_callback_on_dying_element_gets_fresh_wrapper():
    """The callback runs while the dying wrapper's memory is still there: a table that answered
    it would hand out an object that is about to be freed."""
    for _ in range(200):
        root = one_child()
        seen = []

        def callback(ref, root=root, seen=seen):
            seen.append(ref())
            seen.append(root[0])

        dying = root[0]
        watch = weakref.ref(dying, callback)
        del dying
        gone, fresh = seen
        assert gone is None and watch() is None
        gc.collect()
        assert fresh.tag == P + "sp" and root[0] is fresh


def test_del_of_element_subclass_in_cycle_sees_consistent_wrapper():
    """A finalizer that runs while the collector holds a wrapper in a dead cycle may be handed
    that wrapper or a new one; either stays usable."""
    for _ in range(200):
        root = one_child()
        seen = []

        class Watcher:
            def __del__(self, root=root, seen=seen):
                seen.append(root[0])

        element = root[0]
        element.watcher = Watcher()
        element.cycle = element
        del element
        gc.collect()
        (held,) = seen
        assert held.tag == P + "sp" and held.getparent() is root
        assert root[0] is held
        del held
        seen.clear()
        gc.collect()
        assert root[0].tag == P + "sp"


def test_pin_counts_after_cycles():
    """Every wrapper leaves the table with its last reference, moved ones included."""
    nat = native()
    gc.collect()
    before = nat._registry_size()
    for i in range(2_000):
        a = parse_xml("<source><child><leaf/></child></source>")
        b = parse_xml("<destination/>")
        child, leaf = a[0], a[0][0]
        b.append(child)
        if i % 2:
            a.append(child)
        del a, b, child, leaf
    gc.collect()
    assert nat._registry_size() == before


def test_lean_text_proxies_follow_a_whole_document_transfer():
    from rusty_pptx.opc.packuri import PackURI
    from rusty_pptx.text.text import TextFrame

    package = OpcPackage("unused")
    body = parse_xml(
        f"<p:txBody {nsdecls('p', 'a')}><a:bodyPr/><a:lstStyle/></p:txBody>"
    )
    paragraph = parse_xml(f"<a:p {nsdecls('a')}><a:r><a:t>hello</a:t></a:r></a:p>")
    body.append(paragraph)
    run = paragraph[0]
    part = XmlPart(PackURI("/ppt/x.xml"), "application/xml", package, body)
    text = TextFrame(body, None).paragraphs[0]
    assert text.text == "hello"
    assert text.runs[0].text == "hello"
    assert run.getparent() is paragraph
    assert part._element is body


@pytest.mark.parametrize("threaded", [False, True])
def test_unwrapped_answer_follows_a_whole_document_transfer(threaded):
    from rusty_pptx.opc.packuri import PackURI

    package = OpcPackage("unused")
    root = parse_xml('<root><x value="correct"/></root>')
    nat = native()
    parts = []

    def move():
        parts.append(XmlPart(PackURI("/ppt/x.xml"), "application/xml", package, root))

    def callback():
        if threaded:
            thread = threading.Thread(target=move)
            thread.start()
            thread.join(10)
            assert not thread.is_alive()
        else:
            move()

    nat._rels_gap_for_test("answered", callback)
    try:
        child = root[0]
    finally:
        nat._rels_gap_for_test("answered", None)
    assert child.get("value") == "correct"
    assert child.getparent() is root
    assert parts[0]._element is root


@pytest.mark.parametrize("pause, expected_kind", [(5.5, "ok"), (30.5, "RuntimeError")])
def test_reader_never_sees_a_placeholder_when_whole_document_move_is_paused(
    pause, expected_kind
):
    import time

    from rusty_pptx.opc.packuri import PackURI

    package = OpcPackage("unused")
    root = parse_xml('<root><x value="correct"/></root>')
    child = root[0]
    nat = native()
    result = []
    readers = []

    def callback():
        def read():
            try:
                result.append(("ok", child.getroottree().getroot().tag))
            except BaseException as exc:  # noqa: BLE001
                result.append((type(exc).__name__, str(exc)))

        reader = threading.Thread(target=read)
        readers.append(reader)
        reader.start()
        time.sleep(pause)

    nat._rels_gap_for_test("answered", callback)
    try:
        part = XmlPart(PackURI("/ppt/x.xml"), "application/xml", package, root)
    finally:
        nat._rels_gap_for_test("answered", None)
    readers[0].join(10)
    assert not readers[0].is_alive()
    assert len(result) == 1
    assert result[0][0] == expected_kind
    if expected_kind == "ok":
        assert result[0][1] == "root"
    else:
        assert "timed out" in result[0][1]
    assert part._element is root
