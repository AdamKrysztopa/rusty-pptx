"""Regression tests for T30b xml-core findings."""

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


def test_t30b_002_pe_amplification_budget():
    """T30b-002 (p03-R1): DTD parameter entities enforce a cumulative amplification budget.

    Oracle probe (python-pptx 1.0.2 / lxml 6.1.3 / libxml2 2.14.6):
      - 4-way depth=7 empty PE -> OK
      - 4-way depth=8 empty PE -> XMLSyntaxError('Maximum entity amplification factor exceeded, ...')
      - 10-way depth=5 empty PE -> XMLSyntaxError('Maximum entity amplification factor exceeded, ...')
    """
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml

        def pe_bomb(fanout: int, depth: int) -> bytes:
            decls = ['<!ENTITY % p0 "">']
            for i in range(1, depth + 1):
                refs = f"&#37;p{i - 1};" * fanout
                decls.append(f'<!ENTITY % p{i} "{refs}">')
            return ("<!DOCTYPE r [" + "\\n".join(decls) + f" %p{depth};]><r/>").encode()

        # Depth 7 (4-way) stays under libxml2's 1,000,000-byte free expansion budget.
        el = parse_xml(pe_bomb(4, 7))
        assert el.tag == "r"

        # Depth 8 (4-way) exceeds the amplification budget, matching libxml2 2.14.6.
        try:
            parse_xml(pe_bomb(4, 8))
        except SyntaxError as exc:
            assert type(exc).__name__ == "XMLSyntaxError", type(exc)
            assert "Maximum entity amplification factor exceeded" in str(exc), repr(str(exc))
        else:
            raise AssertionError("4-way depth=8 PE bomb was accepted")

        # 10-way depth=17 (~10^17 leaf expansions) must reject immediately, not hang.
        try:
            parse_xml(pe_bomb(10, 17))
        except SyntaxError as exc:
            assert type(exc).__name__ == "XMLSyntaxError", type(exc)
            assert "Maximum entity amplification factor exceeded" in str(exc), repr(str(exc))
        else:
            raise AssertionError("10-way depth=17 PE bomb was accepted")
        """,
        timeout=5.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_003_general_entity_amplification_budget():
    """T30b-003 (p05-R1, p05-R2, p07-R1): general entity amplification budget in attrs, content, XPath.

    Oracle probe (python-pptx 1.0.2 / lxml 6.1.3 / libxml2 2.14.6):
      - GE attr (10B leaf, 10x/level) L=4 -> OK (100_000 chars); L=5 -> XMLSyntaxError amplification
      - GE content (10B leaf, 10x/level) L=4 -> OK; L=5 -> XMLSyntaxError amplification
      - GE content ('x' leaf, 10x/level) L=4 -> OK (string(.) len 10_000); L=5 -> XMLSyntaxError amplification
    """
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml

        def ge_chain(leaf: str, levels: int, use: str) -> bytes:
            decls = [f'<!ENTITY e0 "{leaf}">']
            for i in range(1, levels + 1):
                refs = f"&e{i - 1};" * 10
                decls.append(f'<!ENTITY e{i} "{refs}">')
            body = f'<r x="&e{levels};"/>' if use == "attr" else f'<r>&e{levels};</r>'
            return ("<!DOCTYPE r [" + "\\n".join(decls) + "]>" + body).encode()

        # L=4 accepted in attr and content, matching oracle.
        el = parse_xml(ge_chain("0123456789", 4, "attr"))
        assert len(el.get("x")) == 100_000
        el_c = parse_xml(ge_chain("x", 4, "content"))
        assert len(el_c.xpath("string(.)")) == 10_000

        # L=5 rejected in attr and content, matching oracle.
        for label, xml in [
            ("attr L=5", ge_chain("0123456789", 5, "attr")),
            ("attr L=9", ge_chain("0123456789", 9, "attr")),
            ("content L=5", ge_chain("0123456789", 5, "content")),
            ("content L=12", ge_chain("0123456789", 12, "content")),
            ("content-x L=5", ge_chain("x", 5, "content")),
            ("content-x L=10", ge_chain("x", 10, "content")),
        ]:
            try:
                parse_xml(xml)
            except SyntaxError as exc:
                assert type(exc).__name__ == "XMLSyntaxError", (label, type(exc))
                assert "Maximum entity amplification factor exceeded" in str(exc), (label, str(exc))
            else:
                raise AssertionError(f"{label} was accepted")
        """,
        timeout=5.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_004_elementpath_streaming_find():
    """T30b-004 (p03-R2): ElementPath find()/findtext() stream steps and stop at first match.

    Oracle probe (python-pptx 1.0.2 / lxml 6.1.3):
      r = parse_xml(b"<r><x/><x/></r>")
      r.find("*/../" * 40 + "x").tag == "x"
      r.findtext("*/../" * 40 + "x") == ""
    """
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml

        r = parse_xml(b"<r><x>first</x><x>second</x></r>")
        q = "*/../" * 40 + "x"
        hit = r.find(q)
        assert hit is not None and hit.tag == "x" and hit.text == "first"
        assert r.findtext(q) == "first"
        """,
        timeout=2.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_013_interner_fork_safety():
    """T30b-013 (p04-R2): forking during detached XML parsing must not strand the interner mutex."""
    proc = _run_child(
        """
        import io
        import os
        import threading
        import time
        import zipfile
        from rusty_pptx import Presentation
        from rusty_pptx.oxml import parse_xml

        if not hasattr(os, "fork"):
            raise SystemExit(0)

        # Build a base valid pptx, then generate variants with many novel dynamic tags
        # so Presentation(BytesIO(...)) spends detached parse time inside Atom::intern().
        base = io.BytesIO()
        Presentation().save(base)
        base_bytes = base.getvalue()

        def make_variant(seq: int) -> bytes:
            out = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(base_bytes), "r") as zin:
                with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as zout:
                    for info in zin.infolist():
                        data = zin.read(info.filename)
                        if info.filename == "ppt/presentation.xml":
                            tags = "".join(f"<u_{seq}_{k}/>" for k in range(2500))
                            data = data.replace(b"</p:presentation>", f"<p:extLst>{tags}</p:extLst></p:presentation>".encode())
                        zout.writestr(info, data)
            return out.getvalue()

        variants = [make_variant(i) for i in range(6)]
        stop = threading.Event()
        started = threading.Barrier(3)
        finished = [False, False]

        def loader(worker):
            idx = 0
            started.wait(timeout=2.0)
            while not stop.is_set():
                Presentation(io.BytesIO(variants[idx % len(variants)]))
                idx += 1
            finished[worker] = idx > 0

        threads = [threading.Thread(target=loader, args=(i,), daemon=True) for i in range(2)]
        for t in threads:
            t.start()

        try:
            started.wait(timeout=2.0)
            for k in range(25):
                pid = os.fork()
                if pid == 0:
                    el = parse_xml(f"<t30b_013_child_novel_{k}/>".encode())
                    os._exit(0 if el.tag == f"t30b_013_child_novel_{k}" else 1)
                deadline = time.monotonic() + 2.0
                while True:
                    wpid, status = os.waitpid(pid, os.WNOHANG)
                    if wpid == pid:
                        assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, status
                        break
                    if time.monotonic() > deadline:
                        os.kill(pid, 9)
                        os.waitpid(pid, 0)
                        raise AssertionError(f"forked child {k} did not finish parsing within 2 seconds")
                    time.sleep(0.005)
        finally:
            stop.set()
            for t in threads:
                t.join(timeout=2.0)
        assert all(finished), "both background loaders must complete a load"
        """,
        timeout=30.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_stream_open_keeps_xml_buffers_through_part_load(library):
    """Keep Python-owned input alive across the detached native load."""
    proc = _run_child(
        f"""
        import gc
        import io
        import zipfile
        from {library} import Presentation
        from {library}.opc.constants import CONTENT_TYPE as CT
        from {library}.opc.package import PartFactory, XmlPart

        data = io.BytesIO()
        Presentation().save(data)
        events = []
        original_read = zipfile.ZipFile.read

        class Tracked(bytes):
            def __del__(self):
                events.append("released")

        class Master(XmlPart):
            @classmethod
            def load(cls, partname, content_type, package, blob):
                events.append("master")
                return super().load(partname, content_type, package, blob)

        def read(self, name, *args, **kwargs):
            blob = original_read(self, name, *args, **kwargs)
            return Tracked(blob) if name == "ppt/presentation.xml" else blob

        zipfile.ZipFile.read = read
        PartFactory.part_type_for[CT.PML_SLIDE_MASTER] = Master
        Presentation(data)
        gc.collect()
        assert events == ["master", "released"], events
        """
    )
    assert proc.returncode == 0, proc.stderr


def test_t30b_001_queries_do_not_intern_dynamic_names():
    """T30b-001 (p03-R3, p07-R2): ElementPath attribute queries and XPath namespace args do not leak."""
    proc = _run_child(
        """
        import gc
        import resource
        import sys
        from rusty_pptx.oxml import parse_xml

        def rss_bytes() -> int:
            if sys.platform == "linux":
                with open("/proc/self/status") as status:
                    for line in status:
                        if line.startswith("VmHWM:"):
                            return int(line.split()[1]) << 10
            r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return r if sys.platform == "darwin" else r * 1024

        pad = "z" * 200
        root = parse_xml(b'<r a="1"/>')

        for i in range(500):
            root.findall(f".[@w_{i}_{pad}]")
            root.xpath("1", namespaces={"p": f"urn:warm:{i}:{pad}"})
        gc.collect()
        before = rss_bytes()

        # 30,000 * 2 unique ~215B strings ~= 16+ MiB if interned globally.
        for i in range(30_000):
            assert root.findall(f".[@q_{i}_{pad}]") == []
            assert root.xpath("1", namespaces={"p": f"urn:loop:{i}:{pad}"}) == 1.0
        gc.collect()
        after = rss_bytes()
        growth = after - before
        assert growth < 4 * 1024 * 1024, f"read-only queries leaked {growth / (1024 * 1024):.1f} MiB"
        """,
        timeout=20.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


_NAME_CHURN = """
import gc
import resource
import sys
{imports}

