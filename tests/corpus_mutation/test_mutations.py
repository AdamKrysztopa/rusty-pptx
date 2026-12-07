"""Contracts for the seeded damaged-package generator."""

import io
import zipfile

import pytest

from tests.corpus_mutation import mutations


@pytest.fixture
def deck():
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("first.xml", b"<first/>")
        z.writestr("second.xml", b"<second/>")
    return out.getvalue()


def test_each_kind_is_reproducible_and_changes_the_input(deck):
    for index, kind in enumerate(mutations.KINDS):
        a = mutations.mutate(deck, seed=19, index=index)
        assert a.kind == kind
        assert a == mutations.mutate(deck, seed=19, index=index)
        assert a.data != deck


def test_structural_mutations_have_the_promised_effect(deck):
    original = {"first.xml", "second.xml"}
    for index, kind in enumerate(mutations.KINDS):
        if kind not in {"removed", "duplicated", "oversized"}:
            continue
        result = mutations.mutate(deck, seed=19, index=index)
        with zipfile.ZipFile(io.BytesIO(result.data)) as z:
            names = z.namelist()
            if kind == "removed":
                assert len(names) == 1 and set(names) < original
            elif kind == "duplicated":
                assert len(names) == 3 and set(names) == original
                offsets = [i.header_offset for i in z.infolist()]
                assert len(set(offsets)) == 3, "two records address one local header"
                for info in z.infolist():
                    with z.open(info) as member:
                        assert member.read() in {b"<first/>", b"<second/>"}
            else:
                assert set(names) == original
                assert (
                    max(i.file_size for i in z.infolist()) == mutations.OVERSIZED_BYTES
                )


def test_mutations_do_not_claim_a_different_index_is_the_same_case(deck):
    assert (
        mutations.mutate(deck, seed=19, index=0).data
        != mutations.mutate(deck, seed=20, index=0).data
    )
