"""What a select, split or merge output may depend on: every part it keeps is a part of an input,
linked the same way, and what the first input keeps for the chosen slides is still there.

A part is compared by its content with each relationship reference replaced by what it names, so
renumbered rIds and partnames agree and a changed payload or a moved link does not. Slides and
notes slides are compared elsewhere (`fast_slide_ops.slide_records`).
"""

from __future__ import annotations

import hashlib
from xml.etree import ElementTree as ET

R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
RT_SLIDE = RT + "slide"
# What the operations declare they drop or rewrite: thumbnail, view state, the slide inventory
# of app.xml.
OMITTED = (
    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail",
    RT + "viewProps",
    RT + "extended-properties",
)
RT_NOTES_MASTER = RT + "notesMaster"
# Children of the presentation part that FP12 rewrites or declares dropped; the slide order and
# the notes master registration are checked on their own.
REWRITTEN = tuple(
    P + name for name in ("sldIdLst", "notesMasterIdLst", "custShowLst", "extLst")
)
CHAIN = (RT + "slideLayout", RT + "slideMaster", RT + "theme")
NOTES_CHAIN = (RT + "notesSlide", RT + "notesMaster", RT + "theme")

_shapes: dict[tuple[str, str], str] = {}


class Graph:
    def __init__(self, package):
        self.package = package

    def _xml(self, part, references: dict) -> str:
        root = self.package.xml(part)
        if root.tag == P + "presentation":
            for child in list(root):
                if child.tag in REWRITTEN:
                    root.remove(child)
        for node in root.iter():
            for key, value in list(node.attrib.items()):
                if key.startswith(R):
                    node.set(key, references.get(value, ""))
        return ET.canonicalize(
            ET.tostring(root, encoding="unicode"), rewrite_prefixes=True
        )

    def shape(self, part: str) -> str:
        """The part alone, whatever its relationships name."""
        data = self.package.members[part[1:]]
        kind = self.package.ctype(part) or ""
        key = hashlib.sha256(data).hexdigest(), kind
        if key not in _shapes:
            if kind.endswith("xml"):
                data = self._xml(part, {}).encode("utf-8")
            _shapes[key] = f"{kind} {hashlib.sha256(data).hexdigest()}"
        return _shapes[key]

    def record(self, part: str) -> str:
        """The part with the parts it names, one link deep."""
        edges, references = [], {}
        skipped = (RT_SLIDE, *OMITTED)
        if part == self.package.presentation():
            # kept only when retained notes need it, which `dependencies` follows
            skipped += (RT_NOTES_MASTER,)
        for rid, reltype, target, external in self.package.rels(part):
            if reltype in skipped:
                continue
            named = f"{reltype} {target if external else self.shape(target)}"
            edges.append(named)
            references[rid] = named
        if (self.package.ctype(part) or "").endswith("xml"):
            content = self._xml(part, references)
        else:
            content = self.shape(part)
        text = "\n".join([self.package.ctype(part) or "", content, *sorted(edges)])
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def dependencies(self, slides: set[str], needed: bool = False) -> dict[str, str]:
        """{partname: record} of every part the package keeps for `slides`, other than the
        slides, their notes and the presentation part. `needed` leaves out a notes master that
        no notes of those slides name."""
        seen, todo = set(), ["/"]
        presentation = self.package.presentation()
        while todo:
            owner = todo.pop()
            for _, reltype, target, external in self.package.rels(owner):
                if external or reltype in OMITTED or target in seen:
                    continue
                if needed and owner == presentation and reltype == RT_NOTES_MASTER:
                    continue
                if reltype == RT_SLIDE and target not in slides:
                    continue
                seen.add(target)
                todo.append(target)
        own = {presentation}
        return {
            part: self.record(part)
            for part in sorted(seen - own)
            if not (self.package.ctype(part) or "").endswith(
                (".slide+xml", ".notesSlide+xml")
            )
        }

    def chain(self, slide: str) -> list[str | None]:
        """The layout, master and theme behind a slide, and the same behind its notes."""
        out: list[str | None] = []
        for path in (CHAIN, NOTES_CHAIN):
            part = slide
            for reltype in path:
                found = self.package.related(part, reltype) if part else []
                part = found[0] if found else None
                if reltype != RT + "notesSlide":
                    out.append(self.record(part) if part else None)
        return out


def problems(output, sources: list, origins: list[tuple[int, int]]) -> list[str]:
    """`output` and `sources` are `slide_support.Pkg`s; `origins` names, for each output slide
    in order, the input and the position of the slide it came from."""
    out, inputs = Graph(output), [Graph(source) for source in sources]
    slides = output.slides()
    if len(slides) != len(origins):
        return [f"{len(slides)} slides, expected {len(origins)}"]
    listed = [source.slides() for source in sources]
    found = [
        f"slide {at}: dependency chain differs from its source"
        for at, (slide, (source, index)) in enumerate(zip(slides, origins))
        if out.chain(slide) != inputs[source].chain(listed[source][index])
    ]
    held = out.dependencies(set(slides))
    allowed = {
        record
        for graph, every in zip(inputs, listed)
        for record in graph.dependencies(set(every)).values()
    }
    found += [
        f"changed or foreign dependency {part}"
        for part, record in held.items()
        if record not in allowed
    ]
    chosen = {listed[0][index] for source, index in origins if source == 0}
    kept = set(held.values())
    found += [
        f"dropped dependency {part}"
        for part, record in inputs[0].dependencies(chosen, needed=True).items()
        if record not in kept
    ]
    first = inputs[0].package.presentation()
    if out.record(output.presentation()) != inputs[0].record(first):
        found.append("presentation part differs from the first input's")
    return found
