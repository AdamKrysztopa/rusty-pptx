"""Strict package comparison: the parity gate between two saved .pptx files."""

from __future__ import annotations

import difflib
import hashlib
import io
import posixpath
import warnings
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from urllib.parse import unquote

from lxml import etree

CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
RELS_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
XLSX_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CONTENT_TYPES = "[Content_Types].xml"

# python-pptx 1.0.2 parses exactly these at open; every other part is opaque bytes.
PARSED_CONTENT_TYPES = frozenset(
    {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
        "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml",
        "application/vnd.openxmlformats-package.core-properties+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml",
        "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml",
        "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
    }
)

PREFIX_LIST_ATTRS = frozenset({f"{{{MC_NS}}}Ignorable", f"{{{MC_NS}}}MustUnderstand"})
QNAME_LIST_ATTRS = frozenset(
    {
        f"{{{MC_NS}}}PreserveAttributes",
        f"{{{MC_NS}}}PreserveElements",
        f"{{{MC_NS}}}ProcessContent",
    }
)
XSI_TYPE = f"{{{XSI_NS}}}type"
MC_CHOICE = f"{{{MC_NS}}}Choice"


@dataclass(frozen=True)
class Diff:
    member: str
    path: str
    what: str

    def __str__(self) -> str:
        return f"{self.member}:{self.path}: {self.what}"

    @property
    def category(self) -> str:
        return self.what.partition(": ")[0]


def compare(
    a: bytes, b: bytes, *, generated_workbooks: frozenset[str] = frozenset()
) -> list[Diff]:
    """Strict diffs between two packages; empty means equal.

    Embedded workbooks are byte-exact unless their member name is listed in
    ``generated_workbooks``, which switches that member to the workbook-fact rule.
    """
    out: list[Diff] = []
    pa, pb = _open(a, "a", out), _open(b, "b", out)
    if pa is None or pb is None:
        return out
    with pa, pb:
        _compare_packages(pa, pb, frozenset(generated_workbooks), out)
    return out


def _open(data: bytes, side: str, out: list[Diff]) -> zipfile.ZipFile | None:
    try:
        return zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        out.append(Diff("<package>", "/", f"package unreadable: {side}: {exc}"))
        return None


class _Package:
    def __init__(self, zf: zipfile.ZipFile, side: str, out: list[Diff]):
        self.copies: dict[str, list[bytes | None]] = defaultdict(list)
        for info in zf.infolist():
            try:
                payload = zf.read(info)
            except Exception as exc:  # noqa: BLE001 - any read failure is a defect
                out.append(
                    Diff(info.filename, "/", f"member unreadable: {side}: {exc}")
                )
                payload = None
            self.copies[info.filename].append(payload)
        self.names = set(self.copies)
        self.lower_names = {n.lower() for n in self.names}
        self.defaults, self.overrides, self.ct_extras = _content_types(
            self.read(CONTENT_TYPES)
        )

    def read(self, name: str) -> bytes | None:
        copies = self.copies.get(name)
        return copies[-1] if copies else None

    def content_type(self, name: str) -> tuple[str, ...]:
        override = self.overrides.get("/" + name.lower())
        if override:
            return tuple(override)
        ext = posixpath.splitext(name)[1][1:].lower()
        return tuple(self.defaults.get(ext, ()))

    def dangling_overrides(self) -> set[str]:
        return {pn for pn in self.overrides if pn[1:] not in self.lower_names}

    def unused_defaults(self) -> set[tuple[str, str]]:
        used = {
            posixpath.splitext(n)[1][1:].lower()
            for n in self.lower_names
            if "/" + n not in self.overrides
        }
        return {
            (ext, ct)
            for ext, cts in self.defaults.items()
            if ext not in used
            for ct in cts
        }


