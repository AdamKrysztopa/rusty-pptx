"""Differential conformance: the native parser must accept and reject exactly what lxml does
with python-pptx's parser settings, report the same message, line and column, and serialize
accepted documents to the same bytes as ``etree.tostring(root, encoding="UTF-8", standalone=True)``.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time

import pytest
from xmlsupport import (
    REPO,
    corpus_decks,
    lxml_outcome,
    native,
    native_outcome,
    read_zip,
    xmlts_cases,
)

pytestmark = pytest.mark.hooks


def pytest_generate_tests(metafunc):
    if "w3c" in metafunc.fixturenames:
        cases = xmlts_cases()
        metafunc.parametrize("w3c", cases, ids=[c.id for c in cases])


def test_w3c_suite_selection_is_complete():
    cases = xmlts_cases()
    assert len(cases) == 2152
    assert sum(c.type == "not-wf" for c in cases) == 1498
    assert all(c.path.is_file() for c in cases)


def test_w3c_wellformedness(w3c):
    data = w3c.path.read_bytes()
    assert native_outcome(data) == lxml_outcome(data)


def test_corpus_parts_agree():
    checked = 0
    for deck in corpus_decks():
        with read_zip(deck) as z:
            for name in z.namelist():
                if not name.endswith((".xml", ".rels", ".vml")):
                    continue
                data = z.read(name)
                assert native_outcome(data) == lxml_outcome(data), f"{deck.name}:{name}"
                checked += 1
    assert checked > 1000


EDGE_CASES = [
    b"<a> </a>",
    b"<a> <b/> </a>",
    b"<a>x <b/> </a>",
    b"<a> <b/>x</a>",
    b"<a> <!--c--> </a>",
    b"<a> <?p d?> </a>",
    b"<a>&#32;<b/> </a>",
    b"<a> &#32;<b/></a>",
    b"<a> <![CDATA[ ]]> <b/></a>",
    b"<a> \r</a>",
    b"<a>\r<b/>\r</a>",
    b"<a>\r\n  <b/>\r\n</a>",
    b"<a>\r" + b" " * 400 + b"<b/></a>",
    b"<a><b/>" + b" " * 400 + b"<c/></a>",
    "<a> żółw <b/> </a>".encode(),
    "<a>ż <b/> </a>".encode(),
    b"<a xml:space='preserve'><c> <b/> </c></a>",
    b"<a xml:space='default'><b/>x<c/> <d/></a>",
    b"<a xml:space='preserve'><c xml:space='default'> <b/> </c></a>",
    b"<a><p:b/><c xml:space='bogus'/></a>",
    b"<a><p:b/></a>",
    b"<a:b:c xmlns:a='u'/>",
    b"<a xmlns='rel'/>",
    b"<a xmlns='a b'/>",
    b"<a xmlns:p='u' xmlns:p='v'/>",
    b"<a xmlns='u' xmlns='v'/>",
    b"<a xmlns:xml='http://www.w3.org/XML/1998/namespace'/>",
    b"<a xmlns:p='http://www.w3.org/XML/1998/namespace'/>",
    b"<a x='&#38;&amp;&lt;&#9;&#10;&#13;\t\n\r' y=\"'\"/>",
    b"<a>&gt;&quot;&apos;&#9;&#13;\t\r\n]]&gt;</a>",
    b"<?xml version='1.1'?><a/>",
    b"<?xml version='1.0' standalone='yes'?><a/>",
    b"<?xml version='1.0' encoding='UTF-16'?><a/>",
    b"<?xml version='1.0' encoding='windows-1252'?><a>\x80\x81</a>",
    b"<?xml version='1.0' encoding='iso-ir-100'?><a>\x80</a>",
    b"\xef\xbb\xbf<?xml version='1.0' encoding='ISO-8859-1'?><a>\xc3\xa9</a>",
    "<a>żółw</a>".encode("utf-16"),
    "<a>x</a>".encode("utf-32-be"),
    b"\xfe\xff<a/>\n",
    b"<a>\xe9</a>",
    b"<a b='x'>\xe9",
    b"<a>\x00</a>",
    b"<a><![CDATA[\x01]]></a>",
    b"<a><![CDATA[x\x01]]></a>",
    b"<a><!-- \xc3\xa9 -- --></a>",
    b"<a><!-- \xc3\xa9 ",
    b"<a><?pi ?><?q?><?r  x ?></a>",
    b"<!DOCTYPE a [<!ENTITY e 'x'>]><a x='&e;y'>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY e 'x&amp;'>]><a b='&e;&amp;'/>",
    b"<!DOCTYPE a [<!ENTITY e '<b>'>]><a>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY e '<b>'>]>\n<a>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY e '\xc3\xa9<b>'>]><a>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY e '&e;'>]><a>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY e '<p:b/>'>]><a xmlns:p='u'>&e;</a>",
    b"<!DOCTYPE a [<!ELEMENT a (b)*>]><a> </a>",
    b"<!DOCTYPE a [<!ELEMENT a (#PCDATA|b)*>]><a> <b/> </a>",
    b"<!DOCTYPE a [<!ATTLIST a b NMTOKENS #IMPLIED>]><a b='  x   y  '/>",
    b"<!DOCTYPE a [<!ATTLIST a xmlns:p CDATA 'u'>]><a><p:b/></a>",
    b"<!DOCTYPE a [<!ENTITY % p '<!ENTITY e \"x\">'> %p;]><a>&e;</a>",
    b"<!DOCTYPE a [<!ENTITY % p SYSTEM 'p.ent'> %p;]><a>&e;</a>",
    b"<!DOCTYPE a SYSTEM 'x.dtd'><a>&u;</a>",
    b"<!DOCTYPE a SYSTEM 'x'><a b='&u;'/>",
    b"<!DOCTYPE a [<!ELEMENT a ANY><!ELEMENT a ANY>]><a/>",
    b"<!DOCTYPE a><!DOCTYPE a><a/>",
    b"<?xml version='1.0' standalone='yes'?><!DOCTYPE a SYSTEM 's'><a>&u;</a>",
]


@pytest.mark.parametrize("data", EDGE_CASES, ids=range(len(EDGE_CASES)))
def test_edge_case(data):
    assert native_outcome(data) == lxml_outcome(data)


def test_depth_limit_256_like_libxml2():
    for depth in (256, 257):
        data = b"<a>" * depth + b"</a>" * depth
        assert native_outcome(data) == lxml_outcome(data)


def test_text_node_limit_like_libxml2():
    for n in (10_000_000, 10_000_001):
        data = b"<a>" + b"x" * (n - 5) + b"&amp;" + b"x" * 4 + b"</a>"
        assert native_outcome(data) == lxml_outcome(data)


def test_check_matches_roundtrip_verdict():
    n = native()
    assert n._xml_check(b"<a/>") is None
    with pytest.raises(SyntaxError) as e:
        n._xml_check(b"<a></b>")
    assert (e.value.args[0], e.value.lineno, e.value.offset) == (
        "Opening and ending tag mismatch: a line 1 and b",
        1,
        8,
    )


def test_divergence_attribute_buffer_limit():
    """DIV-005: lxml's buffer limit trips on a 9,999,999-byte attribute value; native at 10,000,000."""
    data = b"<a b='" + b"x" * 9_999_999 + b"'/>"
    assert lxml_outcome(data).error is not None
    assert native_outcome(data).error is None
    longer = b"<a b='" + b"x" * 10_000_000 + b"'/>"
    assert native_outcome(longer).error is not None