def peak():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024

pad = "n" * 2048

def attempt(xml):
    {attempt}

for i in range(64):
    attempt(f'<r warm_{{i}}_{{pad}}="v"/>' + "{tail}")
gc.collect()
before = peak()
for i in range(8000):
    attempt(f'<r attr_{{i}}_{{pad}}="v"/>' + "{tail}")
gc.collect()
print(peak() - before)
"""


def _name_churn_growth(imports: str, attempt: str, tail: str) -> int:
    proc = _run_child(
        _NAME_CHURN.format(imports=imports, attempt=attempt, tail=tail), timeout=60.0
    )
    assert proc.returncode == 0, f"rc={proc.returncode}\nstderr={proc.stderr}"
    return int(proc.stdout.strip())


def test_t30b_001_discarded_document_names_are_reclaimed():
    """8000 documents with distinct 2 KiB attribute names, each dropped at once, hold the
    peak: with a process-wide name table they retain 16 MiB."""
    growth = _name_churn_growth(
        "from rusty_pptx.oxml import parse_xml", "parse_xml(xml.encode())", ""
    )
    assert growth < 4 * 1024 * 1024, f"discarded XML names retained {growth} bytes"


def test_t30b_001_failed_parses_retain_no_more_than_lxml():
    """A failed parse asks lxml for its error object, and lxml keeps about 2 KiB per distinct
    name itself; the native side may not add to that."""
    native = _name_churn_growth(
        "from rusty_pptx.oxml import parse_xml",
        "\n    try:\n        parse_xml(xml.encode())\n    except SyntaxError:\n        pass",
        "<",
    )
    lxml = _name_churn_growth(
        "from lxml import etree",
        "\n    try:\n        etree.fromstring(xml.encode(), etree.XMLParser(remove_blank_text=True, resolve_entities=False))\n    except SyntaxError:\n        pass",
        "<",
    )
    assert native <= lxml + 2 * 1024 * 1024, (native, lxml)


def test_t30b_017_linear_duplicate_attr_and_xmlns_checks():
    """T30b-017 (p05-R3): attribute and xmlns duplicate checks are O(n), not O(n^2)."""
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml

        # 20k attributes on fast path and 15k on exact path (with DOCTYPE) + 15k xmlns decls.
        attrs_fast = " ".join(f'a{i}="1"' for i in range(20_000))
        el = parse_xml(f"<r {attrs_fast}/>".encode())
        assert el.get("a19999") == "1"

        attrs_exact = " ".join(f'a{i}="1"' for i in range(15_000))
        el2 = parse_xml(f"<!DOCTYPE r []><r {attrs_exact}/>".encode())
        assert el2.get("a14999") == "1"

        decls = " ".join(f'xmlns:p{i}="urn:n{i}"' for i in range(15_000))
        el3 = parse_xml(f"<r {decls}/>".encode())
        assert el3.tag == "r"

        # Duplicate detection still reports exact errors in source order above threshold.
        many = " ".join(f'k{i}="1"' for i in range(30))
        try:
            parse_xml(f'<r {many} k5="2"/>'.encode())
        except SyntaxError as exc:
            assert "Attribute k5 redefined" in str(exc), str(exc)
        else:
            raise AssertionError("duplicate attr accepted")

        many_ns = " ".join(f'xmlns:p{i}="urn:x{i}"' for i in range(30))
        try:
            parse_xml(f'<r {many_ns} xmlns:p5="urn:dup"/>'.encode())
        except SyntaxError as exc:
            assert "Attribute xmlns:p5 redefined" in str(exc), str(exc)
        else:
            raise AssertionError("duplicate xmlns accepted")
        """,
        timeout=3.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_018_indexed_namespace_prefix_lookup():
    """T30b-018 (p05-R4): prefix resolution does not linearly scan all in-scope xmlns bindings."""
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml

        # 15k xmlns decls + 15k child elements on both fast and exact paths.
        decls = " ".join(f'xmlns:p{i}="urn:ns{i}"' for i in range(15_000))
        kids = "<c/>" * 15_000
        el = parse_xml(f"<r {decls}>{kids}</r>".encode())
        assert len(el) == 15_000

        el2 = parse_xml(f"<!DOCTYPE r []><r {decls}>{kids}</r>".encode())
        assert len(el2) == 15_000

        # Shadowing and popping across nested elements still resolves innermost binding.
        decls2 = " ".join(f'xmlns:p{i}="urn:ns{i}"' for i in range(1, 40))
        doc = parse_xml(
            f'<r {decls2} xmlns:p0="urn:outer"><a xmlns:p0="urn:inner"><p0:x/></a><p0:y/></r>'.encode()
        )
        assert doc[0][0].tag == "{urn:inner}x"
        assert doc[1].tag == "{urn:outer}y"
        """,
        timeout=3.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_109_itertext_switch_bound_and_progress():
    """T30b-109 (p18-R11): itertext bounds no-progress cross-package switches and keeps progress."""
    proc = _run_child(
        """
        import threading
        from rusty_pptx.oxml import parse_xml

        # 1. Legitimate deep tree moved across >64 distinct packages still completes.
        depth = 80
        xml = "".join(f"<n{i}>" for i in range(depth)) + "leaf" + "".join(
            f"</n{i}>t{i}" if i > 0 else f"</n{i}>" for i in reversed(range(depth))
        )
        root = parse_xml(xml.encode())
        nodes = [root]
        cur = root
        while len(cur):
            cur = cur[0]
            nodes.append(cur)
        it = root.itertext()
        assert next(it) == "leaf"
        holders = [parse_xml(b"<h/>") for _ in range(len(nodes))]
        for holder, node in zip(holders, nodes):
            if node is not root:
                holder.append(node)
        # Advancing ascends through >64 distinct packages, making stack progress each hop.
        rest = list(it)
        # Probe, python-pptx 1.0.2: the same moves give every tail, innermost first.
        assert rest == [f"t{i}" for i in range(depth - 1, 0, -1)], rest

        # 2. Concurrent ping-pong between two packages must not hang itertext.
        r1 = parse_xml(b"<r><c>a<d>b</d></c></r>")
        r2 = parse_xml(b"<o/>")
        c = r1[0]
        stop = threading.Event()

        def mover():
            while not stop.is_set():
                try:
                    r2.append(c)
                    r1.append(c)
                except RuntimeError:
                    pass

        t = threading.Thread(target=mover, daemon=True)
        t.start()
        try:
            for _ in range(200):
                it2 = r1.itertext()
                try:
                    list(it2)
                except RuntimeError as exc:
                    assert "lost track" in str(exc), str(exc)
        finally:
            stop.set()
            t.join(timeout=2.0)
        """,
        timeout=10.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_006_utf32_bom():
    """Oracle: python-pptx 1.0.2 returns tag 'r' for both UTF-32 BOM byte orders."""
    from rusty_pptx.oxml import parse_xml

    for bom, encoding in (
        (b"\x00\x00\xfe\xff", "utf-32-be"),
        (b"\xff\xfe\x00\x00", "utf-32-le"),
    ):
        assert parse_xml(bom + "<r/>".encode(encoding)).tag == "r"


def test_t30b_007_numeric_host_prefix():
    """Oracle python-pptx 1.0.2 accepts all three namespace URI hosts."""
    from rusty_pptx.oxml import parse_xml

    for uri in ("http://1.2.3.4foo/", "http://1.2.3.4.example/", "http://1.2.3.4:80/"):
        assert parse_xml(f'<r xmlns="{uri}"/>'.encode()).tag == f"{{{uri}}}r"


def test_t30b_008_dtd_name_limits():
    """Oracle python-pptx 1.0.2 rejects all four with the indicated diagnostic."""
    from rusty_pptx.oxml import parse_xml

    name = "a" * 50001
    cases = (
        ("<!DOCTYPE " + name + "><r/>", "Name too long: Name, line 1, column 50012"),
        (
            "<!DOCTYPE r [<!ELEMENT " + name + " EMPTY>]><r/>",
            "Name too long: Name, line 1, column 50025",
        ),
        (
            "<!DOCTYPE r [<!ENTITY " + name + " 'x'>]><r/>",
            "Name too long: Name, line 1, column 50024",
        ),
        (
            "<!DOCTYPE r [<!ATTLIST r a (" + name + ") #IMPLIED>]><r/>",
            "Name too long: NmToken, line 1, column 50020",
        ),
        (
            "<!DOCTYPE r [<!ATTLIST r a (" + name + "\x00) #IMPLIED>]><r/>",
            "Name too long: NmToken, line 1, column 50020",
        ),
        (
            "<!DOCTYPE r [<!ATTLIST r a (" + "é" * 24999 + ") #IMPLIED>]><r/>",
            "Name too long: NmToken, line 1, column 25025",
        ),
    )
    for xml, message in cases:
        try:
            parse_xml(xml.encode())
        except SyntaxError as exc:
            assert message in str(exc)
        else:
            raise AssertionError(f"accepted oversized {message}")
    assert parse_xml(("<!DOCTYPE " + "a" * 50000 + "><r/>").encode()).tag == "r"
    assert (
        parse_xml(
            (
                "<!DOCTYPE r [<!ATTLIST r a (" + "a" * 49991 + ") #IMPLIED>]><r/>"
            ).encode()
        ).tag
        == "r"
    )


def test_t30b_009_integer_conversion_limit():
    """Oracle python-pptx 1.0.2 applies the current integer digit limit to indexes."""
    proc = _run_child(
        """
        import sys
        from rusty_pptx.oxml import parse_xml
        if not hasattr(sys, 'set_int_max_str_digits'):
            raise SystemExit(0)
        sys.set_int_max_str_digits(640)
        root = parse_xml(b'<r><x/></r>')
        digits = '9' * 641
        try:
            int(digits)
        except ValueError as exc:
            expected = str(exc)
        else:
            raise AssertionError('interpreter did not enforce the digit limit')
        for method in ('find', 'findall', 'iterfind', 'findtext'):
            try:
                getattr(root, method)('x[' + digits + ']')
            except ValueError as exc:
                assert str(exc) == expected
            else:
                raise AssertionError(method + ' ignored the digit limit')
            getattr(root, method)("x[@id='" + digits + "']")
            try:
                getattr(root, method)('x[last()-' + digits + ']')
            except SyntaxError as exc:
                assert 'unsupported expression' in str(exc)
            else:
                raise AssertionError(method + ' accepted the invalid last() offset')
        sys.set_int_max_str_digits(0)
        assert root.findall('x[' + digits + ']') == []
        sys.set_int_max_str_digits(640)
        assert root.findall('x[' + digits + ']') == []
        """
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_009_selector_cache_scope_and_eviction():
    """Oracle caches successful selectors across methods and threads, keyed by namespaces."""
    proc = _run_child(
        """
        import sys, threading
        from rusty_pptx.oxml import parse_xml
        if not hasattr(sys, 'set_int_max_str_digits'):
            raise SystemExit(0)
        root = parse_xml(b'<r><x/></r>')
        path = 'x[' + '9' * 641 + ']'
        ns = {'p': 'urn:x'}
        sys.set_int_max_str_digits(0)
        assert root.findall(path, ns) == []
        assert root.findall(path + '/', ns) == []
        sys.set_int_max_str_digits(640)
        assert root.findall(path + '/*', ns) == []
        assert root.find(path, ns) is None
        seen = []
        thread = threading.Thread(target=lambda: seen.append(root.findall(path, ns)))
        thread.start(); thread.join(timeout=2)
        assert not thread.is_alive() and seen == [[]], seen
        try:
            root.findall(path, {'p': 'urn:y'})
        except ValueError:
            pass
        else:
            raise AssertionError('namespace mapping was not part of cache key')
        for i in range(102):
            root.findall('missing' + str(i))
        try:
            root.findall(path, ns)
        except ValueError:
            pass
        else:
            raise AssertionError('selector survived cache eviction')
        """
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_t30b_009_selector_cache_fork_is_process_local():
    """A fork inherits successful selectors but child cache changes stay in the child."""
    proc = _run_child(
        """
        import os, sys, traceback
        from rusty_pptx.oxml import parse_xml
        if not hasattr(sys, 'set_int_max_str_digits'):
            raise SystemExit(0)
        root = parse_xml(b'<r><x/></r>')
        first = 'x[' + '9' * 641 + ']'
        second = 'x[' + '8' * 641 + ']'
        sys.set_int_max_str_digits(0)
        assert root.findall(first) == []
        sys.set_int_max_str_digits(640)
        pid = os.fork()
        if pid == 0:
            try:
                assert root.findall(first) == []
                sys.set_int_max_str_digits(0)
                assert root.findall(second) == []
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        _, status = os.waitpid(pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        try:
            root.findall(second)
        except ValueError:
            pass
        else:
            raise AssertionError('child selector cache leaked into parent')
        """
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_010_line_after_parameter_entity():
    """Oracle python-pptx 1.0.2 reports line 2, column 13 for each newline form."""
    from rusty_pptx.oxml import parse_xml

    for newline, location in (
        ("\r", "line 2, column 13"),
        ("\r\n", "line 2, column 13"),
        ("\n", "line 2, column 13"),
        ("\r\r", "line 3, column 13"),
        ("\n\r", "line 3, column 13"),
    ):
        xml = '<!DOCTYPE r [<!ENTITY % p "">%p;' + newline + "<!ELEMENT r BAD>]><r/>"
        try:
            parse_xml(xml.encode())
        except SyntaxError as exc:
            assert location in str(exc)
        else:
            raise AssertionError("invalid element declaration accepted")
    try:
        parse_xml(b'<!DOCTYPE r [<!ENTITY % p "">\r<!ELEMENT r BAD>]><r/>')
    except SyntaxError as exc:
        assert "line 1, column 42" in str(exc)
    else:
        raise AssertionError("invalid element declaration accepted")


def test_t30b_011_namespace_entity_character_reference():
    """Oracle python-pptx 1.0.2 preserves the nested CR reference in the namespace."""
    from rusty_pptx.oxml import parse_xml

    entities = (
        ("urn:a&#38;#38;#13;b", "urn:a\rb"),
        ("urn:a&#38;#13;b", "urn:a b"),
        ("urn:a&#13;b", "urn:a b"),
        ("urn:a\rb", "urn:a b"),
    )
    for entity, uri in entities:
        xml = (
            "<!DOCTYPE r [<!ENTITY % p \"<!ENTITY e '"
            + entity
            + "'>\">%p;]><r xmlns='&e;' xml:space='bogus'/>"
        )
        assert parse_xml(xml.encode()).tag == "{" + uri + "}r"


def test_t30b_015_invalid_attribute_unicode_repr():
    """Oracle python-pptx 1.0.2 uses Python repr in invalid attribute errors."""
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b"<r/>")
    for name in ("a\u200bb", "a\x85b", "a\u00a0b", "a\\b"):
        for setter in (
            lambda n: root.set(n, "v"),
            lambda n: root.attrib.__setitem__(n, "v"),
        ):
            try:
                setter(name)
            except ValueError as exc:
                assert str(exc) == "Invalid attribute name " + repr(name)
            else:
                raise AssertionError("invalid attribute name was accepted")


def test_t30b_022_namespace_map_order():
    """Oracle python-pptx 1.0.2 retains mapping order and chooses its first URI match."""
    from rusty_pptx.oxml.xmlchemy import OxmlElement

    uri = "http://schemas.openxmlformats.org/drawingml/2006/main"
    cases = (
        ({None: "urn:b", "a": uri}, f'<a:p xmlns="urn:b" xmlns:a="{uri}"/>\n'),
        ({None: uri, "a": uri}, f'<p xmlns="{uri}" xmlns:a="{uri}"/>\n'),
        ({"a": uri, None: "urn:b"}, f'<a:p xmlns:a="{uri}" xmlns="urn:b"/>\n'),
    )
    for nsmap, expected in cases:
        assert OxmlElement("a:p", nsmap=nsmap).xml == expected


def test_t30b_023_invalid_namespace_uri():
    """Oracle python-pptx 1.0.2 validates URIs before prefixes and accepts empty URIs."""
    from rusty_pptx.oxml.xmlchemy import OxmlElement

    for uri in ("a b", "::", "%zz", "[", "a\u200bb"):
        for prefix in ("p", ":bad"):
            try:
                OxmlElement("a:p", nsmap={prefix: uri})
            except ValueError as exc:
                assert str(exc) == "Invalid namespace URI " + repr(uri)
            else:
                raise AssertionError("invalid URI was accepted")
    assert OxmlElement("a:p", nsmap={"p": ""}).nsmap["p"] == ""


def test_t30b_024_empty_child_zero_step():
    """Oracle python-pptx 1.0.2 checks a zero step after the empty-child fast path."""
    from rusty_pptx.oxml import parse_xml

    empty = parse_xml(b"<r/>")
    assert empty[::0] == []
    del empty[::0]
    try:
        empty[::0] = []
    except AssertionError as exc:
        assert str(exc) == "0"
    else:
        raise AssertionError("empty slice assignment accepted zero step")
    events = []

    class Zero:
        def __index__(self):
            events.append("step")
            return 0

    class Items:
        def __iter__(self):
            events.append("iter")
            return iter(())

    assert empty[slice(Zero(), Zero(), Zero())] == []
    assert events == ["step"]
    events.clear()
    try:
        empty[slice(Zero(), Zero(), Zero())] = Items()
    except AssertionError as exc:
        assert str(exc) == "0"
    else:
        raise AssertionError("empty slice assignment accepted zero step")
    assert events == ["step"]
    full = parse_xml(b"<r><x/></r>")
    try:
        full[::0]
    except ValueError as exc:
        assert str(exc) == "slice step cannot be zero"
    else:
        raise AssertionError("nonempty slice accepted zero step")


def test_t30b_027_processing_instructions_in_entity_string():
    """Oracle python-pptx 1.0.2 skips PI data through the closing question-mark angle."""
    from rusty_pptx.oxml import parse_xml

    for replacement, expected in (
        ("<?pi a>b?>X", "X"),
        ("<?pi a'?>X", "X"),
        ("Y<?pi >?>X", "YX"),
        ("<?pi ?>A<?pi '?>B", "AB"),
    ):
        xml = '<!DOCTYPE a [<!ENTITY e "' + replacement + '">]><a>&e;</a>'
        assert parse_xml(xml.encode()).xpath("string(.)") == expected


def test_t30b_028_xpath_namespace_axis():
    """Oracle python-pptx 1.0.2 returns namespace tuples, including inherited ones."""
    from rusty_pptx.oxml import parse_xml

    element = parse_xml(b'<r xmlns="urn:d" xmlns:p="urn:p" a="x"><p:x/></r>')
    expected = [
        ("xml", "http://www.w3.org/XML/1998/namespace"),
        ("p", "urn:p"),
        (None, "urn:d"),
    ]
    assert element.xpath("namespace::*") == expected
    assert element[0].xpath("namespace::*") == expected
    assert element.xpath("count(namespace::*)") == 3.0
    assert element.xpath("namespace::p") == [("p", "urn:p")]
    assert element.xpath("namespace::*[1]") == expected[:1]
    assert element.xpath("namespace::*[last()]") == expected[-1:]
    assert element.xpath("namespace::p/parent::*") == [element]
    assert element.xpath("name(namespace::*[1])") == "xml"
    assert element.xpath("local-name(namespace::*[1])") == "xml"
    assert element.xpath("namespace-uri(namespace::*[1])") == ""
    assert (
        element.xpath("string(namespace::*[1])")
        == "http://www.w3.org/XML/1998/namespace"
    )
    assert element.xpath("namespace::p/child::node()") == []
    assert element.xpath("@* | namespace::*") == ["x", *expected]
    assert element.xpath("namespace::* | @*") == [*expected, "x"]
    assert element.xpath("namespace::p | namespace::xml") == [expected[1], expected[0]]


def test_t30b_030_xpath_smart_strings():
    """Oracle python-pptx 1.0.2 preserves XPath string origin and kind."""
    from rusty_pptx.oxml import parse_xml

    element = parse_xml(b'<r a="v">head<x/>tail</r>')
    attribute = element.xpath("@a")[0]
    head, tail = element.xpath("text()")
    scalar = element.xpath("string(.)")
    for item in (attribute, head, tail, scalar):
        assert isinstance(item, str)
        assert type(item).__name__ == "_ElementUnicodeResult"
        assert not hasattr(item, "__dict__")
    assert (
        attribute.is_attribute,
        attribute.is_text,
        attribute.is_tail,
        attribute.attrname,
    ) == (True, False, False, "a")
    assert attribute.getparent() is element
    assert type(attribute).getparent(attribute) is element
    assert (
        head.is_attribute,
        head.is_text,
        head.is_tail,
        head.attrname,
        head.getparent(),
    ) == (False, True, False, None, element)
    assert (
        tail.is_attribute,
        tail.is_text,
        tail.is_tail,
        tail.attrname,
        tail.getparent(),
    ) == (False, False, True, None, element[0])
    assert (
        scalar.is_attribute,
        scalar.is_text,
        scalar.is_tail,
        scalar.attrname,
        scalar.getparent(),
    ) == (False, False, False, None, None)
    assert type(element.xpath("@a", smart_strings=False)[0]) is str
    assert type(element.xpath("string(.)", smart_strings=False)) is str
    import gc

    child = element[0]
    child.set("a", "v")
    held = child.xpath("@a")[0]
    other = parse_xml(b"<s/>")
    other.append(child)
    assert held.getparent() is child
    assert held.getparent().getparent() is other
    del element, child, other
    gc.collect()
    assert held.getparent().tag == "x"
    assert held.getparent().getparent().tag == "s"


def test_t30b_078_registered_element_type():
    """Oracle python-pptx 1.0.2 returns CT_Slide for a registered slide tag."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    element = parse_xml(
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    assert isinstance(element, CT_Slide)


def test_t30b_078_class_registration_survives_module_rebinding(monkeypatch):
    """The parser registers class objects, not their mutable module names."""
    from rusty_pptx.oxml import parse_xml, slide

    original = slide.CT_Slide

    class Replacement(original):
        pass

    monkeypatch.setattr(slide, "CT_Slide", Replacement)
    element = parse_xml(
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    assert type(element) is original


def test_t30b_078_registered_class_constructor():
    """The registered class can itself construct an element, as in python-pptx."""
    from rusty_pptx.oxml.slide import CT_Slide

    element = CT_Slide()
    assert type(element) is CT_Slide
    assert element.tag == "CT_Slide"
    assert element.text is None


def test_t30b_078_constructor_content_and_subclass_hooks():
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    child = parse_xml(b"<child/>")

    class CustomSlide(CT_Slide):
        def _init(self):
            self.observed = (self.tag, self.text, dict(self.attrib), len(self))

    element = CustomSlide("a", child, "b", "c", attrib={"id": "old"}, id="new")
    assert element.observed == ("CustomSlide", None, {"id": "new"}, 0)
    assert element.tag == "CustomSlide"
    assert element.text == "a"
    assert element[0] is child and child.tail == "bc"
    with pytest.raises(TypeError, match="Invalid child type: <class 'int'>"):
        CT_Slide(3)
    with pytest.raises(TypeError, match="can only concatenate str"):
        CT_Slide(b"bad")


def test_t30b_078_constructor_subclass_init():
    from rusty_pptx.oxml.slide import CT_Slide

    class CallingSuper(CT_Slide):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.finished = True

    element = CallingSuper("hello", id="x")
    assert (element.tag, element.text, element.get("id"), element.finished) == (
        "CallingSuper",
        "hello",
        "x",
        True,
    )

    class SkippingSuper(CT_Slide):
        def __init__(self, *args, **kwargs):
            self.received = (args, kwargs)

    element = SkippingSuper("hello", id="x")
    assert element.received == (("hello",), {"id": "x"})
    with pytest.raises(AssertionError, match="invalid Element proxy"):
        _ = element.tag


def test_t30b_078_skip_super_does_not_validate_constructor_input():
    from rusty_pptx.oxml.slide import CT_Slide

    class Skip(CT_Slide):
        def __init__(self, *args, **kwargs):
            self.received = args, kwargs

    element = Skip(4, nsmap=3)
    assert element.received == ((4,), {"nsmap": 3})
    invalid_name = type("bad name", (Skip,), {})()
    assert invalid_name.received == ((), {})


def test_t30b_078_invalid_proxy_reports_actual_object_address():
    from rusty_pptx.oxml.slide import CT_Slide

    class Skip(CT_Slide):
        def __init__(self):
            pass

    element = Skip()
    expected = f"invalid Element proxy at {id(element)}"
    assert element.getparent() is None
    for operation in (
        lambda: element.tag,
        lambda: element.text,
        lambda: len(element),
        lambda: element.get("x"),
        lambda: element.xpath("1"),
    ):
        with pytest.raises(AssertionError) as caught:
            operation()
        assert str(caught.value) == expected


def test_t30b_078_reinitializing_replaces_content():
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    element = CT_Slide("before", parse_xml(b"<child/>"), old="value")
    element.__init__("new", fresh="value")
    assert element.tag == "CT_Slide"
    assert element.text == "new"
    assert len(element) == 0
    assert dict(element.attrib) == {"fresh": "value"}
    element.__init__()
    assert element.text is None and dict(element.attrib) == {}


def test_t30b_078_failed_initializer_keeps_only_live_wrapper():
    import gc
    import weakref

    from rusty_pptx.oxml.slide import CT_Slide

    held = []

    class Fail(CT_Slide):
        def _init(self):
            held.append(self)
            raise LookupError("sentinel")

    with pytest.raises(LookupError, match="sentinel"):
        Fail("later", a="b")
    survivor = held.pop()
    assert survivor.tag == "Fail" and survivor.text is None
    assert dict(survivor.attrib) == {"a": "b"}
    ref = weakref.ref(survivor)
    del survivor
    gc.collect()
    assert ref() is None


def test_t30b_078_invalid_constructor_keeps_proxy_uninitialized():
    from rusty_pptx.oxml.slide import CT_Slide

    held = []

    class Retain(CT_Slide):
        def __init__(self, *args, **kwargs):
            held.append(self)
            super().__init__(*args, **kwargs)

    for kwargs in ({"nsmap": 3}, {"a": 4}):
        held.clear()
        with pytest.raises(TypeError):
            Retain(**kwargs)
        element = held[0]
        with pytest.raises(AssertionError) as caught:
            _ = element.tag
        assert str(caught.value) == f"invalid Element proxy at {id(element)}"


def test_t30b_078_parser_calls_registered_init_once(monkeypatch):
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    calls = []

    def on_init(element):
        assert element.getroottree().getroot() is element
        calls.append((element.tag, len(element)))

    monkeypatch.setattr(CT_Slide, "_init", on_init, raising=False)
    element = parse_xml(
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        b"<p:cSld/></p:sld>"
    )
    assert calls == [(element.tag, 1)]
    assert element.getroottree().getroot() is element
    assert len(calls) == 1


def test_t30b_078_reinitializing_keeps_held_child_parent():
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    element = CT_Slide("before", parse_xml(b"<child/>"), old="v")
    child = element[0]
    element.__init__("new", fresh="v")
    assert len(element) == 0 and element.text == "new"
    assert child.getparent() is element
    assert child not in element


def test_t30b_078_retained_child_traversal_keeps_live_parent_identity():
    """Upstream traversal and XPath return the reinitialized live wrapper."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide("old", parse_xml(b"<child><grandchild/></child>"), old="v")
    child = parent[0]
    grandchild = child[0]
    parent.__init__("new", fresh="v")
    assert list(child.iterancestors()) == [parent]
    assert list(grandchild.iterancestors()) == [child, parent]


def test_t30b_078_retained_child_xpath_keeps_live_parent_identity():
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<child/>"))
    child = parent[0]
    parent.__init__("new", fresh="v")
    assert child.xpath("..")[0] is parent


def test_t30b_078_retained_child_ancestors_follow_adopted_live_parent():
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<child/>"))
    child = parent[0]
    parent.__init__()
    holder = parse_xml(b"<holder/>")
    holder.append(parent)
    assert list(child.iterancestors()) == [parent, holder]
    assert list(child.iterancestors("CT_Slide")) == [parent]


def test_t30b_078_retained_child_root_keeps_live_parent_identity():
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<child/>"))
    child = parent[0]
    parent.__init__("new", fresh="v")
    assert child.getroottree().getroot() is parent


def test_t30b_078_ancestor_iterator_order_filter_and_live_parent():
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b"<root><middle><leaf/></middle></root>")
    middle, leaf = root[0], root[0][0]
    assert list(leaf.iterancestors()) == [middle, root]
    assert list(leaf.iterancestors("root")) == [root]
    assert list(leaf.iterancestors("middle", "root")) == [middle, root]
    iterator = leaf.iterancestors()
    destination = parse_xml(b"<destination/>")
    destination.append(middle)
    assert list(iterator) == [middle, destination]

    root = parse_xml(b"<root><middle><leaf/></middle></root>")
    middle, leaf = root[0], root[0][0]
    iterator = leaf.iterancestors()
    assert next(iterator) is middle
    destination = parse_xml(b"<destination/>")
    destination.append(middle)
    assert list(iterator) == [root]


def test_t30b_078_ancestor_iterator_does_not_retain_start_wrapper():
    import gc
    import weakref

    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    root = parse_xml(b"<root/>")
    leaf = CT_Slide()
    root.append(leaf)
    iterator = leaf.iterancestors()
    ref = weakref.ref(leaf)
    del leaf
    gc.collect()
    assert ref() is None
    assert list(iterator) == [root]


def test_t30b_078_reinitialized_old_children_follow_live_parent_and_moves():
    """Old-tree aliases follow a live parent; adopting a child replaces its parent."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<first/>"))
    first = parent[0]
    parent.__init__(parse_xml(b"<second/>"))
    second = parent[0]
    parent.__init__("current")
    assert first.getparent() is parent and second.getparent() is parent
    assert len(parent) == 0 and parent.text == "current"

    holder = parse_xml(b"<holder/>")
    holder.append(parent)
    assert first.getparent() is parent and second.getparent() is parent
    destination = parse_xml(b"<destination/>")
    destination.append(first)
    assert first.getparent() is destination
    assert second.getparent() is parent


