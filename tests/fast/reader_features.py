"""The requested reader features read with `rusty_pptx.fast` and the standard library alone:

    python tests/fast/reader_features.py facts|labels DECK

prints them as JSON, then fails if anything asked for python-pptx, or if `facts` took more than
one parse. SmartArt text comes through
`read_part`: the nodes of each diagram data part, in the order its `parOf` connections give.
"""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET

ASKED = []


class Watch:
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] == "pptx":
            ASKED.append(name)


sys.meta_path.insert(0, Watch())

from rusty_pptx import fast

PARSES = []


def count_parses(frame, event, arg):
    if event == "c_call" and arg in (fast.parse, fast.parse_many):
        PARSES.append(arg.__name__)


A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
D = "{http://schemas.openxmlformats.org/drawingml/2006/diagram}"


def smartart(data: bytes) -> list[tuple[int, str]]:
    root = ET.fromstring(data)
    points = {p.get("modelId"): p for p in root.findall(f"{D}ptLst/{D}pt")}
    children = {}
    for link in root.findall(f"{D}cxnLst/{D}cxn"):
        if link.get("type", "parOf") == "parOf":
            order = int(link.get("srcOrd", "0"))
            children.setdefault(link.get("srcId"), []).append(
                (order, link.get("destId"))
            )
    top = [i for i, p in points.items() if p.get("type") == "doc"]
    stack = [(i, -1) for i in reversed(top)]
    seen, out = set(), []
    while stack:
        model_id, level = stack.pop()
        if model_id in seen or model_id not in points:
            continue
        seen.add(model_id)
        point = points[model_id]
        if point.get("type", "node") in ("node", "asst"):
            paragraphs = point.findall(f"{D}t/{A}p")
            text = "\n".join(
                "".join(t.text or "" for t in p.iter(f"{A}t")) for p in paragraphs
            )
            out.append((level, text))
        for _, child in sorted(children.get(model_id, ()), reverse=True):
            stack.append((child, level + 1))
    return out


def walk(shapes):
    for shape in shapes:
        yield shape
        yield from walk(shape.shapes)


def facts(path: str) -> dict:
    deck = fast.parse(path)
    slides = {}
    for slide in deck.slides:
        shapes = list(walk(slide.shapes))
        slides[slide.slide_id] = {
            "hidden": slide.hidden,
            "hidden_shapes": [s.shape_id for s in shapes if s.hidden],
            "alt": {
                s.shape_id: [s.alt_text, s.alt_title]
                for s in shapes
                if s.alt_text or s.alt_title
            },
            "chart_titles": [s.chart.title for s in shapes if s.chart],
            "smartart": [
                smartart(fast.read_part(path, rel.target))
                for rel in slide.relationships
                if rel.reltype.endswith("/diagramData")
            ],
        }
    sections = [[s.name, list(s.slide_ids)] for s in deck.sections]
    return {"slides": slides, "sections": sections}


def labels(path: str) -> list:
    return [
        [f.source, f.code, f.source_linked]
        for chart in fast.chart_data(path)
        for f in chart.number_formats
        if f.source.startswith("dLbl")
    ]


if __name__ == "__main__":
    mode, deck = sys.argv[1:]
    sys.setprofile(count_parses)
    found = {"facts": facts, "labels": labels}[mode](deck)
    sys.setprofile(None)
    print(json.dumps(found))
    assert not ASKED and "pptx" not in sys.modules, ASKED
    assert len(PARSES) == (mode == "facts"), PARSES