def _entity_chain(n: int, kind: str) -> bytes:
    decls = "".join(f"<!ENTITY e{i} '&e{i + 1};'>" for i in range(1, n))
    decls += f"<!ENTITY e{n} 'x'>"
    body = "<a>&e1;</a>" if kind == "content" else "<a b='&e1;'/>"
    return f"<!DOCTYPE a [{decls}]>{body}".encode()


def _pe_chain(n: int) -> bytes:
    decls = "".join(f"<!ENTITY % p{i} '&#37;p{i + 1};'>" for i in range(1, n))
    decls += f"<!ENTITY % p{n} '<!ENTITY x \"y\">'>"
    return f"<!DOCTYPE a [{decls} %p1;]><a>&x;</a>".encode()


@pytest.mark.parametrize("n", [18, 19, 20, 21])
@pytest.mark.parametrize("kind", ["content", "attribute", "parameter"])
def test_entity_nesting_limit(kind, n):
    data = _pe_chain(n) if kind == "parameter" else _entity_chain(n, kind)
    assert native_outcome(data) == lxml_outcome(data)


def test_deep_entity_chain_does_not_crash():
    data = _entity_chain(100_000, "content")
    code = (
        "import sys\n"
        "from rusty_pptx import _native\n"
        "try:\n"
        "    _native._xml_check(sys.stdin.buffer.read())\n"
        "except SyntaxError as e:\n"
        "    print(e.args[0], e.lineno, e.offset)\n"
    )
    run = subprocess.run(
        [sys.executable, "-c", code],
        input=data,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    msg, line, col = lxml_outcome(data).error
    assert run.stdout.decode().strip() == f"{msg} {line} {col}"


def test_text_accumulation_is_linear():
    # CPU time, not wall clock: scheduler stalls under load inflate the longer run's wall time.
    def cpu_seconds(n: int) -> float:
        data = b"<a>" + b"&amp;" * n + b"</a>"
        best = float("inf")
        for _ in range(5):
            t = time.process_time()
            native()._xml_check(data)
            best = min(best, time.process_time() - t)
        return best

    small, large = cpu_seconds(50_000), cpu_seconds(400_000)
    assert large < 2.0
    assert large <= 24 * small  # 8x the input: linear costs ~8x, a quadratic copy ~70x


TRAILING = [
    b"<r><p:s/><b xml:space='z'/></r>x",
    b"<r><p:s/><b xml:space='z'/></r><b/>",
    b"<: xmlns='u'/>x",
    b"<r><p:s/></r>x",
    b"<r><p:s/></r><!--c--><b/>",
    b"<r><p:s/></r><!--c",
    b"<r><p:s/><b xml:space='z'/></r>x\xff",
    b"<r><p:s/><b xml:space='z'/></r>  <?p?>junk",
]


@pytest.mark.parametrize("data", TRAILING, ids=range(len(TRAILING)))
def test_trailing_content_after_an_error(data):
    assert native_outcome(data) == lxml_outcome(data)


NON_ASCII_NAMES = [
    "<r><żółw></żółw><x y='1' y='2'/></r>",
    "<r><日本></日本><x y='1' y='2'/></r>",
    "<r><żółw>t</żółw>&u;</r>",
    "<żółw></żółw>x",
    "<a:żółw xmlns:a='u'></a:żółw>&u;",
]


@pytest.mark.parametrize("text", NON_ASCII_NAMES, ids=range(len(NON_ASCII_NAMES)))
def test_end_tag_columns_with_non_ascii_names(text):
    data = text.encode()
    assert native_outcome(data) == lxml_outcome(data)


def _charsets():
    src = (REPO / "crates/rusty-pptx-core/src/xml/charsets.rs").read_text()
    return re.findall(
        r'^    \("([^"]+)", Charset::(\w+)(?:\(([^)]*)\))?\),$', src, re.MULTILINE
    )


def test_charset_tables_are_current():
    run = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "gen_charsets.py"), "--check"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr


