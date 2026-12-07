"""The fast-path parser against the exact parser (`_xml_fast_compare`): every XML part of the
public and private corpora, and seeded mutants of them, must give the same tree (field by
field) and the same bytes, or fall back to the exact parser."""

from __future__ import annotations

import collections
import os
import pathlib
import random

import pytest
from xmlsupport import (
    REPO,
    corpus_decks,
    lxml_outcome,
    native,
    native_outcome,
    read_zip,
)

pytestmark = pytest.mark.hooks

XML_SUFFIXES = (".xml", ".rels", ".vml")
DECK_SUFFIXES = {".pptx", ".pptm", ".potx", ".ppsx"}
FIXTURES = REPO / "bench" / "fixtures"


def xml_parts(deck: pathlib.Path) -> list[tuple[str, bytes]]:
    z = read_zip(deck)
    return [(n, z.read(n)) for n in z.namelist() if n.endswith(XML_SUFFIXES)]


def compare_all(decks: list[pathlib.Path]) -> tuple[collections.Counter, list[str]]:
    counts: collections.Counter = collections.Counter()
    bad = []
    for deck in decks:
        for name, data in xml_parts(deck):
            status, detail = native()._xml_fast_compare(data)
            counts[status] += 1
            if status == "mismatch":
                bad.append(f"{deck.name}:{name}: {detail}")
    return counts, bad


def test_upstream_corpus_parts_equal_or_fall_back():
    counts, bad = compare_all(corpus_decks())
    assert not bad, "\n".join(bad[:10])
    total = sum(counts.values())
    assert total > 1000
    assert counts["bail"] <= total * 0.005, counts


def test_bench_fixtures_never_fall_back():
    decks = sorted(FIXTURES.glob("*.pptx"))
    assert decks
    counts, bad = compare_all(decks)
    assert not bad, "\n".join(bad[:10])
    assert counts["bail"] == 0, counts


def private_decks() -> list[pathlib.Path]:
    root = os.environ.get("RUSTY_PPTX_PRIVATE_CORPUS")
    if not root:
        return []
    return sorted(
        p for p in pathlib.Path(root).rglob("*") if p.suffix.lower() in DECK_SUFFIXES
    )


@pytest.mark.skipif(not private_decks(), reason="RUSTY_PPTX_PRIVATE_CORPUS not set")
def test_private_corpus_parts_equal_or_fall_back():
    counts, bad = compare_all(private_decks())
    # names only: the decks are confidential
    assert not bad, "\n".join(b.split(": ", 1)[0] for b in bad[:10])
    total = sum(counts.values())
    assert counts["bail"] <= total * 0.01, counts


REJECTED = [
    b"",
    b"   ",
    b"\xef\xbb\xbf",
    b"<a xml:id='x'><b xml:id='x'/></a>",
    b"<a xml:id='1x'/>",
    b"<p:a/>",
    b"<a b='1' b='2'/>",
    b"<a xmlns:p='u' xmlns:q='u' p:b='1' q:b='2'/>",
    b"<a></b>",
    b"<a>",
    b"<a/>x",
    b"<a/><b/>",
    b"<a>]]></a>",
    b"<a>&#0;</a>",
    b"<a>&nbsp;</a>",
    b"<a>\x01</a>",
    b"<a xmlns:p=''/>",
    b"<a b='<'/>",
    b"<a b='1'c='2'/>",
    b"<?xml version='1.0'?><?xml version='1.0'?><a/>",
    b" <?xml version='1.0'?><a/>",
    b"<a><!-- x -- y --></a>",
    b"<a:b:c xmlns:a='u'/>",
    "<a>￾</a>".encode(),
]