def test_t30b_078_old_tree_alias_does_not_keep_parent_wrapper_alive():
    """The alias is weak and old children remain usable after the parent wrapper dies."""
    import gc
    import weakref

    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.slide import CT_Slide

    parent = CT_Slide(parse_xml(b"<child/>"))
    child = parent[0]
    parent.__init__()
    ref = weakref.ref(parent)
    del parent
    gc.collect()
    assert ref() is None
    assert child.tag == "child"
    assert child.getparent() is not None


def test_t30b_078_constructor_namespace_mapping():
    from rusty_pptx.oxml.slide import CT_Slide

    element = CT_Slide(nsmap={"p": "urn:sample"}, attrib={"{urn:sample}x": "v"})
    assert element.nsmap == {"p": "urn:sample"}
    assert element.get("{urn:sample}x") == "v"


def test_t30b_078_registered_identity_survives_move_and_rewrap():
    """lxml retains a live wrapper on adoption and recreates its registered class later."""
    import gc
    import weakref

    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.chart.series import CT_DPt
    from rusty_pptx.oxml.slide import CT_Slide

    xml = (
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        b'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"><c:dPt/><x/></p:sld>'
    )
    source = parse_xml(xml)
    target = parse_xml(
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    child = source[0]
    assert type(source) is CT_Slide
    assert type(child) is CT_DPt
    assert child is source[0]
    assert not isinstance(source[1], CT_DPt)
    weak = weakref.ref(child)
    target.append(child)
    assert target[0] is child
    assert type(child) is CT_DPt
    del child
    gc.collect()
    assert weak() is None
    assert type(target[0]) is CT_DPt


def test_t30b_099_iterchildren_none_with_tags():
    """Oracle python-pptx 1.0.2 applies later tag filters after None."""
    from rusty_pptx.oxml import parse_xml

    element = parse_xml(b"<a><b/><c/><d/><c/></a>")
    assert [e.tag for e in element.iterchildren(None, "c", "b")] == ["b", "c", "c"]
    assert [e.tag for e in element.iterchildren(None, "c", "b", reversed=True)] == [
        "c",
        "c",
        "b",
    ]


def test_t30b_100_incremental_tag_conversion():
    """Oracle python-pptx 1.0.2 short-circuits search and retains earlier removals."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    ns = nsdecls("a")
    xml = f"<a:p {ns}><a:r/><a:r/></a:p>"
    element = parse_xml(xml)
    assert element.first_child_found_in("a:r", "zz:x") is element[0]
    child = parse_xml(f"<a:br {ns}/>")
    assert element.insert_element_before(child, "a:r", "zz:x") is child
    assert element[0] is child
    element = parse_xml(xml)
    try:
        element.remove_all("a:r", "zz:x")
    except KeyError as exc:
        assert str(exc) == "'zz'"
    else:
        raise AssertionError("unknown namespace accepted")
    assert len(element) == 0


def test_t30b_101_none_in_insertions():
    """Oracle python-pptx 1.0.2 reports separate errors and retains prior mutations."""
    from rusty_pptx.oxml import parse_xml

    for operation, error in (("extend", TypeError), ("slice", AssertionError)):
        root = parse_xml(b"<r/>")
        child = parse_xml(b"<x/>")
        try:
            if operation == "extend":
                root.extend([child, None])
            else:
                root[0:0] = [child, None]
        except error as exc:
            assert str(exc) == "Node must not be None"
        else:
            raise AssertionError("None was accepted")
        assert len(root) == 1 and root[0] is child
    root = parse_xml(b"<r><a/><b/><c/><d/></r>")
    child = parse_xml(b"<x/>")
    try:
        root[::2] = [child, None]
    except AssertionError as exc:
        assert str(exc) == "Node must not be None"
    else:
        raise AssertionError("None was accepted")
    assert [e.tag for e in root] == ["x", "b", "d"]
    root = parse_xml(b"<r><a/><b/></r>")
    try:
        root[::2] = [None, None]
    except ValueError as exc:
        assert "extended slice of size 1" in str(exc)
    else:
        raise AssertionError("invalid extended slice length was accepted")
    assert [e.tag for e in root] == ["a", "b"]
    root = parse_xml(b"<r><old/></r>")
    child = parse_xml(b"<x/>")

    def interrupted():
        yield child
        raise RuntimeError("bad")

    try:
        root[:] = interrupted()
    except RuntimeError as exc:
        assert str(exc) == "bad"
    else:
        raise AssertionError("iteration error was suppressed")
    assert [e.tag for e in root] == ["old"] and child.getparent() is None


def test_t30b_102_unicode_declaration_scanning():
    """Oracle python-pptx 1.0.2 recognizes encoding declarations after earlier tokens."""
    from rusty_pptx.oxml import parse_xml

    try:
        parse_xml('<?xml encoding="UTF-8"?><a/>')
    except SyntaxError as exc:
        assert "Malformed declaration expecting version" in str(exc)
    else:
        raise AssertionError("malformed declaration was accepted")
    for xml in (
        '<?xml version="1.0" xencoding="x" encoding="UTF-8"?><a/>',
        '<?xml version="1.0" encoding="UTF-8\' ?><a/>',
        '<?xml version="1.0" encoding = "UTF-8"?><a/>',
    ):
        try:
            parse_xml(xml)
        except ValueError as exc:
            assert "Unicode strings with encoding declaration are not supported" in str(
                exc
            )
        else:
            raise AssertionError("encoding declaration was accepted")
    assert parse_xml('<?xml version="1.0"?><a/>').tag == "a"


def test_t30b_103_generated_insert_keyword():
    """Oracle python-pptx 1.0.2 accepts child as a keyword and rejects duplicates."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    ns = nsdecls("a")
    parent = parse_xml(f"<a:p {ns}/>")
    child = parse_xml(f"<a:r {ns}/>")
    assert parent._insert_r(child=child) is child
    try:
        parent._insert_r(child, child=child)
    except TypeError as exc:
        assert "got multiple values for argument 'child'" in str(exc)
    else:
        raise AssertionError("duplicate child accepted")


def test_t30b_104_xpath_argument_binding_and_smart_strings():
    """Oracle python-pptx 1.0.2 accepts namespaces only by keyword and honors smart_strings."""
    from rusty_pptx.oxml import parse_xml

    element = parse_xml(b'<r a="v"/>')
    try:
        element.xpath("@a", {})
    except TypeError as exc:
        assert "takes exactly 1 positional argument (2 given)" in str(exc)
    else:
        raise AssertionError("positional namespaces accepted")
    try:
        element.xpath("@a", _path="@a")
    except TypeError as exc:
        assert str(exc) == "xpath() got multiple values for keyword argument '_path'"
    else:
        raise AssertionError("duplicate path accepted")
    assert element.xpath(_path="count(@a)") == 1.0
    assert (
        type(element.xpath("@a", smart_strings=True)[0]).__name__
        == "_ElementUnicodeResult"
    )
    assert type(element.xpath("@a", smart_strings=False)[0]) is str


def test_t30b_105_qname_and_bytes_elementpath():
    """Oracle python-pptx 1.0.2 accepts QName paths and rejects byte paths with re's error."""
    from lxml.etree import QName
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b'<r xmlns:p="urn:a"><p:x/><x/></r>')
    name = QName("urn:a", "x")
    assert root.find(name).tag == "{urn:a}x"
    assert [e.tag for e in root.findall(name)] == ["{urn:a}x"]
    assert [e.tag for e in root.iterfind(name)] == ["{urn:a}x"]
    assert root.findtext(name) == ""
    for method in (root.find, root.findall, root.iterfind, root.findtext):
        try:
            method(b"x")
        except TypeError as exc:
            assert str(exc) == "cannot use a string pattern on a bytes-like object"
        else:
            raise AssertionError("bytes path was accepted")


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_xml_attribute_names_accept_qname_and_bytearray(library):
    from importlib import import_module

    from lxml.etree import QName

    class QualifiedName(QName):
        @property
        def text(self):
            pytest.fail("lxml reads QName's stored text")

    class NameBytes(bytearray):
        def __bytes__(self):
            return b"plain"

    parse = import_module(f"{library}.oxml").parse_xml
    el = parse(b'<r xmlns:a="urn:a" a:val="namespaced" plain="unqualified"/>')
    key = QualifiedName("urn:a", "val")
    assert el.get(key) == "namespaced"
    assert el.attrib[key] == "namespaced"
    assert key in el.attrib
    assert el.get(QName("urn:b", "val"), "missing") == "missing"
    assert el.attrib.get(NameBytes(b"unused")) == "unqualified"
    el.set(key, "updated")
    assert el.get("{urn:a}val") == "updated"
    del el.attrib[key]
    assert el.get("{urn:a}val") is None


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("assign", ["set", "attrib"])
@pytest.mark.parametrize(
    ("source", "uri", "expected", "prefix"),
    [
        ('<r xmlns:a="urn:a"/>', "urn:a", "a:v", "a"),
        ("<r/>", "urn:a", "ns0:v", "ns0"),
        ("<r/>", "http://www.w3.org/XML/1998/namespace", "xml:v", None),
        ("<r/>", "", "v", None),
        ("<r/>", None, "value", None),
    ],
)
def test_xml_attribute_writes_accept_qname_and_bytearray_values(
    library, assign, source, uri, expected, prefix
):
    from importlib import import_module

    from lxml.etree import QName

    el = import_module(f"{library}.oxml").parse_xml(source)
    value = bytearray(b"value") if uri is None else QName(f"{{{uri}}}v" if uri else "v")
    key = QName("urn:a", "k") if prefix == "a" else "k"
    if assign == "set":
        el.set(key, value)
    else:
        el.attrib[key] = value
    assert el.get(key) == expected
    if prefix is not None:
        assert el.nsmap[prefix] == uri