def test_every_lxml_label_is_known():
    labels = _charsets()
    assert len(labels) > 300
    for label, kind, _ in labels:
        data = f"<?xml version='1.0' encoding='{label}'?><a b='x'>t</a>".encode()
        assert native_outcome(data) == lxml_outcome(data), label


@pytest.mark.parametrize(
    "label",
    ["MS932", "x-mac-roman", "x-sjis", "WINDOWS-31J", "x-user-defined", "unicode"],
)
def test_labels_unknown_to_iconv_are_rejected(label):
    data = f"<?xml version='1.0' encoding='{label}'?><a/>".encode()
    assert native_outcome(data) == lxml_outcome(data)
    assert native_outcome(data).error[0] == f"Unsupported encoding: {label}"


def test_single_byte_tables_agree_byte_for_byte():
    for label, kind, _ in _charsets():
        if kind != "Table":
            continue
        head = f"<?xml version='1.0' encoding='{label}'?>".encode()
        for b in range(0x80, 0x100):
            data = head + b"<a><?p ." + bytes([b]) + b".?></a>"
            assert native_outcome(data) == lxml_outcome(data), (label, hex(b))


MULTI_BYTE = {
    "SHIFT_JIS": ("日本語テキスト", "shift_jis"),
    "CP932": ("日本①", "cp932"),
    "EUC-JP": ("日本語", "euc_jp"),
    "ISO-2022-JP": ("日本語", "iso2022_jp"),
    "EUC-KR": ("한국어", "euc_kr"),
    "CP949": ("한국어똠", "cp949"),
    "GB2312": ("中文", "gb2312"),
    "GBK": ("中文镕", "gbk"),
    "GB18030": ("中文\U00020000", "gb18030"),
    "BIG5": ("中文", "big5"),
    "BIG5-HKSCS": ("中文", "big5hkscs"),
    "ISO-2022-JP-2": ("日本語한국어中文 é α", "iso2022_jp_2"),
    "ISO-2022-JP-1": ("日本語", "iso2022_jp"),
    "ISO-2022-KR": ("한국어", "iso2022_kr"),
    "HZ": ("中文 text", "hz"),
    "UTF-7": ("żółw é 日本", "utf_7"),
    "JOHAB": ("한국어 text", "johab"),
}


