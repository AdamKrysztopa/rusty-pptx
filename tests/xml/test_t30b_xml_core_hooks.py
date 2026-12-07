"""T30b xml-core regressions that need the test-hooks build (hooks lane)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest


def _run_child(code: str, timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def test_t30b_109_deterministic_no_progress_switch_bound():
    """Move the focused node before every read so the retry path cannot make progress."""
    proc = _run_child(
        """
        from rusty_pptx import _native
        from rusty_pptx.oxml import parse_xml

        left, right = parse_xml(b"<left/>"), parse_xml(b"<right/>")
        node = parse_xml(b"<node>text</node>")
        left.append(node)
        walk = node.itertext()
        calls = []

        def move():
            calls.append(None)
            (right if len(calls) % 2 else left).append(node)
            _native._rels_gap_for_test("text_iter_before_read", move)

        _native._rels_gap_for_test("text_iter_before_read", move)
        try:
            try:
                next(walk)
            except RuntimeError as error:
                assert str(error) == "itertext lost track of its node"
            else:
                raise AssertionError("expected the no-progress retry bound")
            assert len(calls) == 64, len(calls)
        finally:
            _native._rels_gap_for_test("text_iter_before_read", None)
        assert next(walk) == "text"
        """,
        timeout=5.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_028_edit_script_namespace_encoding():
    """The differential hook records namespace tuples with the oracle's nested shape."""
    import json

    from rusty_pptx import _native

    ops = [["xpath", 0, "namespace::*", []]]
    log = json.loads(_native._xml_edit_script(b'<r xmlns:p="u"/>', json.dumps(ops)))[0]
    assert json.loads(log[0]) == [
        "list",
        [
            ["ns", ["xml", "http://www.w3.org/XML/1998/namespace"]],
            ["ns", ["p", "u"]],
        ],
    ]


def test_t30b_078_old_tree_alias_during_parent_adoption():
    """Alias lookup finds the parent even after its pin moves but before registry rekeying."""
    from rusty_pptx import _native
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<child/>"))
    child = parent[0]
    parent.__init__()
    destination = parse_xml(b"<destination/>")
    observed = []

    def during_move():
        observed.append((child.getparent() is parent, child.xpath("..")[0] is parent))

    _native._rels_gap_for_test("moved", during_move)
    try:
        destination.append(parent)
    finally:
        _native._rels_gap_for_test("moved", None)
    assert observed == [(True, True)]
    assert child.getparent() is parent
    assert parent.getparent() is destination