@pytest.mark.parametrize(
    "tag",
    ["p:", "p:bad name", "p:a\xa0", "p:a\x00", "p:\ud800", "p:a\ud800\ud801"],
    ids=["empty", "space", "nonbreaking-space", "nul", "surrogate", "surrogates"],
)
@pytest.mark.parametrize("nsmap", [None, {}, {"0": "urn:bad-prefix"}])
def test_oxml_element_reports_invalid_names_before_namespace_errors(tag, nsmap):
    from pptx.oxml.xmlchemy import OxmlElement as OracleElement
    from rusty_pptx.oxml.xmlchemy import OxmlElement

    with pytest.raises(ValueError) as oracle:
        OracleElement(tag, nsmap)
    with pytest.raises(type(oracle.value)) as candidate:
        OxmlElement(tag, nsmap)
    assert candidate.value.args == oracle.value.args


@pytest.mark.parametrize(
    "nsmap",
    [
        {7: "a b"},
        {7: "urn:ok"},
        {7: None},
        {7: b"a b"},
        {7: bytearray(b"a b")},
        {b"bad name": "urn:ok"},
        {b"bad name": "a b"},
    ],
)
def test_oxml_element_validates_each_namespace_uri_before_its_prefix(nsmap):
    from pptx.oxml.xmlchemy import OxmlElement as upstream
    from rusty_pptx.oxml.xmlchemy import OxmlElement as native

    with pytest.raises((ValueError, TypeError)) as oracle:
        upstream("p:sp", nsmap)
    with pytest.raises(type(oracle.value)) as candidate:
        native("p:sp", nsmap)
    assert candidate.value.args == oracle.value.args