def _content_types(data: bytes | None) -> tuple[dict, dict, list[str]]:
    defaults: dict[str, list[str]] = defaultdict(list)
    overrides: dict[str, list[str]] = defaultdict(list)
    extras: list[str] = []
    tree = _parse(data) if data is not None else None
    if not isinstance(tree, etree._ElementTree):
        return defaults, overrides, [f"unreadable: {tree}"]
    root = tree.getroot()
    if root.tag != f"{{{CT_NS}}}Types" or root.attrib or root.text:
        extras.append(f"root {root.tag} {dict(root.attrib)} {root.text!r}")
    for el in root:
        attrs = dict(el.attrib)
        if el.tag == f"{{{CT_NS}}}Default":
            defaults[attrs.pop("Extension", "").lower()].append(
                attrs.pop("ContentType", None)
            )
        elif el.tag == f"{{{CT_NS}}}Override":
            overrides[attrs.pop("PartName", "").lower()].append(
                attrs.pop("ContentType", None)
            )
        else:
            extras.append(etree.tostring(el, method="c14n").decode())
            continue
        if attrs or len(el) or el.text or el.tail:
            extras.append(etree.tostring(el, method="c14n").decode())
    return defaults, overrides, extras


def _compare_packages(
    za: zipfile.ZipFile,
    zb: zipfile.ZipFile,
    generated_workbooks: frozenset[str],
    out: list[Diff],
) -> None:
    pa, pb = _Package(za, "a", out), _Package(zb, "b", out)
    for name in sorted(pa.names | pb.names):
        if name not in pb.names:
            out.append(Diff(name, "/", "member missing"))
            continue
        if name not in pa.names:
            out.append(Diff(name, "/", "member extra"))
            continue
        ca, cb = pa.copies[name], pb.copies[name]
        if len(ca) != len(cb):
            out.append(
                Diff(name, "/", f"duplicate member: {len(ca)} != {len(cb)} copies")
            )
        if name == CONTENT_TYPES:
            _compare_superseded_copies(name, ca, cb, out)
            continue
        cta, ctb = pa.content_type(name), pb.content_type(name)
        if cta != ctb:
            out.append(
                Diff(
                    name,
                    CONTENT_TYPES,
                    f"content type differs: {_ct(cta)} != {_ct(ctb)}",
                )
            )
        for da, db in zip(ca, cb):
            if da is None or db is None:
                continue
            generated = name in generated_workbooks
            _compare_member(name, cta, da, db, pa, pb, generated, out)
    da, db = pa.dangling_overrides(), pb.dangling_overrides()
    for pn in sorted(da ^ db):
        side = "a" if pn in da else "b"
        out.append(
            Diff(pn[1:], CONTENT_TYPES, f"content type override dangling: {side}")
        )
    ua, ub = pa.unused_defaults(), pb.unused_defaults()
    for ext, ct in sorted(ua ^ ub, key=repr):
        side = "a" if (ext, ct) in ua else "b"
        what = f"content type default unused: {side}: {ext!r} -> {ct!r}"
        out.append(Diff(CONTENT_TYPES, f"/Types/Default[@Extension={ext!r}]", what))
    xa, xb = Counter(pa.ct_extras), Counter(pb.ct_extras)
    for item in sorted((xa - xb).elements()):
        out.append(
            Diff(
                CONTENT_TYPES,
                "/Types",
                f"content types content differs: only in a: {item}",
            )
        )
    for item in sorted((xb - xa).elements()):
        out.append(
            Diff(
                CONTENT_TYPES,
                "/Types",
                f"content types content differs: only in b: {item}",
            )
        )


def _compare_superseded_copies(name: str, ca: list, cb: list, out: list[Diff]) -> None:
    """Content types are read from the last copy; earlier copies must match as bytes."""
    for i, (x, y) in enumerate(zip(ca[:-1], cb[:-1]), start=1):
        if x != y:
            what = f"opaque bytes differ: copy {i}: {_digest(x)} != {_digest(y)}"
            out.append(Diff(name, "/", what))


def _ct(ct: tuple[str, ...]) -> str:
    return repr(ct[0]) if len(ct) == 1 else repr(ct)


def _compare_member(
    name: str,
    ct: tuple[str, ...],
    da: bytes,
    db: bytes,
    pa: _Package,
    pb: _Package,
    generated_workbook: bool,
    out: list[Diff],
) -> None:
    if is_rels(name):
        _compare_rels(name, da, db, pa, pb, out)
    elif da == db:
        return
    elif set(ct) & PARSED_CONTENT_TYPES:
        _compare_xml(name, da, db, out)
    elif XLSX_CT in ct and generated_workbook:
        _compare_workbooks(name, da, db, out)
    else:
        out.append(
            Diff(name, "/", f"opaque bytes differ: {_digest(da)} != {_digest(db)}")
        )