def test_t30b_078_xpath_alias_survives_parent_move_after_answer():
    from rusty_pptx import _native
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<child/>"))
    child = parent[0]
    parent.__init__()
    destination = parse_xml(b"<destination/>")

    def move():
        destination.append(parent)

    _native._rels_gap_for_test("answered", move)
    try:
        result = child.xpath("..")
    finally:
        _native._rels_gap_for_test("answered", None)
    assert result[0] is parent
    assert parent.getparent() is destination


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_t30b_112_live_child_lock_before_mark():
    """A live child's unmarked lock must wait and remain due for reclamation."""
    proc = _run_child(
        """
        import os
        import threading
        import time
        import traceback
        from rusty_pptx import _native
        from rusty_pptx.oxml import parse_xml

        element = parse_xml(b'<r/>')
        pid = os.fork()
        if pid == 0:
            try:
                worker = threading.Thread(target=_native._t30b_hold_unmarked, args=(element,))
                worker.start()
                try:
                    end = time.monotonic() + 2
                    while not _native._t30b_unmarked_active() and time.monotonic() < end:
                        time.sleep(0.001)
                    assert _native._t30b_unmarked_active(), 'worker did not acquire the lock'
                    swept = _native._t30b_reclaim_status(element)
                    values = []
                    def read_tag():
                        try:
                            tag = element.tag
                            # the live worker holds the lock until it is done: a reader that gets
                            # in earlier had the lock released from under the worker
                            values.append(tag if not _native._t30b_unmarked_active() else 'early')
                        except Exception as exc:
                            values.append((type(exc).__name__, str(exc)))
                    readers = [threading.Thread(target=read_tag) for _ in range(3)]
                    for reader in readers:
                        reader.start()
                    for reader in readers:
                        reader.join(timeout=2)
                    assert all(not reader.is_alive() for reader in readers)
                finally:
                    worker.join(timeout=2)
                assert not worker.is_alive()
                assert swept == 'locked', swept
                assert values == ['r'] * 3, values
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0, status
        """,
        timeout=10.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_t30b_112_nested_fork_discards_parent_admissions():
    """An admission copied from a vanished thread cannot mask a truly inherited lock, which the child then frees."""
    proc = _run_child(
        """
        import os
        import threading
        import time
        import traceback
        from rusty_pptx import _native
        from rusty_pptx.oxml import parse_xml

        element = parse_xml(b'<r/>')
        child = os.fork()
        if child == 0:
            try:
                worker = threading.Thread(target=_native._t30b_hold_unmarked, args=(element,))
                worker.start()
                end = time.monotonic() + 2
                while not _native._t30b_unmarked_active() and time.monotonic() < end:
                    time.sleep(0.001)
                assert _native._t30b_unmarked_active()
                grandchild = os.fork()
                if grandchild == 0:
                    try:
                        assert _native._t30b_reclaim_status(element) == 'done'
                        assert element.tag == 'r'
                    except BaseException:
                        traceback.print_exc()
                        os._exit(1)
                    os._exit(0)
                _, status = os.waitpid(grandchild, 0)
                worker.join(timeout=2)
                assert not worker.is_alive()
                assert os.waitstatus_to_exitcode(status) == 0, status
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(child, 0)
        assert os.waitstatus_to_exitcode(status) == 0, status
        """,
        timeout=10.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_106_generic_core_error_keeps_target():
    """The ordinary core write path retains the detached child as AttributeError.obj."""
    from rusty_pptx import _native
    from rusty_pptx.oxml import parse_xml

    for invoke in (
        lambda axis: _native._t30b_106_core_attribute(axis),
        lambda axis: _native._t30b_106_package_attribute(axis),
        lambda axis: _native._t30b_106_pair_attribute(axis, parse_xml(b"<other/>")),
    ):
        axis = parse_xml(
            b'<c:catAx xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"/>'
        )
        with pytest.raises(AttributeError) as caught:
            invoke(axis)
        if sys.version_info >= (3, 10):
            child = caught.value.obj
            assert caught.value.name == "custom"
            assert (
                child.tag
                == "{http://schemas.openxmlformats.org/drawingml/2006/chart}minorGridlines"
            )
            assert child.getparent() is None


def test_xa06_document_identities_pass_the_32_bit_boundary():
    """XA-06: identities used to run out, and panic for good, after 4,294,967,294 documents.
    Seeded at the old boundary, successive documents stay distinct, none panics, and a handle to
    a document made before the boundary still answers beside those made after it."""
    proc = _run_child(
        """
        from rusty_pptx import _native
        from rusty_pptx.oxml import parse_xml

        before = parse_xml(b"<before><kid/></before>")
        kid = before[0]
        _native._xml_seed_document_identity(2**32 - 3)
        after = [parse_xml(f"<doc{i}><kid/></doc{i}>".encode()) for i in range(8)]
        assert [d.tag for d in after] == [f"doc{i}" for i in range(8)]
        assert all(len(d) == 1 for d in after)
        assert kid.tag == "kid" and kid.getparent() is before
        orphan = after[3][0]
        after[3].remove(orphan)
        assert orphan.getparent() is None and orphan.tag == "kid"
        after[4].append(orphan)
        assert orphan.getparent() is after[4]
        assert before.tag == "before" and len(before) == 1
        # the key of a wrapper of a high identity names its entry again when the wrapper goes
        keep = parse_xml(b"<keep><a/><b/></keep>")
        wrapper = keep[1]
        size = _native._registry_size()
        del wrapper
        assert _native._registry_size() == size - 1
        """
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )
