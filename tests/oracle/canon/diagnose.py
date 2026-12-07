"""Rename-tolerant package matcher. Diagnostic only: never a parity gate."""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections import Counter, defaultdict

from lxml import etree

from .compare import (
    CONTENT_TYPES,
    PARSED_CONTENT_TYPES,
    XLSX_CT,
    _kind,
    _Package,
    _parse,
    is_rels,
    parse_rels,
    prefixed_value,
    source_partname,
    workbook_facts,
)

R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ROOT = ""


def _sha(*parts: object) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()


class _Graph:
    """Parts as nodes (content up to rIds), relationships as labelled edges."""

    def __init__(self, data: bytes, generated_workbooks: frozenset[str]):
        self.base: dict[str, str] = {ROOT: _sha("package")}
        self.rid_refs: dict[str, list[str]] = {ROOT: []}
        self.edges: dict[str, list[tuple]] = defaultdict(list)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            pkg = _Package(zf, "", [])
        rels_by_source: dict[str, set[str]] = defaultdict(set)
        for name in sorted(pkg.names):
            if not is_rels(name):
                continue
            source = source_partname(name)[1:]
            parsed = parse_rels(name, pkg.read(name) or b"")
            if isinstance(parsed, Exception):
                self.edges[source].append(
                    (None, "malformed rels", "External", _digest(pkg.read(name)))
                )
                continue
            rels, extras = parsed
            for rid, copies in rels.items():
                rels_by_source[source].add(rid)
                for r in copies:
                    target = r.target if r.external else (r.resolved or "")[1:]
                    self.edges[source].append((rid, r.reltype, r.mode, target))
            if extras:
                self.edges[source].append(
                    (None, "rels extras", "External", tuple(sorted(extras)))
                )
        for name in sorted(pkg.names):
            if is_rels(name) or name == CONTENT_TYPES:
                continue
            ct = pkg.content_type(name)
            data_ = pkg.read(name) or b""
            refs: list[str] = []
            generated = name in generated_workbooks
            content = _content(ct, data_, rels_by_source[name], refs, generated)
            self.base[name] = _sha(ct, content)
            self.rid_refs[name] = refs

    def labels(self, prev: dict[str, str]) -> dict[str, str]:
        out = {}
        for node in self.base:
            by_rid: dict[str, list[tuple]] = defaultdict(list)
            for edge in self.edges.get(node, []):
                by_rid[edge[0]].append(self.edge_label(edge, prev))
            refs = tuple(
                tuple(sorted(by_rid.get(rid, []))) for rid in self.rid_refs[node]
            )
            edges = tuple(sorted(lbl for lbls in by_rid.values() for lbl in lbls))
            out[node] = _sha(prev[node], refs, edges)
        return out

    def edge_label(self, edge: tuple, labels: dict[str, str]) -> tuple:
        _, reltype, mode, target = edge
        if mode == "External":
            return (reltype, mode, target)
        return (reltype, mode, labels.get(target, "dangling"))


def _digest(data: bytes | None) -> str:
    return hashlib.sha256(data or b"").hexdigest()


def _content(
    ct: tuple, data: bytes, rids: set[str], refs: list[str], generated: bool
) -> object:
    if set(ct) & PARSED_CONTENT_TYPES:
        tree = _parse(data)
        if not isinstance(tree, Exception):
            info = tree.docinfo
            tokens: list[object] = [
                info.xml_version,
                (info.encoding or "").upper(),
                info.standalone,
            ]
            root = tree.getroot()
            for node in [
                *reversed(list(root.itersiblings(preceding=True))),
                root,
                *root.itersiblings(),
            ]:
                _tokens(node, rids, refs, tokens)
            return tokens
    if XLSX_CT in ct and generated:
        try:
            return repr(workbook_facts(data))
        except Exception:  # noqa: BLE001 - fall back to bytes for unreadable workbooks
            return _digest(data)
    return _digest(data)


def _tokens(
    el: etree._Element, rids: set[str], refs: list[str], out: list[object]
) -> None:
    kind = _kind(el)
    if kind != "element":
        out.append((kind, getattr(el, "target", None), el.text, el.tail))
        return
    attrs = []
    for key, value in sorted(el.attrib.items()):
        if key.startswith(f"{{{R_NS}}}") and value in rids:
            refs.append(value)
            attrs.append((key, "<rel>"))
        else:
            resolved = prefixed_value(el, key, value)
            attrs.append((key, repr(resolved) if resolved is not None else value))
    out.append(("<", el.tag, tuple(attrs), el.text))
    for child in el:
        _tokens(child, rids, refs, out)
    out.append((">", el.tail))


def _classes(labels: dict[str, str]) -> int:
    return len(set(labels.values()))


def diagnose(
    a: bytes, b: bytes, *, generated_workbooks: frozenset[str] = frozenset()
) -> str:
    try:
        ga, gb = _Graph(a, generated_workbooks), _Graph(b, generated_workbooks)
    except zipfile.BadZipFile as exc:
        return f"different graph: package unreadable: {exc}"
    history = [(ga.base, gb.base)]
    for _ in range(max(len(ga.base), len(gb.base)) + 1):
        la, lb = history[-1]
        na, nb = ga.labels(la), gb.labels(lb)
        history.append((na, nb))
        if _classes(na) == _classes(la) and _classes(nb) == _classes(lb):
            break
    la, lb = history[-1]
    if Counter(la.values()) == Counter(lb.values()):
        return "same graph, different names: " + (
            "; ".join(_renames(ga, gb, la, lb)) or "no renames"
        )
    for la, lb in history:
        ca, cb = Counter(la.values()), Counter(lb.values())
        if ca != cb:
            only_a = sorted(_show(n) for n, lbl in la.items() if ca[lbl] > cb[lbl])
            only_b = sorted(_show(n) for n, lbl in lb.items() if cb[lbl] > ca[lbl])
            return (
                f"different graph: unmatched in a: {only_a}; unmatched in b: {only_b}"
            )
    raise AssertionError("label multisets differ only in the final round")


def _show(node: str) -> str:
    return node or "package"


def _renames(
    ga: _Graph, gb: _Graph, la: dict[str, str], lb: dict[str, str]
) -> list[str]:
    by_label_b: dict[str, list[str]] = defaultdict(list)
    for node in sorted(lb):
        by_label_b[lb[node]].append(node)
    pairs = []
    for node in sorted(la):
        pairs.append((node, by_label_b[la[node]].pop(0)))
    out = [f"{x} -> {y}" for x, y in pairs if x != y]
    for x, y in pairs:
        ra, rb = _rids_by_edge(ga, x, la), _rids_by_edge(gb, y, lb)
        for key in sorted(ra, key=repr):
            out.extend(
                f"{_show(x)} {i} -> {j}"
                for i, j in zip(ra[key], rb.get(key, []))
                if i != j
            )
    return out


def _rids_by_edge(
    g: _Graph, node: str, labels: dict[str, str]
) -> dict[tuple, list[str]]:
    grouped: dict[tuple, list[str]] = defaultdict(list)
    for edge in g.edges.get(node, []):
        grouped[g.edge_label(edge, labels)].append(str(edge[0]))
    return {k: sorted(v) for k, v in grouped.items()}
