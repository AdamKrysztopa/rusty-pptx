"""Seeded mutation fuzzing against lxml: the native parser must never panic and must accept
and reject exactly what lxml does. Messages and positions are not compared here."""

from __future__ import annotations

import os
import random

import pytest
from xmlsupport import lxml_outcome, native

pytestmark = pytest.mark.hooks

SEEDS = [
    (
        b"<!DOCTYPE a [<!ENTITY e1 '&e2;'><!ENTITY e2 '&e3;'><!ENTITY e3 '<b c=\"&e4;\"/>'>"
        b"<!ENTITY e4 '&e5;'><!ENTITY e5 'q'><!ENTITY % p1 '&#37;p2;'>"
        b"<!ENTITY % p2 '<!ENTITY f \"y\">'> %p1;]><a b='&e4;'>&e1;&f;<p:x/>"
        b"<y xml:space='z'/></a><!--t--><?q?>"
    ),
    b"<?xml version='1.0' encoding='CP850'?><r><\xe9\x82 a='\x90'/>\xd0 \x9b</\xe9\x82></r>",
    "<r><żółw>t</żółw><日本 x='1'/></r>".encode(),
    (
        b"<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n<p:sld xmlns:a='http://a' "
        b"xmlns:p='http://p' xmlns:r='http://r'><p:cSld><p:spTree><p:sp>"
        b"<a:t xml:space='preserve'> x &amp; y </a:t><!-- c --><?pi d?></p:sp></p:spTree>"
        b"</p:cSld></p:sld>"
    ),
    (
        b"<!DOCTYPE a [<!ENTITY e 'x'><!ATTLIST a b NMTOKENS #IMPLIED><!ELEMENT a (b|c)*>]>"
        b"<a b=' x  y '>&e;<b/> <c/>&#32;<![CDATA[ z ]]></a>"
    ),
    b"<a xmlns='u' xmlns:q='v'><q:b q:x='1' x='2'>\r\n t\t</q:b><c/>\n</a>",
    "<é è='ç'>żółw&#x1F600;</é>".encode(),
    b"<?xml version='1.0' encoding='SHIFT_JIS'?><a>\x93\xfa\x96{\\~</a>",
]
TOKENS = [
    b"<",
    b">",
    b"/",
    b"&",
    b";",
    b"#",
    b"x",
    b"'",
    b'"',
    b"=",
    b" ",
    b"\n",
    b"\r",
    b"\t",
    b":",
    b"]]>",
    b"<!--",
    b"-->",
    b"<?",
    b"?>",
    b"<![CDATA[",
    b"&#",
    b"&amp;",
    b"&e;",
    b"xmlns",
    b"xmlns:p='u'",
    b"p:",
    b"\xc3\xa9",
    b"\xff",
    b"\x00",
    b"\x01",
    b"%",
    b"<!ENTITY",
    b"<!DOCTYPE a",
    b"[",
    b"]",
    b"\xef\xbb\xbf",
    b"&#xD800;",
    b"&#65;",
]
CASES_PER_SEED = int(os.environ.get("RUSTY_PPTX_FUZZ_CASES", "1500000"))


def mutate(rng: random.Random, data: bytes) -> bytes:
    d = bytearray(data)
    for _ in range(rng.randint(1, 4)):
        op, i = rng.random(), rng.randint(0, len(d))
        if op < 0.4:
            d[i:i] = rng.choice(TOKENS)
        elif op < 0.7 and len(d) > 1:
            del d[i : i + rng.randint(1, 3)]
        elif op < 0.85 and i < len(d):
            d[i] = rng.randint(0, 255)
        else:
            j = rng.randint(0, len(d))
            d[i:i] = d[j : j + rng.randint(1, 12)]
    return bytes(d)


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_fuzz_smoke(seed):
    check = native()._xml_check
    rng = random.Random(seed)
    disagreements = []
    for _ in range(CASES_PER_SEED):
        data = mutate(rng, rng.choice(SEEDS))
        try:
            check(data)
            ours = True
        except SyntaxError:
            ours = False
        theirs = lxml_outcome(data).error is None
        if ours != theirs and len(disagreements) < 5:
            disagreements.append((data, theirs))
    assert disagreements == []