@pytest.mark.parametrize(
    "data",
    [
        b"<?xml version='1.0' encoding='SHIFT_JIS'?><a>\x87\x40\\~</a>",
        b"<?xml version='1.0' encoding='CP932'?><a>\x87\x40\\~</a>",
        b"<?xml version='1.0' encoding='CP949'?><a>\x81\x41</a>",
        b"<?xml version='1.0' encoding='GB2312'?><a>\x81\x40</a>",
    ],
)
def test_cjk_extensions_follow_iconv(data):
    assert native_outcome(data) == lxml_outcome(data)


@pytest.mark.parametrize("label", sorted(MULTI_BYTE))
def test_multi_byte_charsets(label):
    text, codec = MULTI_BYTE[label]
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    data = head + f"<a>{text}</a>".encode(codec)
    assert native_outcome(data) == lxml_outcome(data)


def _entity_depth(levels: int, depth: int) -> bytes:
    inner = "<x>" * levels + "</x>" * levels
    body = "<a>" * depth + "&e;" + "</a>" * depth
    return f'<!DOCTYPE a [<!ENTITY e "{inner}">]>{body}'.encode()


def _depth_chain(n: int, per: int) -> bytes:
    x, y = "<y>" * per, "</y>" * per
    decls = "".join(f"<!ENTITY e{i} '{x}&e{i + 1};{y}'>" for i in range(1, n))
    decls += f"<!ENTITY e{n} '{x}{y}'>"
    return f"<!DOCTYPE a [{decls}]><a>&e1;</a>".encode()


@pytest.mark.parametrize(
    "data",
    [
        _entity_depth(levels, depth)
        for depth in (1, 10, 255)
        for levels in range(253 - depth, 257 - depth)
    ]
    + [_entity_depth(0, 256)]
    + [_depth_chain(n, per) for n in (18, 19) for per in (13, 14)],
)
def test_element_depth_inside_entities(data):
    assert native_outcome(data) == lxml_outcome(data)