def _digest(data: bytes) -> str:
    return f"{len(data)} bytes sha256:{hashlib.sha256(data).hexdigest()[:12]}"


def is_rels(name: str) -> bool:
    return (
        name.endswith(".rels")
        and posixpath.basename(posixpath.dirname(name)) == "_rels"
    )


def source_partname(rels_name: str) -> str:
    folder = posixpath.dirname(posixpath.dirname(rels_name))
    return posixpath.join("/", folder, posixpath.basename(rels_name)[: -len(".rels")])


def resolve(source: str, target: str) -> str:
    base = posixpath.dirname(source)
    joined = target if target.startswith("/") else posixpath.join(base, target)
    return unquote(posixpath.normpath(joined))


def _parser() -> etree.XMLParser:
    return etree.XMLParser(remove_blank_text=True, resolve_entities=False)


def _parse(data: bytes) -> etree._ElementTree | Exception:
    try:
        return etree.fromstring(data, _parser()).getroottree()
    except (etree.XMLSyntaxError, ValueError) as exc:
        return exc


@dataclass(frozen=True)
class Rel:
    reltype: str | None
    target: str | None
    mode: str
    resolved: str | None

    @property
    def external(self) -> bool:
        return self.mode == "External"


def parse_rels(
    name: str, data: bytes
) -> tuple[dict[str | None, list[Rel]], list[str]] | Exception:
    tree = _parse(data)
    if isinstance(tree, Exception):
        return tree
    source = source_partname(name)
    rels: dict[str | None, list[Rel]] = defaultdict(list)
    extras: list[str] = []
    root = tree.getroot()
    if root.tag != f"{{{RELS_NS}}}Relationships":
        extras.append(f"root {root.tag}")
    extras.extend(f"root @{k}={v!r}" for k, v in sorted(root.attrib.items()))
    if root.text:
        extras.append(f"root text {root.text!r}")
    for el in root:
        if el.tag != f"{{{RELS_NS}}}Relationship":
            extras.append(f"child {etree.tostring(el, method='c14n').decode()}")
            continue
        attrs = dict(el.attrib)
        rid = attrs.pop("Id", None)
        reltype = attrs.pop("Type", None)
        target = attrs.pop("Target", None)
        mode = attrs.pop("TargetMode", "Internal")
        extras.extend(f"{rid} @{k}={v!r}" for k, v in sorted(attrs.items()))
        if len(el) or el.text or el.tail:
            extras.append(f"{rid} content {etree.tostring(el, method='c14n').decode()}")
        external = mode == "External"
        resolved = None if external or target is None else resolve(source, target)
        rels[rid].append(Rel(reltype, target, mode, resolved))
    return rels, extras


def _compare_rels(
    name: str, da: bytes, db: bytes, pa: _Package, pb: _Package, out: list[Diff]
) -> None:
    ra, rb = parse_rels(name, da), parse_rels(name, db)
    if isinstance(ra, Exception) or isinstance(rb, Exception):
        if da != db:
            out.append(Diff(name, "/", f"xml malformed: a: {_err(ra)}; b: {_err(rb)}"))
        return
    (rels_a, extras_a), (rels_b, extras_b) = ra, rb
    for rid in sorted(
        set(rels_a) | set(rels_b), key=lambda r: (r is None, _natural(r or ""))
    ):
        path = f"/Relationships/Relationship[@Id={rid!r}]"
        la, lb = rels_a.get(rid, []), rels_b.get(rid, [])
        if not lb:
            out.append(Diff(name, path, f"rel missing: {_rel(la[0])}"))
            continue
        if not la:
            out.append(Diff(name, path, f"rel extra: {_rel(lb[0])}"))
            continue
        if len(la) != len(lb):
            out.append(
                Diff(name, path, f"duplicate rId: {len(la)} != {len(lb)} copies")
            )
        for x, y in zip(la, lb):
            _compare_rel(name, path, x, y, pa, pb, out)
    missing, extra = (
        Counter(extras_a) - Counter(extras_b),
        Counter(extras_b) - Counter(extras_a),
    )
    for item in sorted(missing.elements()):
        out.append(
            Diff(name, "/Relationships", f"rels content differs: only in a: {item}")
        )
    for item in sorted(extra.elements()):
        out.append(
            Diff(name, "/Relationships", f"rels content differs: only in b: {item}")
        )


