"""ELEMSPEED: residuals of the T30b xml-core review (XA-06, 10, 11, 12, 13, 18)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

import pytest

_NO_LXML = "import sys\nsys.modules['lxml'] = None\nsys.modules['lxml.etree'] = None\n"


def _run_child(
    code: str, timeout: float = 20.0, no_lxml: bool = False
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            ("" if not no_lxml else _NO_LXML) + textwrap.dedent(code),
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )


def _ok(proc: subprocess.CompletedProcess[str]) -> None:
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_xa18_a_r_text_clears_the_run_before_a_lone_surrogate_is_refused():
    """Probed on python-pptx 1.0.2 / lxml 6.1.3: `CT_RegularTextRun.text = '\\ud800'` empties
    `a:t` (lxml's own setter removes the old text, then refuses the string); a non-str value is
    refused by `_escape_ctrl_chars` before anything changes."""
    from rusty_pptx.oxml import parse_xml

    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    run = parse_xml(f"<a:r {ns}><a:t>old</a:t></a:r>")
    with pytest.raises(UnicodeEncodeError):
        run.text = "\ud800"
    assert run.text == ""
    assert run[0].text is None

    run = parse_xml(f"<a:r {ns}><a:t>old</a:t></a:r>")
    for value in (5, None):
        with pytest.raises(TypeError):
            run.text = value
        assert run.text == "old"


@pytest.mark.parametrize(
    "value, escaped, start",
    [
        ("\x01A\ud800B", "_x0001_A\ud800B", 8),
        ("\x0b\x01\ud800", "_x000B__x0001_\ud800", 14),
        ("\x1f\r\ud800", "_x001F__x000D_\ud800", 14),
    ],
)
@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_xa18_run_escapes_control_characters_before_refusing_a_surrogate(
    library, value, escaped, start
):
    from importlib import import_module

    oxml = import_module(f"{library}.oxml")
    run_type = import_module(f"{library}.oxml.text").CT_RegularTextRun
    ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
    run = oxml.parse_xml(f"<a:r {ns}><a:t>old</a:t></a:r>")

    with pytest.raises(UnicodeEncodeError) as error:
        run.text = value
    assert (error.value.object, error.value.start, error.value.end) == (
        escaped,
        start,
        start + 1,
    )
    assert run[0].text is None
    assert run_type._escape_ctrl_chars(value) == escaped


@pytest.mark.parametrize("lxml_installed", [True, False], ids=["lxml", "no-lxml"])
def test_xa10_syntax_error_carries_code_position_and_log(lxml_installed):
    """XA-10: a handler written for lxml's `XMLSyntaxError` finds `code`, `position`, `offset`,
    `filename` and a log with the fields of lxml's `_LogEntry`, with or without lxml."""
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml
        errors = []
        for data in (b'<r>', b'<r></x>', b'<r a="1" a="2"/>', b'<r>&bogus;</r>', b'<r><', b'<r/>junk'):
            try:
                parse_xml(data)
            except SyntaxError as exc:
                errors.append(exc)
            else:
                raise AssertionError('malformed XML accepted')
        codes = [(e.code, e.position, e.offset, e.lineno, e.filename) for e in errors]
        assert codes == [
            (77, (1, 4), 3, 1, '<string>'), (76, (1, 8), 7, 1, '<string>'),
            (42, (1, 15), 14, 1, '<string>'), (26, (1, 11), 10, 1, '<string>'),
            (68, (1, 5), 4, 1, '<string>'), (5, (1, 5), 4, 1, '<string>'),
        ], codes
        import sys
        genuine = sys.modules.get('lxml') is not None
        assert all((type(e).__module__ == 'lxml.etree') == genuine for e in errors)
        log = errors[-1].error_log
        assert len(log) == 6 and len(errors[0].error_log) == 1
        entry = log.last_error
        assert (entry.domain, entry.domain_name, entry.type, entry.type_name) == (1, 'PARSER', 5, 'ERR_DOCUMENT_END')
        assert (entry.level, entry.level_name, entry.line, entry.column, entry.filename) == (3, 'FATAL', 1, 5, '<string>')
        assert entry.message == 'Extra content at the end of the document'
        assert [e.type for e in log] == [77, 76, 42, 26, 68, 5]
        assert log[0].message == 'Premature end of data in tag r line 1'
        assert [e.type for e in log.filter_types([42, 26])] == [42, 26]
        assert len(log.filter_from_fatals()) == 6 and len(log.filter_levels(1)) == 0
        assert 77 in log and 999 not in log
        assert repr(entry) == '<string>:1:5:FATAL:PARSER:ERR_DOCUMENT_END: Extra content at the end of the document'
        """,
        no_lxml=not lxml_installed,
    )
    _ok(proc)


def test_div_286_fallback_omits_follow_on_syntax_diagnostics():
    import json

    code = """
        import json
        from LIBRARY.oxml import parse_xml

        try:
            parse_xml(b"<r a")
        except SyntaxError as exc:
            print(json.dumps([
                [entry.type, entry.line, entry.column, entry.message]
                for entry in exc.error_log
            ]))
        else:
            raise AssertionError("truncated root accepted")
    """
    upstream = _run_child(code.replace("LIBRARY", "pptx"))
    fallback = _run_child(code.replace("LIBRARY", "rusty_pptx"), no_lxml=True)
    _ok(upstream)
    _ok(fallback)
    expected = json.loads(upstream.stdout)
    assert [entry[0] for entry in expected] == [41, 65, 73]
    assert json.loads(fallback.stdout) == expected[:1]


@pytest.mark.parametrize("lxml_installed", [True, False], ids=["lxml", "no-lxml"])
def test_xa10_error_log_is_per_thread_and_keeps_the_last_hundred(lxml_installed):
    proc = _run_child(
        """
        import threading
        from rusty_pptx.oxml import parse_xml

        def fail(data):
            try:
                parse_xml(data)
            except SyntaxError as exc:
                return exc
            raise AssertionError('accepted')

        first = fail(b'<r>')
        seen = []
        thread = threading.Thread(target=lambda: seen.append(fail(b'<t>')))
        thread.start(); thread.join()
        assert len(seen[0].error_log) == 1 and len(first.error_log) == 1
        for i in range(106):
            last = fail(f'<e{i}>'.encode())
        assert len(last.error_log) == 100
        assert last.error_log[0].message == 'Premature end of data in tag e6 line 1'
        assert last.error_log[-1].message == 'Premature end of data in tag e105 line 1'
        assert len(first.error_log) == 1
        """,
        no_lxml=not lxml_installed,
    )
    _ok(proc)


@pytest.mark.parametrize(
    ("data", "oracle_name", "native_name"),
    [
        pytest.param(
            b'\xef\xbb\xbf<?xml version="1.0" encoding="ISO-8859-1"?><r/>',
            "WAR_ENCODING_MISMATCH",
            None,
            id="encoding",
        ),
        pytest.param(
            b"<!DOCTYPE r [<!ATTLIST r a CDATA #IMPLIED><!ATTLIST r a CDATA #IMPLIED>]><r/>",
            "DTD_ATTRIBUTE_REDEFINED",
            None,
            id="attribute",
        ),
        pytest.param(
            b"<!DOCTYPE r [<!ELEMENT r EMPTY><!ELEMENT r EMPTY>]><r/>",
            "DTD_ELEM_REDEFINED",
            "ERR_INTERNAL_ERROR",
            id="element",
        ),
    ],
)
def test_fallback_diagnostic_differences_are_measured_against_lxml(
    data, oracle_name, native_name
):
    import json

    code = f"""
        import json
        from LIBRARY.oxml import parse_xml

        errors = []
        for data in ({data!r}, b'<r>'):
            try:
                parse_xml(data)
            except SyntaxError as exc:
                errors.append([entry.type_name for entry in exc.error_log])
            else:
                errors.append(None)
        print(json.dumps(errors))
    """
    for package, head in (("pptx", oracle_name), ("rusty_pptx", native_name)):
        proc = _run_child(
            code.replace("LIBRARY", package), no_lxml=package == "rusty_pptx"
        )
        _ok(proc)
        first = [head] if native_name is not None else None
        last = ([head] if head is not None else []) + ["ERR_TAG_NOT_FINISHED"]
        assert json.loads(proc.stdout) == [first, last]


def test_qname_attribute_value_using_a_default_namespace_is_safe():
    proc = _run_child(
        """
        from lxml.etree import QName
        from rusty_pptx.oxml import parse_xml
        element = parse_xml('<r xmlns="urn:a"/>')
        element.set(QName('urn:a', 'k'), QName('urn:a', 'v'))
        assert element.get('{urn:a}k') == 'ns0:v'
        assert element.nsmap['ns0'] == 'urn:a'
        """
    )
    _ok(proc)


@pytest.mark.parametrize("lxml_installed", [True, False], ids=["lxml", "no-lxml"])
def test_xa11_warnings_of_successful_parses_reach_the_next_error(lxml_installed):
    """XA-11: the oracle's error log still holds the warnings of parses that succeeded."""
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml

        parse_xml(b'<r xmlns="relative"/>')
        parse_xml(b'<?xml version="1.1"?><r/>')
        parse_xml(b'<r xml:space="bogus"/>')
        try:
            parse_xml(b'<r>')
        except SyntaxError as exc:
            log = exc.error_log
        else:
            raise AssertionError('accepted')
        rows = [(e.domain_name, e.type_name, e.level_name, e.line, e.column, e.message) for e in log]
        assert rows == [
            ('NAMESPACE', 'WAR_NS_URI_RELATIVE', 'WARNING', 1, 20, 'xmlns: URI relative is not absolute'),
            ('PARSER', 'WAR_UNKNOWN_VERSION', 'WARNING', 1, 20, "Unsupported version '1.1'"),
            ('PARSER', 'WAR_SPACE_VALUE', 'WARNING', 1, 21,
             'Invalid value "bogus" for xml:space : "default" or "preserve" expected'),
            ('PARSER', 'ERR_TAG_NOT_FINISHED', 'FATAL', 1, 4, 'Premature end of data in tag r line 1'),
        ], rows
        assert [e.type_name for e in log.filter_from_warnings()] == [e.type_name for e in log]
        assert len(log.filter_levels(1)) == 3
        """,
        no_lxml=not lxml_installed,
    )
    _ok(proc)


_XA12 = """
import resource, sys
from rusty_pptx.oxml import parse_xml
@PLANT@

def peak():
    if sys.platform == 'linux':
        with open('/proc/self/status') as status:
            for line in status:
                if line.startswith('VmHWM:'):
                    return int(line.split()[1]) << 10
    unit = 1 if sys.platform == 'darwin' else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit

data = b'<r></x>'.ljust(32 << 20, b'a')
try:
    parse_xml(b'<r>')
except SyntaxError:
    pass
before = peak()
for _ in range(3):
    try:
        parse_xml(data)
    except SyntaxError as exc:
        assert exc.code == 76
    else:
        raise AssertionError('accepted')
grown = peak() - before
assert grown < 8 << 20, ('grown', grown)
before = peak()
control = bytes(bytearray(data))
copied = peak() - before
assert copied > 24 << 20, ('copied', copied)
"""
_XA12_COPY = """
_parse = parse_xml
def parse_xml(data):
    held = bytearray(data) if len(data) > (1 << 20) else b''
    try:
        return _parse(data)
    finally:
        del held
"""


def _xa12(lxml_installed: bool, planted: bool):
    """The parent holds 256 MiB, standing for a long pytest worker: Linux seeds a child's
    `ru_maxrss` with the parent's resident size at exec, so there it never rises and a growth
    check passes vacuously. `VmHWM` is the child's own peak. The rejected input is parsed before
    the control copy is made, because a peak never falls back."""
    ballast = bytearray(256 << 20)
    for offset in range(0, len(ballast), 4096):
        ballast[offset] = 1
    try:
        return _run_child(
            _XA12.replace("@PLANT@", _XA12_COPY if planted else ""),
            timeout=60.0,
            no_lxml=not lxml_installed,
        )
    finally:
        del ballast


@pytest.mark.parametrize("lxml_installed", [True, False], ids=["lxml", "no-lxml"])
def test_xa12_a_rejected_input_is_not_copied(lxml_installed):
    """XA-12: a 32 MiB bytes object rejected in its first bytes cost 65 MiB (no lxml) and 99 MiB
    (lxml) of peak memory beyond itself, against 0.2 MiB for lxml alone."""
    _ok(_xa12(lxml_installed, planted=False))


@pytest.mark.parametrize("lxml_installed", [True, False], ids=["lxml", "no-lxml"])
def test_xa12_a_copy_inside_the_parse_is_seen(lxml_installed):
    proc = _xa12(lxml_installed, planted=True)
    assert proc.returncode != 0
    assert "('grown'," in proc.stderr, proc.stderr


_LOG_CORPUS = [
    b"<r>", b"<r></x>", b'<r a="1" a="2"/>', b"<r>&bogus;</r>", b"<r><", b"<r/>junk", b"",
    b"   ", b'<?xml version="1.0"?>', b"<r", b"<r a", b"<r a=", b"<r a=1/>", b'<r a="1',
    b'<r a="<"/>', b"<r></r></r>", b"<1/>", b"<r>&;</r>", b"<r>&#xZ;</r>", b"<r>&#0;</r>",
    b"<r>]]></r>", b"<r><!--", b"<r><!-- -- --></r>", b"<r><![CDATA[x</r>", b"<r><?pi",
    b'<?xml version="2.0"?><r/>', b'<?xml version="1.0" encoding="bogus"?><r/>',
    b'<?xml version="1.0" standalone="maybe"?><r/>', b"<p:r/>", b'<r xmlns:xml="urn:x"/>',
    b'<r xmlns:p=""/>', b"<r><a></r>", b"<r>\x01</r>", b'<r a="\x01"/>',
    b'<!DOCTYPE r [<!ENTITY e "&e;">]><r>&e;</r>', b"<r/><r/>", b"<r>text", b"<a><b></a></b>",
    b'<r:a xmlns:r="urn:r" r:b="1" r:b="2"/>', b"<r>&amp</r>", b"<r>&#12345678;</r>",
    b'<?xml version="1.0"?><?xml version="1.0"?><r/>', b"<r><?x:y z?></r>", b"<!DOCTYPE r",
    b'<r xmlns:p="urn:p" p:a="1" xmlns:q="urn:p" q:a="2"/>',
]  # fmt: skip


def test_xa10_first_diagnostic_of_each_rejected_input_is_lxml_s():
    """The parser's own log agrees with lxml's on the first entry (domain, type, level, place,
    message) of every input in a corpus that covers the diagnostics OOXML parts meet. Later
    entries are the cascade libxml2 goes on to report after its first fatal error."""
    etree = pytest.importorskip("lxml.etree")
    proc = _run_child(
        f"""
        import json
        from rusty_pptx.oxml import parse_xml
        out = []
        seen = 0
        for data in {_LOG_CORPUS!r}:
            try:
                parse_xml(data)
                out.append(None)
            except SyntaxError as exc:
                e = exc.error_log[seen]
                seen = len(exc.error_log)
                out.append([exc.code, e.domain, e.type, e.level, e.line, e.column, e.message])
        print(json.dumps(out))
        """,
        no_lxml=True,
    )
    _ok(proc)
    import json

    ours = json.loads(proc.stdout)
    assert len(ours) == len(_LOG_CORPUS)
    for data, row in zip(_LOG_CORPUS, ours):
        parser = etree.XMLParser(remove_blank_text=True, resolve_entities=False)
        etree.clear_error_log()
        try:
            etree.fromstring(data, parser)
            theirs = None
        except etree.XMLSyntaxError as exc:
            e = exc.error_log[0]
            theirs = [exc.code, e.domain, e.type, e.level, e.line, e.column, e.message]
        assert row == theirs, data


def test_xa13_generated_members_are_on_their_classes():
    """XA-13 (probed on python-pptx 1.0.2): xmlchemy puts a property or a function on the class
    for every child and attribute it declares, so the name is a class attribute, is in `dir()`,
    and works on an element made by calling the class, whatever the element's own name is."""
    proc = _run_child(
        """
        from rusty_pptx.oxml.slide import CT_Slide
        from rusty_pptx.oxml.xmlchemy import OxmlElement

        assert isinstance(CT_Slide.cSld, property)
        assert callable(CT_Slide.get_or_add_clrMapOvr)
        assert not hasattr(CT_Slide, '_add_cSld')
        child = OxmlElement('p:cSld')
        slide = CT_Slide(child)
        assert slide.cSld is child
        added = slide.get_or_add_clrMapOvr()
        assert [c.tag.rpartition('}')[2] for c in slide] == ['cSld', 'clrMapOvr']
        assert slide.get_or_add_clrMapOvr() is added
        assert CT_Slide.get_or_add_clrMapOvr(slide) is added
        assert {'cSld', 'clrMapOvr', 'get_or_add_clrMapOvr'} <= set(dir(slide))
        import sys
        modern = sys.version_info >= (3, 11)
        for action, message in (
            (lambda: setattr(slide, 'cSld', 5), "property 'get_child_element' of 'CT_Slide' object has no setter" if modern else "can't set attribute"),
            (lambda: delattr(slide, 'cSld'), "property 'get_child_element' of 'CT_Slide' object has no deleter" if modern else "can't delete attribute"),
        ):
            try:
                action()
            except AttributeError as exc:
                assert str(exc) == message, str(exc)
            else:
                raise AssertionError('no error')
        """
    )
    _ok(proc)


def test_xa13_the_class_property_is_one_object_with_a_writer():
    """The property reading the class answers is made once, and an attribute's has the writer."""
    proc = _run_child(
        """
        from rusty_pptx.oxml.text import CT_TextCharacterProperties
        from rusty_pptx.oxml.slide import CT_Slide

        first = CT_TextCharacterProperties.b
        assert first is CT_TextCharacterProperties.b and isinstance(first, property)
        assert first.fset is not None and first.fdel is not None
        assert CT_Slide.cSld.fset is None
        """
    )
    _ok(proc)


@pytest.mark.parametrize("lxml_installed", [True, False], ids=["lxml", "no-lxml"])
def test_the_error_log_filters_like_lxml_and_keeps_its_entries(lxml_installed):
    proc = _run_child(
        """
        import itertools
        from rusty_pptx.oxml import parse_xml

        try:
            parse_xml(b'<r>')
        except SyntaxError as exc:
            log = exc.error_log
        assert len(log.filter_types(itertools.repeat(77))) == 1
        assert log[0] is log[0] is list(log)[0] is log.copy()[0] is log.last_error
        assert log.filter_levels(3).last_error is log[0]
        assert len(log.filter_types(76)) == 0
        """,
        no_lxml=not lxml_installed,
    )
    _ok(proc)


def test_a_qname_assigned_as_a_tag_is_not_kept_alive_by_the_element():
    """The tag cache answers a plain str for a QName, which may hold the element."""
    etree = pytest.importorskip("lxml.etree")
    del etree
    proc = _run_child(
        """
        import gc, weakref
        from lxml.etree import QName
        from rusty_pptx.oxml import parse_xml

        class Holder(QName):
            pass

        element = parse_xml(b'<r/>')
        holder = Holder('x')
        holder.element = element
        element.tag = holder
        assert element.tag == 'x'
        ref = weakref.ref(holder)
        del holder
        gc.collect()
        assert ref() is None
        """
    )
    _ok(proc)


def test_warnings_of_parts_opened_with_a_deck_reach_the_next_error():
    """The XML 1.1 part of a deck is parsed on a worker thread; its warning is the thread's own."""
    proc = _run_child(
        """
        import io, zipfile
        from rusty_pptx import Presentation
        from rusty_pptx.oxml import parse_xml

        buffer = io.BytesIO()
        Presentation().save(buffer)
        out = io.BytesIO()
        with zipfile.ZipFile(buffer) as source, zipfile.ZipFile(out, 'w') as target:
            for name in source.namelist():
                blob = source.read(name)
                if name == 'ppt/presentation.xml':
                    blob = blob.replace(b"version='1.0'", b"version='1.1'", 1)
                target.writestr(name, blob)
        out.seek(0)
        Presentation(out)
        try:
            parse_xml(b'<r>')
        except SyntaxError as exc:
            codes = [e.type for e in exc.error_log]
        assert codes == [97, 77], codes
        """,
        no_lxml=True,
    )
    _ok(proc)


def test_every_hand_written_member_is_on_its_class():
    """ELEMSPEED round 2: an element has no `__getattr__`, so each member python-pptx writes by
    hand on an oxml class is an attribute of the class that has it, upstream's own."""
    import importlib
    import json
    import pathlib

    rows = json.loads(
        (pathlib.Path(__file__).parent.parent / "contracts" / "oxml.json").read_text(
            "utf-8"
        )
    )["rows"]
    missing = []
    overridden = []
    for row in rows:
        if row["kind"] != "hand":
            continue
        module, cls, member = row["id"].rsplit(".", 2)
        # The package-part helpers are functions of the part classes here, and `spTree` is on the
        # five slide-like roots, not on their private base.
        if module == "pptx.opc.oxml" or cls == "_BaseSlideElement":
            continue
        owner = getattr(importlib.import_module("rusty_" + module), cls, None)
        if owner is None or not hasattr(owner, member):
            missing.append(row["id"])
        elif member not in vars(owner) and not member.startswith("__"):
            overridden.append(row["id"])
    assert missing == []
    assert overridden == []


def test_the_nodes_that_are_no_elements_are_classes_of_their_own():
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b'<!DOCTYPE r [<!ENTITY x "text">]><r><!--c--><?pi y?>&x;<e/></r>')
    names = [type(child).__name__ for child in root]
    assert names == ["_Comment", "_ProcessingInstruction", "_Entity", "_Element"]
    for child in root:
        assert type(child).__module__ == "lxml.etree"
    assert not hasattr(root[0], "rId") and root[3].tag == "e"