PE_POSITIONS = [
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;'><!ENTITY % p2 '<!ENTITY f \"y\"'> %p1;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2; '><!ENTITY % p2 '<!ENTITY f \"y\"'> %p1;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p1 ' &#37;p2;'><!ENTITY % p2 '<!ENTITY f \"y\"'> %p1;]><a/>",
    (
        b"<!DOCTYPE a [<!ENTITY % p0 '&#37;p1;'><!ENTITY % p1 '&#37;p2;'>"
        b"<!ENTITY % p2 '<!ENTITY f \"y\"'> %p0;]><a/>"
    ),
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;'><!ENTITY % p2 '<!ENTITY '> %p1;]><a/>",
    b"<!DOCTYPE a [\n<!ENTITY % p1 '&#37;p2;'>\n<!ENTITY % p2 '<!ENTITY f \"y\"'>\n  %p1;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;'><!ENTITY % p2 '<!ENTITY f x>'> %p1;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2; <!ENTITY'><!ENTITY % p2 '<!ENTITY f \"y\">'> %p1;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;'><!ENTITY % p2 '&#37;p1;'> %p1;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p1 '<!ELEMENT'> %p1;]><a/>",
]


PE_POSITIONS += [
    b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;x'><!ENTITY % p2 '<!ENTITY f \"y\"'> %p1;]><a/>",
    "<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;é'><!ENTITY % p2 '<!ENTITY f \"y\"'> %p1;]><a/>".encode(),
    b"<!DOCTYPE a [\n<!ENTITY % p1 '&#37;p2;\nx'>\n<!ENTITY % p2 '<!ENTITY f \"y\"'>\n  %p1;]><a/>",
    (
        b"<!DOCTYPE a [<!ENTITY % p0 '&#37;p1;x'><!ENTITY % p1 '&#37;p2;'>"
        b"<!ENTITY % p2 '<!ENTITY f \"y\"'>\n\n %p0;]><a/>"
    ),
    b"<!DOCTYPE a [<!ENTITY % p '<!ENTITY f SYSTEM'> %p;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p '<!ENTITY f PUBLIC'> %p;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p '<!ENTITY f PUBLIC \"x\"'> %p;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p '<!NOTATION n SYSTEM'> %p;]><a/>",
    b"<!DOCTYPE a [<!ENTITY % p '<!NOTATION n PUBLIC'> %p;]><a/>",
]


@pytest.mark.parametrize("data", PE_POSITIONS, ids=range(len(PE_POSITIONS)))
def test_parameter_entity_positions(data):
    assert native_outcome(data) == lxml_outcome(data)


UNDECODABLE_TAIL = [
    b"<r/>\xff",
    b"<r/> \xff",
    b"<r/><!--c-->\xff",
    b"<r/>\xc3",
    b"<r/><!--\xff-->",
    b"<r/><?p \xff?>",
    b"<r><p:s/><b xml:space='z'/></r>\xff",
    b"<r><p:s/><b xml:space='z'/></r> \xff",
    b"<r><p:s/><b xml:space='z'/></r><!--c-->\xff",
    b"<r><p:s/><b xml:space='z'/></r>\xc3",
    b"<r><p:s/><b xml:space='z'/></r><!--\xff-->",
]


@pytest.mark.parametrize("data", UNDECODABLE_TAIL, ids=range(len(UNDECODABLE_TAIL)))
def test_undecodable_bytes_after_the_root(data):
    assert native_outcome(data) == lxml_outcome(data)


@pytest.mark.parametrize(
    "data",
    [
        "<!DOCTYPE a [<!ENTITY e1 '<b c=\"é&amp;\"/>'>]><a>&e1;</a>".encode(),
        "<!DOCTYPE a [<!ENTITY e1 '\ufeff&e2;'><!ENTITY e2 'q'>]><a>&e1;</a>".encode(),
    ],
)
def test_multibyte_entity_text_does_not_panic(data):
    assert native_outcome(data) == lxml_outcome(data)


@pytest.mark.parametrize("label", ["ISO-2022-JP", "CSISO2022JP"])
def test_iso_2022_jp_agrees(label):
    head = f"<?xml version='1.0' encoding='{label}'?>".encode()
    cases = [
        b"\x1b$B" + bytes([a, b]) + b"\x1b(B"
        for a in range(0x21, 0x7F)
        for b in range(0x21, 0x7F)
    ]
    cases += [b"\x1b(J" + bytes([c]) + b"\x1b(B" for c in range(0x20, 0x100)]
    cases += [b"\x1b(I1\x1b(B", b"\x1b$Bx", b"\x1bx", b"\x1b$B!!"]
    for seq in cases:
        data = head + b"<a><?p ." + seq + b".?></a>"
        assert native_outcome(data) == lxml_outcome(data), seq