def _compare_rel(
    name: str, path: str, x: Rel, y: Rel, pa: _Package, pb: _Package, out: list[Diff]
) -> None:
    if x.reltype != y.reltype:
        out.append(
            Diff(
                name,
                path + "/@Type",
                f"rel type differs: {x.reltype!r} != {y.reltype!r}",
            )
        )
    if x.mode != y.mode:
        out.append(
            Diff(
                name,
                path + "/@TargetMode",
                f"rel mode differs: {x.mode!r} != {y.mode!r}",
            )
        )
        if x.target != y.target:
            out.append(
                Diff(
                    name,
                    path + "/@Target",
                    f"rel target differs: {x.target!r} != {y.target!r}",
                )
            )
        return
    if x.external:
        if x.target != y.target:
            out.append(
                Diff(
                    name,
                    path + "/@Target",
                    f"external URL differs: {x.target!r} != {y.target!r}",
                )
            )
        return
    if x.resolved != y.resolved:
        dangling_b = (
            y.resolved is not None and y.resolved[1:].lower() not in pb.lower_names
        )
        dangling_a = (
            x.resolved is not None and x.resolved[1:].lower() not in pa.lower_names
        )
        what = (
            "rel target dangling"
            if dangling_b and not dangling_a
            else "rel target differs"
        )
        out.append(
            Diff(name, path + "/@Target", f"{what}: {x.resolved!r} != {y.resolved!r}")
        )
    elif x.target != y.target:
        out.append(
            Diff(
                name,
                path + "/@Target",
                f"rel target text differs: {x.target!r} != {y.target!r}",
            )
        )


def _rel(r: Rel) -> str:
    return f"{r.reltype} -> {r.target!r} ({r.mode})"


def _natural(s: str) -> tuple:
    head = s.rstrip("0123456789")
    tail = s[len(head) :]
    return (head, int(tail) if tail else -1, s)


def _err(x: object) -> str:
    return str(x) if isinstance(x, Exception) else "ok"


def _compare_xml(name: str, da: bytes, db: bytes, out: list[Diff]) -> None:
    ta, tb = _parse(da), _parse(db)
    if isinstance(ta, Exception) or isinstance(tb, Exception):
        out.append(Diff(name, "/", f"xml malformed: a: {_err(ta)}; b: {_err(tb)}"))
        return
    ia, ib = ta.docinfo, tb.docinfo
    decl_a = (ia.xml_version, (ia.encoding or "").upper(), ia.standalone)
    decl_b = (ib.xml_version, (ib.encoding or "").upper(), ib.standalone)
    if decl_a != decl_b:
        out.append(
            Diff(name, "/", f"xml declaration differs: {decl_a!r} != {decl_b!r}")
        )
    if ia.doctype != ib.doctype:
        out.append(
            Diff(name, "/", f"doctype differs: {ia.doctype!r} != {ib.doctype!r}")
        )
    elif ia.internalDTD is not None or ib.internalDTD is not None:
        # entity definitions are invisible in the tree, so an internal subset forces bytes
        out.append(
            Diff(name, "/", "doctype differs: internal DTD subset, bytes differ")
        )
        return
    ra, rb = ta.getroot(), tb.getroot()
    prolog_a, prolog_b = _prolog(ra), _prolog(rb)
    if prolog_a != prolog_b:
        out.append(Diff(name, "/", f"prolog differs: {prolog_a!r} != {prolog_b!r}"))
    if ra.tag != rb.tag:
        out.append(Diff(name, "/", f"element name differs: {ra.tag!r} != {rb.tag!r}"))
        return
    _compare_element(name, "/" + _label(ra), ra, rb, out)