def test_t30b_106_element_attribute_assignment_and_deletion():
    """Oracle permits instance attributes on registered elements but not plain elements."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    plain = parse_xml(b"<r/>")
    try:
        plain.custom = 3
    except AttributeError as exc:
        assert "'lxml.etree._Element' object has no attribute 'custom'" in str(exc)
        if sys.version_info >= (3, 10):
            assert exc.name == "custom" and exc.obj is plain
    else:
        raise AssertionError("plain element accepted an instance attribute")
    with pytest.raises(AttributeError) as exc:
        del plain.custom
    assert "'lxml.etree._Element' object has no attribute 'custom'" in str(exc.value)
    if sys.version_info >= (3, 10):
        assert exc.value.name == "custom" and exc.value.obj is plain
    plain.text = "text"
    assert plain.text == "text"
    registered = parse_xml(f"<a:p {nsdecls('a')}/>")
    registered.custom = 3
    assert registered.custom == 3
    del registered.custom
    assert not hasattr(registered, "custom")
    with pytest.raises(NotImplementedError, match="__del__"):
        del plain.text
    with pytest.raises(AttributeError) as exc:
        del registered.text
    paragraph_type = type("CT_TextParagraph", (), {"text": property()})
    with pytest.raises(AttributeError) as expected:
        del paragraph_type().text
    assert str(exc.value) == str(expected.value)


def test_t30b_106_generated_child_error_retains_target():
    """The error identifies the detached plain child created by the generated adder."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    parent = parse_xml(f"<c:catAx {nsdecls('c')}/>")
    with pytest.raises(AttributeError) as exc:
        parent._add_minorGridlines(custom=1)
    assert "'lxml.etree._Element' object has no attribute 'custom'" in str(exc.value)
    if sys.version_info >= (3, 10):
        assert exc.value.name == "custom"
        assert exc.value.obj.tag.endswith("}minorGridlines")
        assert exc.value.obj.getparent() is None