ACCEPTED_ODD = [
    b"<a xml:space='bogus'> <b/> </a>",
    b"<a xmlns='rel ative'/>",
    b"<?xml-stylesheet href='x'?><a/>",
    b"<?xml version='1.1'?><a/>",
    b"<a><![CDATA[ x ]]></a>",
    b"<a>x\r\ny\rz</a>",
    b"<!DOCTYPE a [<!ENTITY e 'v'>]><a>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY e 'x&#13;y'>]><a>&e;</a>",
    b"<!DOCTYPE a [<!ATTLIST a p:x CDATA 'v'>]><a xmlns:p='u'/>",
    b"<!DOCTYPE a [<!ATTLIST a xml:id ID #IMPLIED>]><a xml:id='x'/>",
    b"<a xml:id='\xc2\xb7x'/>",
    "<ą bą='1'/>".encode(),
    b"<?xml version='1.0' encoding='ISO-8859-2'?><a>\xb1</a>",
    b"\xff\xfe<\x00a\x00/\x00>\x00",
]


@pytest.mark.parametrize("data", REJECTED + ACCEPTED_ODD, ids=repr)
def test_outcome_matches_lxml(data):
    assert native_outcome(data) == lxml_outcome(data)
    assert native()._xml_fast_compare(data)[0] in {"bail", "equal"}


@pytest.mark.parametrize("data", REJECTED, ids=repr)
def test_rejections_come_from_the_exact_parser(data):
    assert native()._xml_fast_compare(data)[0] == "bail"
    with pytest.raises(SyntaxError) as fast:
        native()._xml_roundtrip(data)
    with pytest.raises(SyntaxError) as exact:
        native()._xml_roundtrip_exact(data)
    assert fast.value.args == exact.value.args


TOKENS = [
    b" ",
    b"\t",
    b"\n",
    b"\r\n",
    b"\r",
    b"&amp;",
    b"&lt;",
    b"&#32;",
    b"&#x20AC;",
    b"&#xD800;",
    b"&bogus;",
    b"&",
    b"<",
    b">",
    b"]]>",
    b"<!--c-->",
    b"<!-- -- -->",
    b"<?pi data?>",
    b"<?xml?>",
    b"<![CDATA[x]]>",
    b"<b/>",
    b"</b>",
    b' xml:space="preserve"',
    b' xml:space="default"',
    b' xml:space="x"',
    b' xml:id="i1"',
    b' xmlns:q="urn:q"',
    b' xmlns=""',
    b' xmlns:q=""',
    b' q:k="v"',
    b' k="&quot;\t"',
    b"\xc3\xa9",
    b"\xef\xbf\xbe",
    b"\xff",
    b"\x00",
    b"\xef\xbb\xbf",
    b"<!DOCTYPE a>",
]


def mutate(rng: random.Random, data: bytes) -> bytes:
    b = bytearray(data)
    for _ in range(rng.choice([1, 1, 2, 3])):
        if not b:
            break
        op = rng.randrange(5)
        if op == 0:
            b[rng.randrange(len(b))] = rng.randrange(256)
        elif op == 1:
            del b[rng.randrange(len(b))]
        else:
            marks = [i for i in range(len(b)) if b[i] in b"<> =\"'"] or [0]
            at = rng.choice(marks) + rng.choice([0, 1])
            b[at:at] = rng.choice(TOKENS)
    return bytes(b)


def fuzz_seeds() -> list[bytes]:
    seeds = []
    for deck in corpus_decks():
        seeds.extend(d for _, d in xml_parts(deck) if len(d) < 6000)
    seeds.sort(key=len)
    return seeds[:: max(1, len(seeds) // 200)]


@pytest.mark.parametrize("seed", [20261119, 1, 2, 3])
def test_mutants_equal_or_fall_back(seed):
    cases = int(os.environ.get("RUSTY_PPTX_FAST_FUZZ_CASES", "3000"))
    rng = random.Random(seed)
    seeds = fuzz_seeds()
    counts: collections.Counter = collections.Counter()
    for k in range(cases):
        data = mutate(rng, rng.choice(seeds))
        status, detail = native()._xml_fast_compare(data)
        counts[status] += 1
        assert status != "mismatch", f"{data!r}\n{detail}"
        if status == "equal" and k % 10 == 0:
            assert native_outcome(data) == lxml_outcome(data), data
    assert counts["equal"] > cases // 10, counts