def _prolog(root: etree._Element) -> list[tuple]:
    before = [_node_key(n) for n in reversed(list(root.itersiblings(preceding=True)))]
    after = [_node_key(n) for n in root.itersiblings()]
    return [*before, "<root>", *after]


def _node_key(n: etree._Element) -> tuple:
    kind = _kind(n)
    if kind == "element":
        return (kind, n.tag)
    if kind == "pi":
        return (kind, n.target, n.text)
    return (kind, n.text)


def _kind(n: etree._Element) -> str:
    if isinstance(n, etree._Comment):
        return "comment"
    if isinstance(n, etree._ProcessingInstruction):
        return "pi"
    if isinstance(n, etree._Entity):
        return "entity"
    return "element"


def _label(el: etree._Element) -> str:
    kind = _kind(el)
    if kind == "comment":
        return "comment()"
    if kind == "pi":
        return f"processing-instruction({el.target!r})"
    if kind == "entity":
        return f"entity({el.text!r})"
    local = etree.QName(el).localname
    return f"{el.prefix}:{local}" if el.prefix else local


def _attr_label(el: etree._Element, clark: str) -> str:
    q = etree.QName(clark)
    if q.namespace is None:
        return q.localname
    for prefix, uri in el.nsmap.items():
        if uri == q.namespace and prefix:
            return f"{prefix}:{q.localname}"
    return clark


def prefixed_value(el: etree._Element, clark: str, value: str) -> tuple | None:
    """Resolve a prefix-bearing attribute value to namespace URIs, or None if not one.

    An unbound prefix resolves to ``_Unbound``, so it is a diff only when the other
    side resolves differently: upstream itself can drop such a binding.
    """
    nsmap = el.nsmap
    if clark in PREFIX_LIST_ATTRS or (clark == "Requires" and el.tag == MC_CHOICE):
        return tuple(_uri(nsmap, p) for p in value.split())
    if clark in QNAME_LIST_ATTRS:
        return tuple(_qname(nsmap, q, default=False) for q in value.split())
    if clark == XSI_TYPE:
        return (_qname(nsmap, value.strip(), default=True),)
    return None


@dataclass(frozen=True)
class _Unbound:
    prefix: str

    def __repr__(self) -> str:
        return f"unbound {self.prefix!r}"


def _uri(nsmap: dict, prefix: str) -> str | _Unbound:
    uri = nsmap.get(prefix)
    return uri if uri is not None else _Unbound(prefix)


def _qname(nsmap: dict, qname: str, default: bool) -> tuple:
    prefix, sep, local = qname.rpartition(":")
    if not sep:
        return (nsmap.get(None) if default else None, local)
    return (_uri(nsmap, prefix), local)


def _has_unbound(resolved: tuple) -> bool:
    return any(
        isinstance(x, _Unbound) or (isinstance(x, tuple) and _has_unbound(x))
        for x in resolved
    )


def _compare_element(
    name: str, path: str, a: etree._Element, b: etree._Element, out: list[Diff]
) -> None:
    _compare_attrs(name, path, a, b, out)
    if a.text != b.text:
        out.append(
            Diff(name, path + "/text()", f"text differs: {a.text!r} != {b.text!r}")
        )
    _compare_children(name, path, a, b, out)


def _compare_attrs(
    name: str, path: str, a: etree._Element, b: etree._Element, out: list[Diff]
) -> None:
    aa, ab = dict(a.attrib), dict(b.attrib)
    for key in sorted(aa.keys() | ab.keys()):
        if key not in ab:
            out.append(
                Diff(
                    name,
                    f"{path}/@{_attr_label(a, key)}",
                    f"attribute missing: {aa[key]!r}",
                )
            )
            continue
        if key not in aa:
            out.append(
                Diff(
                    name,
                    f"{path}/@{_attr_label(b, key)}",
                    f"attribute extra: {ab[key]!r}",
                )
            )
            continue
        apath = f"{path}/@{_attr_label(a, key)}"
        va, vb = prefixed_value(a, key, aa[key]), prefixed_value(b, key, ab[key])
        if va is None:
            if aa[key] != ab[key]:
                out.append(
                    Diff(name, apath, f"attribute differs: {aa[key]!r} != {ab[key]!r}")
                )
        elif va != vb:
            what = (
                "namespace binding lost"
                if _has_unbound(va + vb)
                else "attribute differs"
            )
            out.append(
                Diff(
                    name,
                    apath,
                    f"{what}: {aa[key]!r} -> {va!r} != {ab[key]!r} -> {vb!r}",
                )
            )