def test_t30b_108_repr_uses_python_object_address():
    """Oracle python-pptx 1.0.2 prints the Python object's address in element repr."""
    from rusty_pptx.oxml import parse_xml
    from rusty_pptx.oxml.ns import nsdecls

    for xml in (b"<r/>", f"<a:p {nsdecls('a')}/>".encode()):
        element = parse_xml(xml)
        assert hex(id(element)) in repr(element)


def test_t30b_113_failed_descriptor_runs_once():
    """Oracle python-pptx 1.0.2 calls a failing descriptor once and keeps its error."""
    from rusty_pptx.opc.package import OpcPackage

    events = []

    class Package(OpcPackage):
        @property
        def marker(self):
            events.append("getter")
            raise AttributeError("original")

    package = Package("unused")
    try:
        _ = package.marker
    except AttributeError as exc:
        assert str(exc) == "original"
        if sys.version_info >= (3, 10):
            assert exc.name == "marker" and exc.obj is package
    else:
        raise AssertionError("descriptor error was suppressed")
    assert events == ["getter"]
    with pytest.raises(AttributeError) as missing:
        _ = package.absent
    assert str(missing.value) == "'Package' object has no attribute 'absent'"
    if sys.version_info >= (3, 10):
        assert missing.value.name == "absent" and missing.value.obj is package

    class Explicit(OpcPackage):
        @property
        def marker(self):
            events.append("explicit")
            error = AttributeError("descriptor")
            error.name = "inner"
            error.obj = self
            raise error

    explicit = Explicit("unused")
    with pytest.raises(AttributeError) as exc:
        _ = explicit.marker
    assert str(exc.value) == "descriptor"
    assert exc.value.name == "inner" and exc.value.obj is explicit
    assert events == ["getter", "explicit"]

    class WithFallback(Explicit):
        def __getattr__(self, name):
            return "fallback:" + name

    assert WithFallback("unused").marker == "fallback:marker"


