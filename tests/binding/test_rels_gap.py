"""A relationship popped from a bound collection never leaves a stale object behind for the rId
to be reused (T16 backlog 2). The seam runs a callback in the gap each operation has between
reading or removing the relationship in the package and touching the object cache."""

from __future__ import annotations

import io
import threading
import time

import pytest
from rusty_pptx import Presentation
from rusty_pptx.opc.package import OpcPackage, Part
from rusty_pptx.opc.packuri import PackURI

from tests.binding_support import native

TARGET = "urn:target"
EXTERNAL = "urn:external"


@pytest.fixture(autouse=True)
def disarm():
    yield
    native()._rels_gap_for_test("pop", None)


def pair():
    a, b = Presentation(), Presentation()
    target = Part(
        PackURI("/extra/target.bin"), "application/octet-stream", b.part.package, b"t"
    )
    b.part.relate_to(target, TARGET)
    rels = a.part.rels
    rid = a.part.relate_to("https://example.test/", EXTERNAL, is_external=True)
    return a, target, rels, rid


def test_rid_reused_while_pop_is_between_package_and_cache():
    a, target, rels, rid = pair()
    assert rels[rid].is_external
    seen = []

    def reuse():
        seen.append(a.part.relate_to(target, TARGET))
        seen.append(rels[seen[0]].target_part is target)

    native()._rels_gap_for_test("pop", reuse)
    popped = rels.pop(rid)
    assert popped.is_external and popped.target_ref == "https://example.test/"
    assert seen == [rid, True]
    assert rels[rid].target_part is target


def test_rid_reused_while_a_read_is_between_package_and_cache():
    a, target, rels, rid = pair()
    nat = native()

    def reuse():
        rels.pop(rid)
        assert a.part.relate_to(target, TARGET) == rid

    nat._rels_gap_for_test("read", reuse)
    rels[rid]
    assert rels[rid].target_part is target
    assert not rels[rid].is_external


def test_popped_object_is_the_one_cached_for_that_relationship():
    _a, _target, rels, rid = pair()
    cached = rels[rid]
    assert rels.pop(rid) is cached


def test_pop_after_reuse_returns_the_live_relationship_not_an_older_one():
    a, target, rels, rid = pair()
    old = rels[rid]
    rels.pop(rid)
    assert a.part.relate_to(target, TARGET) == rid
    new = rels[rid]
    assert new is not old and not new.is_external
    assert rels.pop(rid) is new


def blocked_save(nat, held, saved):
    """A save of `saved` that has reached the lock of `held` and waits there, so its copy of a
    part of `held` is read before and written after whatever runs next."""
    holder = threading.Thread(target=lambda: nat._hold_opc_package(held, 1.0))
    holder.start()
    while not nat._holding():
        time.sleep(0.001)
    nat._handle_stats_reset()
    errors = []

    def save():
        try:
            saved.save(io.BytesIO())
        except BaseException as e:  # noqa: BLE001
            errors.append(repr(e))

    saver = threading.Thread(target=save)
    saver.start()
    deadline = time.monotonic() + 2
    while not nat._handle_stats()["contended"]:
        assert time.monotonic() < deadline, "the save never waited on the other package"
        time.sleep(0.001)

    def finish():
        saver.join(5)
        holder.join()
        assert not saver.is_alive() and not errors, errors

    return finish


def referenced_by_another_package():
    a, b, c = (OpcPackage("unused") for _ in range(3))
    source = Part(PackURI("/source.bin"), "application/octet-stream", a, b"s")
    a.relate_to(source, "urn:root")
    c.relate_to(source, "urn:foreign")
    target = Part(PackURI("/target.bin"), "application/octet-stream", b, b"t")
    b.relate_to(target, "urn:root")
    source.relate_to(target, "urn:first")
    rid = source.relate_to("https://example.test/", EXTERNAL, is_external=True)
    return b, c, source, target, rid


@pytest.mark.parametrize("gap", ["read", "pop"])
def test_a_save_of_a_referencing_package_does_not_revive_a_popped_relationship(gap):
    nat = native()
    b, c, source, target, rid = referenced_by_another_package()
    rels = source.rels
    if gap == "pop":
        rels[rid]
    finish = blocked_save(nat, b, c)
    inside = []

    def in_the_gap():
        if gap == "read":
            rels.pop(rid)
        finish()
        if gap == "pop":
            inside.append(source.relate_to(target, "urn:reused"))
            inside.append(rels[inside[0]].is_external)

    nat._rels_gap_for_test(gap, in_the_gap)
    if gap == "read":
        assert rels[rid].is_external
        assert source.relate_to(target, "urn:reused") == rid
    else:
        assert rels.pop(rid).is_external
        assert inside == [rid, False]
    c.save(io.BytesIO())
    reached = rels[rid]
    assert not reached.is_external
    assert reached.target_part is target