def _signature(n: etree._Element) -> tuple:
    kind = _kind(n)
    if kind == "element":
        return (kind, n.tag)
    if kind == "pi":
        return (kind, n.target)
    if kind == "entity":
        return (kind, n.text)
    return (kind,)


def _child_paths(parent_path: str, children: list) -> list[str]:
    labels = [_label(c) for c in children]
    totals = Counter(labels)
    seen: Counter = Counter()
    paths = []
    for label in labels:
        seen[label] += 1
        suffix = f"[{seen[label]}]" if totals[label] > 1 else ""
        paths.append(f"{parent_path}/{label}{suffix}")
    return paths


def _compare_children(
    name: str, path: str, a: etree._Element, b: etree._Element, out: list[Diff]
) -> None:
    ca, cb = list(a), list(b)
    if not ca and not cb:
        return
    pa, pb = _child_paths(path, ca), _child_paths(path, cb)
    sa, sb = [_signature(c) for c in ca], [_signature(c) for c in cb]
    if sa == sb:
        opcodes = [("equal", 0, len(ca), 0, len(cb))]
    else:
        opcodes = difflib.SequenceMatcher(None, sa, sb, autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in opcodes:
        if op == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                _compare_node(name, pa[i], ca[i], cb[j], out)
            continue
        paired = min(i2 - i1, j2 - j1) if op == "replace" else 0
        for k in range(paired):
            x, y = ca[i1 + k], cb[j1 + k]
            what = (
                "element name differs"
                if _kind(x) == _kind(y) == "element"
                else "node differs"
            )
            out.append(
                Diff(
                    name, pa[i1 + k], f"{what}: {_signature(x)!r} != {_signature(y)!r}"
                )
            )
        for i in range(i1 + paired, i2):
            out.append(Diff(name, pa[i], f"{_kind(ca[i])} missing"))
        for j in range(j1 + paired, j2):
            out.append(Diff(name, pb[j], f"{_kind(cb[j])} extra"))


def _compare_node(
    name: str, path: str, x: etree._Element, y: etree._Element, out: list[Diff]
) -> None:
    kind = _kind(x)
    if kind == "element":
        _compare_element(name, path, x, y, out)
    elif x.text != y.text:
        out.append(
            Diff(
                name,
                path,
                f"{'pi' if kind == 'pi' else kind} differs: {x.text!r} != {y.text!r}",
            )
        )
    if x.tail != y.tail:
        out.append(
            Diff(name, path + "/tail()", f"tail differs: {x.tail!r} != {y.tail!r}")
        )


def workbook_facts(data: bytes) -> dict:
    import openpyxl

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wf = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
        wv = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    facts: dict = {
        "epoch": wf.epoch,
        "sheets": list(wf.sheetnames),
        "defined names": sorted((n, d.attr_text) for n, d in wf.defined_names.items()),
        "sheet": {},
    }
    for ws in wf.worksheets:
        vs = wv[ws.title]
        cells = {}
        for (row, col), cell in sorted(ws._cells.items()):
            cached = vs._cells.get((row, col))
            cells[cell.coordinate] = {
                "type": cached.data_type if cached is not None else None,
                "value": _typed(cached.value) if cached is not None else None,
                "formula": _formula(cell),
                "number format": cell.number_format,
                "hyperlink": _hyperlink(cell),
            }
        facts["sheet"][ws.title] = {
            "visibility": ws.sheet_state,
            "dimensions": ws.calculate_dimension(),
            "column width": {
                k: (d.min, d.max, d.width, d.customWidth, d.hidden)
                for k, d in sorted(ws.column_dimensions.items())
            },
            "row height": {
                k: (d.ht, d.customHeight, d.hidden)
                for k, d in sorted(ws.row_dimensions.items())
            },
            "merged cells": sorted(str(r) for r in ws.merged_cells.ranges),
            "tables": sorted((t.name, t.ref) for t in ws.tables.values()),
            "cells": cells,
        }
    return facts


def _typed(value: object) -> tuple[str, str]:
    return (type(value).__name__, repr(value))


def _formula(cell) -> str | None:
    if cell.data_type != "f":
        return None
    value = cell.value
    text = getattr(value, "text", None)
    if text is not None:
        return f"{type(value).__name__}({getattr(value, 'ref', None)!r}, {text!r})"
    return value if isinstance(value, str) else repr(value)


def _hyperlink(cell) -> tuple | None:
    link = cell.hyperlink
    if link is None:
        return None
    return (link.target, link.location, link.tooltip, link.display)


SHEET_FACTS = (
    "visibility",
    "dimensions",
    "column width",
    "row height",
    "merged cells",
    "tables",
)
CELL_FACTS = ("type", "value", "formula", "number format", "hyperlink")
WORKBOOK_WHAT = {
    "visibility": "workbook sheet visibility differs",
    "dimensions": "workbook dimensions differ",
    "merged cells": "workbook merged cells differ",
    "tables": "workbook tables differ",
    "type": "workbook cell type differs",
    "value": "workbook value differs",
    "formula": "workbook formula differs",
    "number format": "workbook number format differs",
    "hyperlink": "workbook hyperlink differs",
}


def _compare_workbooks(name: str, da: bytes, db: bytes, out: list[Diff]) -> None:
    fa, fb = _try_facts(da), _try_facts(db)
    if isinstance(fa, Exception) or isinstance(fb, Exception):
        out.append(
            Diff(name, "/", f"workbook unreadable: a: {_err(fa)}; b: {_err(fb)}")
        )
        return
    if fa["epoch"] != fb["epoch"]:
        out.append(
            Diff(
                name,
                "/",
                f"workbook date epoch differs: {fa['epoch']} != {fb['epoch']}",
            )
        )
    if fa["sheets"] != fb["sheets"]:
        out.append(
            Diff(
                name,
                "/",
                f"workbook sheet order differs: {fa['sheets']} != {fb['sheets']}",
            )
        )
    if fa["defined names"] != fb["defined names"]:
        out.append(
            Diff(
                name,
                "/",
                f"workbook defined names differ: {fa['defined names']} != {fb['defined names']}",
            )
        )
    for title in fa["sheets"]:
        if title not in fb["sheet"]:
            continue
        sa, sb = fa["sheet"][title], fb["sheet"][title]
        for fact in SHEET_FACTS:
            if fact in ("column width", "row height"):
                _compare_dimension_map(name, title, fact, sa[fact], sb[fact], out)
            elif sa[fact] != sb[fact]:
                out.append(
                    Diff(
                        name,
                        title,
                        f"{WORKBOOK_WHAT[fact]}: {sa[fact]!r} != {sb[fact]!r}",
                    )
                )
        cells_a, cells_b = sa["cells"], sb["cells"]
        for coord in sorted(cells_a.keys() | cells_b.keys()):
            path = f"{title}!{coord}"
            if coord not in cells_b:
                out.append(Diff(name, path, "workbook cell missing"))
                continue
            if coord not in cells_a:
                out.append(Diff(name, path, "workbook cell extra"))
                continue
            for fact in CELL_FACTS:
                xa, xb = cells_a[coord][fact], cells_b[coord][fact]
                if xa != xb:
                    out.append(
                        Diff(name, path, f"{WORKBOOK_WHAT[fact]}: {xa!r} != {xb!r}")
                    )


def _compare_dimension_map(
    name: str, title: str, fact: str, ma: dict, mb: dict, out: list[Diff]
) -> None:
    for key in sorted(ma.keys() | mb.keys(), key=str):
        if ma.get(key) != mb.get(key):
            out.append(
                Diff(
                    name,
                    f"{title}!{key}",
                    f"workbook {fact} differs: {ma.get(key)!r} != {mb.get(key)!r}",
                )
            )


def _try_facts(data: bytes) -> dict | Exception:
    try:
        return workbook_facts(data)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many unrelated types
        return exc