ERRED = "<r><p:s/><b xml:space='z'/></r>"


def _truncated_cjk():
    out = []
    for label, tail in [
        ("SHIFT_JIS", b"\x81"),
        ("EUC-KR", b"\xa1"),
        ("EUC-JP", b"\x8f"),
        ("GB18030", b"\x81\x30"),
        ("ISO-2022-JP", b"\x1b"),
    ]:
        head = f"<?xml version='1.0' encoding='{label}'?>".encode()
        out += [
            head + ERRED.encode() + tail,
            head + b"<r/>" + tail,
            head + b"<r>" + tail,
            head + b"<r>" + tail + b"</r>",
            head + b"<r/><!--" + tail,
        ]
    return out


def _wide_tails():
    out = []
    for label, codec in [
        ("UCS-4LE", "utf-32-le"),
        ("UTF-32LE", "utf-32-le"),
        ("UCS-4BE", "utf-32-be"),
        ("UTF-32BE", "utf-32-be"),
        ("UTF-16LE", "utf-16-le"),
        ("UTF-16BE", "utf-16-be"),
    ]:
        for body in (ERRED, "<r/>"):
            for tail in (
                b"\xff\xff\xff\xff",
                b"\x00\x00\x11\x00",
                b"\x00\xd8",
                b"\x00",
            ):
                head = f"<?xml version='1.0' encoding='{label}'?>"
                out.append((head + body).encode(codec) + tail)
    for bom, codec in [
        (b"\xff\xfe", "utf-16-le"),
        (b"", "utf-32-le"),
        (b"", "utf-32-be"),
    ]:
        for body in (ERRED, "<r/>"):
            for tail in (b"\xff\xff\xff\xff", b"\x00\xd8", b"\x00"):
                out.append(bom + body.encode(codec) + tail)
    out.append(
        b"\xff\xfe"
        + "<r>".encode("utf-16-le")
        + b"\x00\xd8"
        + "x</r>".encode("utf-16-le")
    )
    out.append(b"\xff\xfe" + "<r/>".encode("utf-16-le") + b"\x00\xdc")
    return out


@pytest.mark.parametrize("data", _truncated_cjk() + _wide_tails())
def test_trailing_incomplete_or_invalid_sequences(data):
    assert native_outcome(data) == lxml_outcome(data)


def test_divergence_undecoded_bytes_in_entity_values():
    """DIV-007: invalid UTF-8 that libxml2 never decodes inside an entity value."""
    for data in [
        b"<!DOCTYPE a [<!ENTITY e '%p1;\xcd'>]><a/>",
        b"<!DOCTYPE a [<!ENTITY % e '%p1;\xcd'>]><a/>",
    ]:
        assert lxml_outcome(data).output is not None
        assert native_outcome(data).error[0] == "Invalid bytes in character encoding"


def test_divergence_columns_of_invalid_bytes_in_entity_values():
    """DIV-007: both reject; lxml's column runs 0 to 8 further, or it reports the next line."""
    before = [
        b"",
        b"x",
        b"\xc3\xa9",
        b"\xe4\xb8\xad",
        b"\xf0\x90\x80\x80",
        b"\n",
        b"x\n",
    ]
    before.append(b"\xc3\xa9\xc3\xa9")
    invalid = [b"\xc1", b"\xff", b"\xe4\xb8", b"\xf0\x90\x80", b"\xc3", b"\x80"]
    invalid += [b"\xed\xa0\x80", b"\xf8\x88\x80\x80"]
    after = [b"", b"y", b"\n", b"\ny", b"\xc3\xa9"]
    deltas = set()
    for a in before:
        for bad in invalid:
            for c in after:
                data = b"<!DOCTYPE a [<!ENTITY e '" + a + bad + c + b"'>]><a/>"
                theirs, ours = lxml_outcome(data).error, native_outcome(data).error
                assert theirs[0] == ours[0] == "Invalid bytes in character encoding"
                if theirs[1] == ours[1]:
                    deltas.add(theirs[2] - ours[2])
                else:
                    assert theirs[1] == ours[1] + 1 and c.startswith(b"\n")
    assert deltas == set(range(9))