def test_t30b_147_missing_attributes_on_comment_and_pi():
    """Oracle python-pptx 1.0.2 names the node kind in missing-attribute errors."""
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b'<!DOCTYPE r [<!ENTITY x "text">]><r><!--x--><?pi y?>&x;</r>')
    for element, kind in zip(root, ("_Comment", "_ProcessingInstruction", "_Entity")):
        try:
            _ = element.rId
        except AttributeError as exc:
            assert str(exc) == f"'lxml.etree.{kind}' object has no attribute 'rId'"
        else:
            raise AssertionError("missing attribute was accepted")


def test_t30b_224_nsdecls_hashes_prefix_before_key_error():
    """The pinned oracle hashes every dict key, including non-string keys."""
    from rusty_pptx.oxml.ns import nsdecls

    for value, kind in (([], "list"), ({}, "dict")):
        with pytest.raises(TypeError, match=f"unhashable type: '{kind}'"):
            nsdecls(value)
    with pytest.raises(KeyError) as exc:
        nsdecls(1)
    assert exc.value.args == (1,)

    class UnhashablePrefix(str):
        __hash__ = None

    with pytest.raises(TypeError, match="unhashable type"):
        nsdecls(UnhashablePrefix("p"))

    class EqualPrefix:
        def __hash__(self):
            return hash("p")

        def __eq__(self, other):
            return other == "p"

        def __str__(self):
            return "custom"

    assert (
        nsdecls(EqualPrefix())
        == 'xmlns:custom="http://schemas.openxmlformats.org/presentationml/2006/main"'
    )


def test_t30b_256_oxml_element_uses_namespace_mapping_protocol():
    """The oracle accepts mappings and asks a nonempty list for items()."""
    from collections import UserDict

    from rusty_pptx.oxml.xmlchemy import OxmlElement

    element = OxmlElement("p:x", nsmap=UserDict({"p": "urn:p"}))
    assert element.nsmap["p"] == "urn:p"
    assert OxmlElement("p:x", nsmap=[]).nsmap == {
        "ns0": "http://schemas.openxmlformats.org/presentationml/2006/main"
    }
    with pytest.raises(TypeError, match="has no len"):
        OxmlElement("p:x", nsmap=3)
    with pytest.raises(AttributeError, match="object has no attribute 'items'"):
        OxmlElement("p:x", nsmap=[("p", "urn:p")])