CARRIAGE_RETURNS = [
    "&#13;",
    "&#xD;",
    "&#xd;",
    "&#13;&#10;",
    "&#10;",
    "\r",
    "\r\n",
    "&#13;\n",
]
CARRIAGE_RETURNS += ["\r&#10;", "x&#13;y", "&#13;&#13;", "\u00e9&#13;", "<b/>&#13;"]
CARRIAGE_RETURNS += ["&#13;<b>t</b>", " &#13; ", "\r\r", "t\r\n\rt"]
# what the inner entity holds, and how the document refers to the outer one
NESTED_ERRORS = [
    ("&e;", "&e;"),
    ("&e;", "<c a='&e;'/>"),
    ("<p:x/>", "&e;"),
    ("&u;", "&e;"),
    ("<x a='1' a='2'/>", "&e;"),
    ("t", "&e;<p:y/>"),
    ("&g;", "&e;"),
    ("<b>&e;</b>", "\n&e;"),
    ("<b>", "&e;"),
    ("t", "<c a='&e;' xml:space='preserve'>&e;</c>"),
]


def _carriage_return_documents(cr):
    docs = []
    for inner, body in NESTED_ERRORS:
        head = f"<!DOCTYPE a[<!ENTITY f '{inner}'>"
        docs.append(f"{head}<!ENTITY g '{cr}&e;'><!ENTITY e '{cr}&f;'>]><r>{body}</r>")
        docs.append(
            f"{head}<!ENTITY g '&e;'><!ENTITY e 'a{cr}b{cr}&f;{cr}'>]><r>{body}</r>"
        )
    docs += [
        f"<!DOCTYPE a[<!ENTITY e 't{cr}t'>]><r>&e;<b a='&e;'/></r>",
        f"<!DOCTYPE a[<!ENTITY e '{cr}&e;'>]><r>&e;</r>",
        f"<!DOCTYPE a[<!ENTITY % p '{cr}&#37;q;'><!ENTITY % q '&#37;p;'> %p;]><r/>",
        f"<!DOCTYPE a[<!ENTITY % p '{cr}<!ATTLIST a b ID \"1\">'> %p;]><r/>",
        f"<!DOCTYPE a[<!ENTITY e '<b xml:space=\"preserve\">{cr} {cr}</b>'>]><r>&e; </r>",
        f"<!DOCTYPE a[<!ENTITY e '{cr} {cr}<b/>{cr}'>]><r>&e;<c>&e;</c></r>",
        f"<!DOCTYPE a[<!ENTITY e '{cr}<!--{cr}--><?p {cr}?><![CDATA[{cr}]]>'>]><r>&e;</r>",
        f"<!DOCTYPE a[<!ENTITY e '<b a=\"{cr}\"\n>{cr}</b><p:x/>'>]><r>&e;</r>",
    ]
    return [d.encode() for d in docs]


@pytest.mark.parametrize("cr", CARRIAGE_RETURNS, ids=range(len(CARRIAGE_RETURNS)))
def test_carriage_returns_in_entity_text(cr):
    """A carriage return in a general entity is not a line end for the positions of errors
    in entities referenced after it; in a parameter entity it is."""
    for data in _carriage_return_documents(cr):
        assert native_outcome(data) == lxml_outcome(data), data


def test_entity_loop_after_a_carriage_return_reference():
    data = b"<!DOCTYPE a[<!ENTITY f '&e;'><!ENTITY e '&#13;&f;'>]><r>&e;</r>"
    assert native_outcome(data).error == ("Detected an entity reference loop", 1, 5)
    assert lxml_outcome(data).error == ("Detected an entity reference loop", 1, 5)