def test_t30b_332_xml_syntax_error_log():
    """Oracle syntax errors expose the code and a snapshot of per-thread error entries."""
    proc = _run_child(
        """
        from rusty_pptx.oxml import parse_xml
        errors = []
        for data in (b'<r>', b'<r></x>'):
            try:
                parse_xml(data)
            except SyntaxError as exc:
                errors.append(exc)
            else:
                raise AssertionError('malformed XML accepted')
        first, second = errors
        assert first.code == 77 and second.code == 76
        assert len(first.error_log) == 1 and len(second.error_log) == 2
        entry = first.error_log.last_error
        assert (entry.domain, entry.domain_name, entry.type, entry.type_name) == (1, 'PARSER', 77, 'ERR_TAG_NOT_FINISHED')
        assert (entry.level, entry.level_name, entry.line, entry.column, entry.filename) == (3, 'FATAL', 1, 4, '<string>')
        assert entry.message == 'Premature end of data in tag r line 1'
        """
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_332_error_log_snapshots_threads_and_limit():
    """Parser logs retain earlier entries, isolate threads and keep the last 100 entries."""
    proc = _run_child(
        """
        import threading
        from rusty_pptx.oxml import parse_xml

        cases = [
            (b'<r>', 77, 'ERR_TAG_NOT_FINISHED', 4),
            (b'<r></x>', 76, 'ERR_TAG_NAME_MISMATCH', 8),
            (b'<r a="1" a="2"/>', 42, 'ERR_ATTRIBUTE_REDEFINED', 15),
            (b'<r>&bogus;</r>', 26, 'ERR_UNDECLARED_ENTITY', 11),
            (b'<r><', 68, 'ERR_NAME_REQUIRED', 5),
            (b'<r/>junk', 5, 'ERR_DOCUMENT_END', 5),
        ]
        errors = []
        for index, (data, code, kind, column) in enumerate(cases, 1):
            try:
                parse_xml(data)
            except SyntaxError as error:
                errors.append(error)
                entry = error.error_log.last_error
                assert (error.code, error.position, len(error.error_log)) == (code, (1, column), index)
                assert (entry.domain_name, entry.type_name, entry.level_name) == ('PARSER', kind, 'FATAL')
                assert (entry.line, entry.column, entry.filename) == (1, column, '<string>')
            else:
                raise AssertionError(f'accepted {data!r}')
        assert len(errors[0].error_log) == 1
        parse_xml(b'<r/>')
        assert len(errors[-1].error_log) == 6
        observed = []
        def other_thread():
            try:
                parse_xml(b'<t>')
            except SyntaxError as error:
                observed.append((error.code, len(error.error_log), error.error_log.last_error.message))
        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
        assert observed == [(77, 1, 'Premature end of data in tag t line 1')]
        assert len(errors[-1].error_log) == 6
        for i in range(106):
            try:
                parse_xml(f'<e{i}>'.encode())
            except SyntaxError as error:
                last = error
            else:
                raise AssertionError('malformed XML accepted')
        assert len(last.error_log) == 100
        assert last.error_log[0].message == 'Premature end of data in tag e6 line 1'
        assert last.error_log[-1].message == 'Premature end of data in tag e105 line 1'
        assert len(errors[0].error_log) == 1
        """,
        timeout=20.0,
    )
    assert proc.returncode == 0, (
        f"rc={proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )


def test_t30b_441_index_converts_numeric_bounds_like_lxml():
    """The pinned oracle truncates numeric bounds and propagates conversion errors."""
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b"<r><a/><b/></r>")
    child = root[1]

    class IntOnly:
        def __int__(self):
            return 1

    class BadIndex:
        def __index__(self):
            raise LookupError("sentinel")

    assert root.index(child, 1.9) == 1
    assert root.index(child, IntOnly()) == 1
    with pytest.raises(LookupError, match="sentinel"):
        root.index(child, BadIndex())
    with pytest.raises(
        OverflowError, match="Python int too large to convert to C ssize_t"
    ):
        root.index(child, 10**100)
    with pytest.raises(ValueError, match="cannot convert float NaN"):
        root.index(child, float("nan"))


@pytest.mark.parametrize(
    ("bounds", "argument"),
    [
        (("z",), "start"),
        ((0, "z"), "stop"),
        (("z", "z"), "start"),
        ((0, 1), "child"),
        ((1 << 100,), "child"),
    ],
)
def test_xa30_index_converts_bounds_before_validating_child(bounds, argument):
    from pptx.oxml import parse_xml as oracle_parse_xml
    from rusty_pptx.oxml import parse_xml

    with pytest.raises(TypeError) as oracle:
        oracle_parse_xml(b"<r><a/><b/></r>").index(None, *bounds)
    assert str(oracle.value).startswith(f"Argument '{argument}'")
    with pytest.raises(TypeError) as candidate:
        parse_xml(b"<r><a/><b/></r>").index(None, *bounds)
    assert str(candidate.value) == str(oracle.value)


def test_index_checks_stop_and_child_membership_before_narrowing():
    from pptx.oxml import parse_xml as oracle_parse_xml
    from rusty_pptx.oxml import parse_xml

    class Bound:
        def __int__(self):
            raise LookupError("stop conversion")

    for parse in (oracle_parse_xml, parse_xml):
        root = parse(b"<r><a/></r>")
        child = root[0]
        with pytest.raises(TypeError, match="Argument 'stop'"):
            root.index(child, 1 << 100, "z")
        with pytest.raises(LookupError, match="stop conversion"):
            root.index(None, 1 << 100, Bound())
        with pytest.raises(ValueError, match="Element is not a child of this node"):
            root.index(parse(b"<other/>"), 1 << 100)


def test_xa29_registered_initializer_is_bound_once_on_the_instance(monkeypatch):
    from pptx.oxml import parse_xml as oracle_parse_xml
    from rusty_pptx.oxml import parse_xml

    xml = (
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )

    def observe(parse):
        events = []

        class Initializer:
            def __get__(self, instance, owner):
                if instance is None:
                    events.append("class")
                    raise LookupError("class binding")
                events.append("instance")
                return lambda: events.append("initialized")

        cls = type(parse(xml))
        with monkeypatch.context() as patch:
            patch.setattr(cls, "_init", Initializer(), raising=False)
            parse(xml)
        return events

    oracle = observe(oracle_parse_xml)
    assert oracle == ["instance", "initialized"]
    assert observe(parse_xml) == oracle


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("parse", [True, False], ids=["parser", "constructor"])
def test_registered_initializer_propagates_descriptor_attribute_error(
    parse, library, monkeypatch
):
    from importlib import import_module

    load = import_module(f"{library}.oxml").parse_xml
    xml = (
        b'<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
    )
    events = []

    class Initializer:
        def __get__(self, instance, owner):
            assert instance is not None
            events.append("instance")
            raise AttributeError("initializer binding failed")

    cls = type(load(xml))
    if parse:
        monkeypatch.setattr(cls, "_init", Initializer(), raising=False)
        with pytest.raises(AttributeError, match="initializer binding failed"):
            load(xml)
    else:

        class Custom(cls):
            _init = Initializer()

        with pytest.raises(AttributeError, match="initializer binding failed"):
            Custom()
    assert events == ["instance"]


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_direct_registered_constructor_calls_bound_initializer_once(library):
    from importlib import import_module

    base = import_module(f"{library}.oxml.slide").CT_Slide
    events = []

    class Initializer:
        def __get__(self, instance, owner):
            assert instance is not None
            events.append(("bind", instance))
            return lambda: events.append(("call", instance))

    class Custom(base):
        _init = Initializer()

    element = Custom()
    assert events == [("bind", element), ("call", element)]


@pytest.mark.parametrize(
    ("source_xml", "target_xml", "expected"),
    [
        (
            '<source xmlns:a="src"><a:move/></source>',
            '<target xmlns:a="dst"><old/>discarded</target>',
            ("{src}move", "ns0", "ns1"),
        ),
        (
            '<source xmlns="same"><move/></source>',
            '<target xmlns="same"><old/>discarded</target>',
            ("{same}move", None, "ns1"),
        ),
    ],
    ids=["prefix-conflict", "shared-default"],
)
def test_cross_arena_item_assignment_uses_destination_namespaces(
    source_xml, target_xml, expected
):
    from pptx.oxml import parse_xml as oracle_parse_xml
    from rusty_pptx.oxml import parse_xml

    def observe(parse):
        source, target = parse(source_xml), parse(target_xml)
        incoming, removed = source[0], target[0]
        target[0] = incoming
        assert target[0] is incoming and len(source) == 0
        assert removed.getparent() is None and removed.tail is None
        target.set("{later}value", "1")
        generated = next(p for p, uri in target.nsmap.items() if uri == "later")
        return incoming.tag, incoming.prefix, generated

    assert observe(oracle_parse_xml) == expected
    assert observe(parse_xml) == expected


@pytest.mark.parametrize(
    ("root_xml", "class_name"),
    [
        (
            b'<dc:title xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title></dc:title>',
            "lxml.etree._Element",
        ),
        (
            b'<a:p xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>',
            "CT_TextParagraph",
        ),
    ],
)
def test_t30b_201_core_properties_wrong_root_uses_actual_members(root_xml, class_name):
    """A mismatched core-properties root raises for each upstream hand member."""
    import io
    import zipfile

    from rusty_pptx import Presentation

    original = io.BytesIO()
    Presentation().save(original)
    original.seek(0)
    changed = io.BytesIO()
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(changed, "w") as target:
        for entry in source.infolist():
            data = source.read(entry.filename)
            if entry.filename == "docProps/core.xml":
                data = root_xml
            target.writestr(entry, data)
    changed.seek(0)
    properties = Presentation(changed).core_properties
    for name, member in (
        ("title", "title_text"),
        ("revision", "revision_number"),
        ("modified", "modified_datetime"),
    ):
        with pytest.raises(AttributeError) as exc:
            getattr(properties, name)
        assert str(exc.value) == f"'{class_name}' object has no attribute '{member}'"
    if class_name == "lxml.etree._Element":
        with pytest.raises(AttributeError, match="title_text"):
            properties.title = "x"
    else:
        properties.title = "x"
        assert properties.title == "x"


@pytest.mark.parametrize("field", ["text", "tail"])
@pytest.mark.parametrize(
    ("bad", "error"),
    [("\ud800", UnicodeEncodeError), (b"\xff", ValueError), (5, TypeError)],
)
def test_t30b_xml_core_failed_text_assignment_clears_the_old_text(field, bad, error):
    """lxml removes the old text node before it converts the new value (probed on 6.1.3:
    the three failures below leave `text` and `tail` at None); found by the state machine."""
    from rusty_pptx.oxml import parse_xml

    root = parse_xml(b"<r><a>old<b/>tail</a></r>")
    holder = root[0] if field == "text" else root[0][0]
    with pytest.raises(error):
        setattr(holder, field, bad)
    assert getattr(holder, field) is None


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
def test_generated_chart_adder_rejects_read_only_assignment_before_insert(library):
    from importlib import import_module

    parse = import_module(f"{library}.oxml").parse_xml
    chart = parse(
        '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"/>'
    )
    if sys.version_info >= (3, 11):
        expected = "property 'defRPr' of 'CT_Legend' object has no setter"
    elif sys.version_info[:2] == (3, 10):
        expected = "can't set attribute 'defRPr'"
    else:
        expected = "can't set attribute"
    with pytest.raises(AttributeError) as error:
        chart._add_legend(defRPr=None)
    assert str(error.value) == expected
    assert chart.legend is None
    legend = chart._add_legend()
    assert len(legend) == 0
    assert legend.defRPr is not None


@pytest.mark.parametrize(
    ("args", "kwargs", "message"),
    [
        ((), {}, "get() takes at least 1 positional argument (0 given)"),
        ((), {"default": 1}, "get() takes at least 1 positional argument (0 given)"),
        ((), {"wrong": 1}, "get() got an unexpected keyword argument 'wrong'"),
        (
            ("key",),
            {"key": "other"},
            "get() got multiple values for keyword argument 'key'",
        ),
        (
            ("key", 1),
            {"default": 2},
            "get() got multiple values for keyword argument 'default'",
        ),
        (
            ("key", 1, 2),
            {"wrong": 1},
            "get() takes at most 2 positional arguments (3 given)",
        ),
        (
            ("key",),
            {"wrong": 1, "key": "other"},
            "get() got an unexpected keyword argument 'wrong'",
        ),
    ],
)
def test_element_get_reports_lxml_argument_errors(args, kwargs, message):
    from inspect import signature

    import pptx
    import rusty_pptx

    for lib in (pptx, rusty_pptx):
        prs = lib.Presentation()
        el = prs.slides.add_slide(prs.slide_layouts[6]).element
        with pytest.raises(TypeError) as caught:
            el.get(*args, **kwargs)
        assert str(caught.value) == message
        assert str(signature(el.get)) == "(key, default=None)"
        assert el.get(key="missing", default=1) == 1
