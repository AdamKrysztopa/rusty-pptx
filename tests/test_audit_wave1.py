"""Wave-1 audit fixes (2026-11-22): each case runs one script on python-pptx 1.0.2 and on rusty_pptx in
its own interpreter (a hang is a timeout) and expects the same output."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import pytest

HEAD = """
import gc, importlib, itertools, os, re, resource, sys, threading, time, weakref
def _watch():
    scale = 1 if sys.platform == "darwin" else 1024
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale < 768 * 2**20:
        time.sleep(0.02)
    os._exit(97)
threading.Thread(target=_watch, daemon=True).start()
import @ROOT@ as lib
def mod(name):
    return importlib.import_module(lib.__name__ + name)
"""


def run(root, source, timeout=20):
    program = HEAD.replace("@ROOT@", root) + source
    try:
        done = subprocess.run(
            [sys.executable, "-I", "-c", program],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "TIMEOUT"
    return f"rc={done.returncode}\n{done.stdout}\n--stderr--\n{done.stderr[-600:]}"


def same(source, timeout=20):
    expected = run("pptx", source, timeout)
    assert "TIMEOUT" not in expected and expected.startswith("rc=0"), expected
    assert run("rusty_pptx", source, timeout) == expected


UNPACK_NSPTAG = """
ns = mod(".oxml.ns")
class S(str):
    def split(self, *a):
        return SOURCE
for src in (itertools.repeat("a"), ["a"], 5, ["a", "b", "c"], iter(["a", "b"])):
    S.split = lambda self, *a, src=src: src
    try:
        print(ns.qn(S("a:b")))
    except Exception as e:
        print(type(e).__name__, e)
"""


def test_nsptag_split_is_unpacked_by_cpython():
    same(UNPACK_NSPTAG, timeout=4)


PLACEHOLDER_PIC = """
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[8])
ph = slide.placeholders[1]
pulled = [0]
def endless():
    while pulled[0] < 5000:
        pulled[0] += 1
        yield pulled[0]
for got in (lambda: endless(), lambda: [1, 2], lambda: 5, lambda: (1, 2, 3, 4)):
    pulled[0] = 0
    type(ph)._get_or_add_image = lambda self, f, got=got: got()
    try:
        ph._new_placeholder_pic("x.png")
    except Exception as e:
        print(type(e).__name__, e, pulled[0])
"""


def test_new_placeholder_pic_reads_three_items_at_most():
    same(PLACEHOLDER_PIC, timeout=6)


ADD_SLIDE = """
for shape in ("three", "iter", "one", "int"):
    prs = lib.Presentation()
    real = prs.part.add_slide
    def wrapper(layout, shape=shape, real=real):
        rid, slide = real(layout)
        return {"three": (rid, slide, 3), "iter": iter((rid, slide)), "one": (rid,), "int": 5}[shape]
    prs.part.add_slide = wrapper
    try:
        prs.slides.add_slide(prs.slide_layouts[0])
        print(shape, "added", len(prs.slides))
    except Exception as e:
        print(shape, type(e).__name__, e)
"""


def test_add_slide_unpacks_like_cpython():
    same(ADD_SLIDE)


CYCLIC_CHAIN = """
import io
prs = lib.Presentation()
class W:
    calls = 0
    def write(self, data):
        W.calls += 1
        if W.calls == 1:
            raise ValueError("e1")
        e2, e3 = KeyError("e2"), KeyError("e3")
        e2.__context__, e3.__context__ = e3, e2
        raise e2
    def flush(self):
        pass
try:
    prs.save(W())
except BaseException as e:
    ctx = e.__context__
    print(type(e).__name__, e, repr(ctx), e.__cause__)
"""


def test_exception_chaining_survives_a_cyclic_context():
    same(CYCLIC_CHAIN, timeout=4)


CHAIN_ORDER = """
class W:
    calls = 0
    def write(self, data):
        W.calls += 1
        if W.calls == 1:
            raise ValueError("first")
        inner = KeyError("inner")
        inner.__context__ = RuntimeError("older")
        raise inner
    def flush(self):
        pass
prs = lib.Presentation()
try:
    prs.save(W())
except BaseException as e:
    chain, cur = [], e
    while cur is not None:
        chain.append(repr(cur))
        cur = cur.__context__
    print(chain)
"""


def test_exception_chaining_sets_the_context_where_cpython_does():
    same(CHAIN_ORDER, timeout=10)


GC_CYCLES = """
oxml = mod(".oxml")
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
def collected(build):
    el = oxml.parse_xml('<a:tc ' + A + '><a:txBody><a:bodyPr/><a:p/></a:txBody></a:tc>')
    build(el)
    ref = weakref.ref(el)
    del el
    gc.collect()
    return ref() is None
def attrib(el):
    el.held = el.attrib
def children(el):
    el[0].held = (iter(el), el)
def method(el):
    el.held = el.get_or_add_tcPr
for build in (attrib, children, method):
    print(build.__name__, collected(build))
"""


def test_cycles_through_native_helpers_are_collected():
    same(GC_CYCLES)


INDENT = """
oxml = mod(".oxml")
xmlchemy = mod(".oxml.xmlchemy")
import hashlib
for depth in (29, 30, 31, 32, 40, 100, 25000):
    root = oxml.parse_xml('<a:r xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"/>')
    cur = root
    for _ in range(depth):
        child = xmlchemy.OxmlElement("a:r")
        cur.append(child)
        cur = child
    text = root.xml
    print(depth, len(text), hashlib.md5(text.encode()).hexdigest())
"""


def test_pretty_print_indent_stops_at_sixty_columns():
    same(INDENT, timeout=120)


WALK_PATCH = """
data = mod(".chart.data")
cd = data.CategoryChartData()
top = cd.add_category("a")
top.add_sub_category("x")
cd.add_category("b").add_sub_category("y")
data.Category.depth = property(lambda self: 42)
data.Category.leaf_count = property(lambda self: 77)
print(cd.categories.depth, cd.categories.leaf_count, top.depth, top.leaf_count)
"""


def test_chart_walk_honours_a_patch_made_before_the_first_walk():
    same(WALK_PATCH)


BODY_PR = """
text = mod(".text.text")
oxml = mod(".oxml")
NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
class Frame(text.TextFrame):
    @property
    def _bodyPr(self):
        raise RuntimeError("override")
class Para(text._Paragraph):
    @property
    def _pPr(self):
        raise RuntimeError("override")
body = oxml.parse_xml('<p:txBody ' + NS + '><a:bodyPr/><a:p/></p:txBody>')
frame = Frame(body, None)
def attempt(label, call):
    try:
        print(label, call())
    except Exception as e:
        print(label, type(e).__name__, e)
attempt("auto_size", lambda: frame.auto_size)
attempt("margin_left", lambda: frame.margin_left)
attempt("margin_top", lambda: frame.margin_top)
def set_auto():
    frame.auto_size = None
attempt("set auto_size", set_auto)
def set_margin():
    frame.margin_right = 5
attempt("set margin_right", set_margin)
para = Para(body.xpath("./a:p")[0], None)
attempt("alignment", lambda: para.alignment)
attempt("level", lambda: para.level)
def set_align():
    para.alignment = None
attempt("set alignment", set_align)
def set_level():
    para.level = 2
attempt("set level", set_level)
print(body.xml.count("pPr"))
"""


def test_body_pr_and_p_pr_overrides_are_honoured():
    same(BODY_PR)


CLEAR_TUPLE = """
text = mod(".text.text")
oxml = mod(".oxml")
NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
real = oxml.parse_xml('<p:txBody ' + NS + '><a:bodyPr/><a:p><a:r><a:t>1</a:t></a:r></a:p><a:p/><a:p/></p:txBody>')
class Body:
    def __init__(self, real):
        self.real = real
    @property
    def p_lst(self):
        return tuple(self.real.xpath("./a:p"))
    def remove(self, p):
        self.real.remove(p)
    def __getattr__(self, name):
        return getattr(self.real, name)
frame = text.TextFrame(Body(real), None)
frame.clear()
print(len(real.xpath("./a:p")), repr(frame.text))
"""


def test_clear_accepts_any_sliceable_p_lst():
    same(CLEAR_TUPLE)


SHAPE_EQ = """
from unittest import mock
base = mod(".shapes.base")
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[0])
shape = slide.shapes[0]
fake = mock.Mock(spec=base.BaseShape)
fake._element = shape._element
print(shape == fake, shape != fake, shape == object(), shape != object())
"""


def test_shape_equality_uses_isinstance():
    same(SHAPE_EQ)


REL_KEY = """
prs = lib.Presentation()
rels = prs.part.rels
for key in (10**5000, ("rIdX",), ("a", "b"), "nope", 7):
    try:
        rels[key]
    except Exception as e:
        print(type(e).__name__, str(e)[:80])
"""


def test_missing_relationship_message_is_formatted_by_cpython():
    same(REL_KEY)


LAZY_RELEASE = """
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[0])
tree = mod(".shapes.shapetree")
def probe(close):
    col = tree.SlideShapes(slide.shapes._spTree, slide)
    it = iter(col)
    if close:
        next(it)
        it.close()
    else:
        list(it)
    ref = weakref.ref(col)
    del col
    gc.collect()
    return ref() is None
print(probe(False), probe(True))
"""


def test_finished_iterator_lets_go_of_its_collection():
    same(LAZY_RELEASE)


SLICE_BIG = """
oxml = mod(".oxml")
xmlchemy = mod(".oxml.xmlchemy")
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
def fresh():
    return oxml.parse_xml('<a:p ' + A + '><a:r/><a:br/><a:fld/><a:r/></a:p>')
big = 10**30
for sl in (slice(big, None), slice(-big, None), slice(None, None, big), slice(None, None, -big),
           slice(None, big), slice(big, -big, -1), slice(-big, big, 2)):
    el = fresh()
    print(sl, [c.tag.split("}")[1] for c in el[sl]])
for sl in (slice(big, None), slice(-big, 2), slice(None, None, big)):
    el = fresh()
    try:
        del el[sl]
        print("del", sl, [c.tag.split("}")[1] for c in el])
    except Exception as e:
        print("del", sl, type(e).__name__, e)
    el = fresh()
    try:
        el[sl] = [xmlchemy.OxmlElement("a:t")]
        print("set", sl, [c.tag.split("}")[1] for c in el])
    except Exception as e:
        print("set", sl, type(e).__name__, e)
"""


def test_slice_bounds_beyond_a_word_clamp():
    same(SLICE_BIG)


AUTOFIT_MESSAGE = """
text = mod(".text.text")
oxml = mod(".oxml")
NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
body = oxml.parse_xml('<p:txBody ' + NS + '><a:bodyPr/><a:p/></p:txBody>')
class Shown(str):
    def __format__(self, spec):
        return Fmt("formatted")
class Fmt(str):
    def __str__(self):
        return "from __str__"
frame = text.TextFrame(body, None)
for value in (chr(0xD800) + "x", Shown("v"), 5):
    try:
        frame.auto_size = value
    except Exception as e:
        print(type(e).__name__, ascii(str(e))[-40:])
"""


def test_autofit_error_message_is_built_like_an_f_string():
    same(AUTOFIT_MESSAGE)


DIGIT_READ = """
prs = lib.Presentation()
shape = prs.slides.add_slide(prs.slide_layouts[0]).shapes[0]
shape._element.xpath(".//p:cNvPr")[0].set("id", "1" * 5000)
for limit in (0, 4300, 6000):
    sys.set_int_max_str_digits(limit)
    try:
        print("read", limit, shape.shape_id == int("1" * 5000))
    except Exception as e:
        print("read", limit, type(e).__name__, str(e))
"""


def test_int_reads_use_the_current_digit_limit():
    same(DIGIT_READ)


DIGIT_CREATE = """
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[0])
slide.shapes[0]._element.xpath(".//p:cNvPr")[0].set("id", "1" * 700)
for limit in (640, 0, 4300, 640):
    sys.set_int_max_str_digits(limit)
    try:
        slide.shapes._spTree.add_grpSp()
        print("create", limit, "ok")
    except Exception as e:
        print("create", limit, type(e).__name__, str(e))
"""


def test_int_writes_use_the_current_digit_limit():
    same(DIGIT_CREATE)


SLICE_ORDER = """
oxml = mod(".oxml")
for operation in ("get", "set", "del"):
    for sl in (slice("bad", None, 0), slice(None, "bad", 0), slice(None, None, 0), slice("bad", None, "x")):
        el = oxml.parse_xml(b"<r><a/><b/></r>")
        try:
            if operation == "get":
                el[sl]
            elif operation == "set":
                el[sl] = []
            else:
                del el[sl]
            print(operation, "ok")
        except Exception as e:
            print(operation, repr(sl), type(e).__name__, str(e))
"""


def test_slice_step_is_checked_before_the_bounds():
    same(SLICE_ORDER)


ATTRIB_UPDATE = """
oxml = mod(".oxml")
for pairs in ([["a", "1"], ["b"]], [("a", "1"), ("b",)], [5], [()], [None], [("a", "b", "c")],
              [["a", "1"], ["b", "2"]], ["zv"], [iter(["y", "2"])], [("a", "1"), 7]):
    el = oxml.parse_xml(b"<r/>")
    try:
        el.attrib.update(pairs)
        result = "ok"
    except Exception as e:
        result = type(e).__name__ + ": " + str(e)
    print(re.sub(r"0x[0-9a-f]+", "0x?", repr(pairs))[:40], result, dict(el.attrib))
"""


def test_attrib_update_keeps_completed_items_and_words_errors_like_lxml():
    same(ATTRIB_UPDATE)


ITERTEXT = """
oxml = mod(".oxml")
ns = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
def texts(xml, *args, **kw):
    el = oxml.parse_xml((xml.replace("<a:p ", "<a:p " + ns + " ", 1)).encode())
    try:
        return list(el.itertext(*args, **kw))
    except Exception as e:
        return type(e).__name__
print(texts("<a:p ><a:r><a:t>hi</a:t></a:r><a:br/><a:fld><a:t>3</a:t></a:fld>tail?</a:p>"))
print(texts("<a:p ><a:r><a:t>hi</a:t></a:r>x<!--c-->y<a:br/>z</a:p>", with_tail=False))
print(texts("<a:p ><a:r/><a:r><a:t>b</a:t></a:r></a:p>"))
print(texts("<a:p ><a:r><a:t>hi</a:t></a:r><a:br/></a:p>", "{http://schemas.openxmlformats.org/drawingml/2006/main}r"))
print(texts("<a:p ><a:r><a:t>hi</a:t></a:r>t1<!--c-->t2</a:p>"))
"""


def test_itertext_reads_the_text_member_of_each_class():
    same(ITERTEXT)


NAMESPACES = """
import types
oxml = mod(".oxml")
for namespaces in ([("q", "urn:q")], (("q", "urn:q"),), types.MappingProxyType({"q": "urn:q"}),
                   {"q": "urn:q"}, [["q", "urn:q"]], iter([("q", "urn:q")]), [], None, 5, ["qu"], [("q",)]):
    el = oxml.parse_xml(b'<r xmlns:q="urn:q"><q:c/></r>')
    out = []
    for name, call in (
        ("xpath", lambda: len(el.xpath("q:c", namespaces=namespaces))),
        ("find", lambda: el.find("q:c", namespaces=namespaces) is not None),
        ("findall", lambda: len(el.findall("q:c", namespaces=namespaces))),
    ):
        try:
            out.append(name + "=" + str(call()))
        except Exception as e:
            out.append(name + ":" + type(e).__name__ + ": " + str(e))
    print(type(namespaces).__name__, out)
"""


def test_namespaces_arguments_take_what_lxml_takes():
    same(NAMESPACES)


INSERT_INDEX = """
oxml = mod(".oxml")
class Idx:
    def __index__(self):
        return 1
for index in (1.0, 1.5, "1", None, True, Idx(), 10**30, -(10**30), 2**63, 1e30):
    el = oxml.parse_xml(b"<r><a/><b/></r>")
    try:
        el.insert(index, oxml.parse_xml(b"<c/>"))
        print(repr(index)[:20], "ok", [c.tag for c in el])
    except Exception as e:
        print(repr(index)[:20], type(e).__name__, str(e))
"""


def test_insert_index_converts_like_lxml():
    same(INSERT_INDEX)


KEYWORD = """
auto = mod(".shapes.autoshape")
oxml = mod(".oxml")
geom = oxml.parse_xml(b'<a:prstGeom xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" prst="rect"><a:avLst/></a:prstGeom>')
obj = auto.AdjustmentCollection(geom)
print(obj._initialized_adjustments(prstGeom=geom), obj._initialized_adjustments(geom))
for call in (lambda: obj._initialized_adjustments(), lambda: obj._initialized_adjustments(geom, geom),
             lambda: obj._initialized_adjustments(prst_geom=geom)):
    try:
        call()
    except Exception as e:
        print(type(e).__name__, str(e))
"""


def test_initialized_adjustments_takes_prst_geom_by_keyword():
    same(KEYWORD)


WEAKREF = """
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[0])
for name, make in (("slides", lambda: iter(prs.slides)), ("layouts", lambda: iter(prs.slide_layouts)),
                   ("placeholders", lambda: iter(slide.placeholders)), ("shapes", lambda: iter(slide.shapes))):
    it = make()
    ref = weakref.ref(it)
    print(name, ref() is it)
"""


def test_slide_and_shape_iterators_can_be_weakly_referenced():
    same(WEAKREF)


TEXT_NAMES = """
text = mod(".text.text")
names = "FillFormat MSO_FILL Emu Pt Centipoints Length RT Subshape MSO_AUTO_SIZE MSO_UNDERLINE MSO_VERTICAL_ANCHOR MSO_LANGUAGE_ID".split()
print({n: hasattr(text, n) for n in names})
print(text.Pt(1), text.Emu(5), text.Centipoints(3))
"""


def test_text_module_exports_the_names_upstream_imports():
    same(TEXT_NAMES)


AUTOFIT_RADD = """
text = mod(".text.text")
oxml = mod(".oxml")
NS = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
body = oxml.parse_xml('<p:txBody ' + NS + '><a:bodyPr/><a:p/></p:txBody>')
class Fmt(str):
    def __radd__(self, other):
        return "hijacked"
    def __add__(self, other):
        return "hijacked"
class Shown(str):
    def __format__(self, spec):
        return Fmt("formatted")
try:
    text.TextFrame(body, None).auto_size = Shown("v")
except Exception as e:
    print(type(e).__name__, str(e))
"""


def test_autofit_message_does_not_call_reflected_addition():
    same(AUTOFIT_RADD)


CONTENDED_LIMIT = """
import io, json, random
prs = lib.Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[0])
tree = slide.shapes._spTree
shape = slide.shapes[0]
shape._element.xpath(".//p:cNvPr")[0].set("id", "1" * 700)
tree.set("padding", random.Random(7).randbytes(14 * 2**20).hex())
result = []
done = threading.Event()
def save():
    prs.save(io.BytesIO())
    done.set()
def read():
    try:
        result.append(len(str(shape.shape_id)))
    except Exception as e:
        result.append(type(e).__name__ + ": " + str(e)[:40])
sys.set_int_max_str_digits(640)
saver = threading.Thread(target=save)
saver.start()
time.sleep(0.03)
worker = threading.Thread(target=read)
worker.start()
time.sleep(0.05)
waiting = worker.is_alive() and not done.is_set()
sys.set_int_max_str_digits(0)
worker.join(30)
saver.join(30)
print(json.dumps({"waiting": waiting, "result": result}))
"""


def test_a_call_waiting_for_the_package_lock_converts_with_the_limit_of_that_moment():
    out = run("rusty_pptx", CONTENDED_LIMIT, timeout=90)
    assert out.startswith("rc=0"), out
    assert '"waiting": true' in out, out
    assert '"result": [700]' in out, out


REVISION_CONTENDED = '\nimport io, json, os, random, resource, sys, threading, time\ndef _watch():\n    t0=time.monotonic()\n    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 768*2**20 and time.monotonic()-t0<60:\n        time.sleep(0.02)\n    os._exit(97)\nthreading.Thread(target=_watch, daemon=True).start()\nimport importlib\nlib = importlib.import_module("rusty_pptx")\nsys.set_int_max_str_digits(0)\nprs = lib.Presentation()\ncp = prs.core_properties\ncp.revision = int("1"*700)\nslide = prs.slides.add_slide(prs.slide_layouts[0])\ntree = slide.shapes._spTree\ntree.set("padding", random.Random(7).randbytes(14*2**20).hex())\nresult=[]; done=threading.Event()\ndef save():\n    prs.save(io.BytesIO()); done.set()\ndef read():\n    try:\n        v = cp.revision\n        result.append(len(str(v)) if v else v)\n    except Exception as e:\n        result.append(type(e).__name__+": "+str(e)[:50])\nsys.set_int_max_str_digits(START)\ns=threading.Thread(target=save); s.start(); time.sleep(0.03)\nw=threading.Thread(target=read); w.start(); time.sleep(0.05)\nwaiting = w.is_alive() and not done.is_set()\nsys.set_int_max_str_digits(AFTER)\nw.join(30); s.join(30)\nsys.set_int_max_str_digits(0)\n# what a direct read gives at the final limit, uncontended\nsys.set_int_max_str_digits(AFTER)\ntry:\n    v=cp.revision; direct = len(str(v)) if v else v\nexcept Exception as e:\n    direct = type(e).__name__\nprint(json.dumps({"START":START,"AFTER":AFTER,"waiting":waiting,"contended":result,"uncontended_at_after":direct}))\n'


def contended_revision(start, after):
    source = f"START, AFTER = {start}, {after}\n" + REVISION_CONTENDED
    out = run("rusty_pptx", source, timeout=90)
    assert out.startswith("rc=0"), out
    return json.loads(out.splitlines()[1])


@pytest.mark.parametrize("start, after", [(640, 0), (0, 640), (4300, 640), (640, 4300)])
def test_core_properties_revision_converts_with_the_limit_of_the_moment_it_runs(
    start, after
):
    got = contended_revision(start, after)
    assert got["waiting"], got
    assert got["contended"] == [got["uncontended_at_after"]], got


DIGIT_CASES = '\nimport io, json, os, random, resource, sys, threading, time, importlib\nbudget=@BUDGET@; seed=@SEED@; t0=time.monotonic()\ndef _watch():\n    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 1536*2**20 and time.monotonic()-t0<budget+30:\n        time.sleep(0.02)\n    os._exit(97)\nthreading.Thread(target=_watch, daemon=True).start()\nrng=random.Random(seed)\nlibs={n:importlib.import_module(n) for n in ("pptx","rusty_pptx")}\nBIG="1"*700\ndef build(n):\n    sys.set_int_max_str_digits(0)\n    lib=libs[n]; prs=lib.Presentation()\n    slide=prs.slides.add_slide(prs.slide_layouts[0])\n    shape=slide.shapes[0]\n    shape._element.xpath(".//p:cNvPr")[0].set("id",BIG)\n    prs.core_properties.revision=int(BIG)\n    prs._element.xpath("./p:sldSz")[0].set("cx",BIG)\n    return prs,slide,shape\ndef entries(prs,slide,shape):\n    cp=prs.core_properties; tree=slide.shapes._spTree; shapes=slide.shapes\n    return {"shape_id":lambda: shape.shape_id,"revision":lambda: cp.revision,\n            "slide_width":lambda: prs.slide_width,"add_grpSp":lambda: tree.add_grpSp().get("id") if False else (tree.add_grpSp(), "ok")[1],\n            "next_shape_id":lambda: shapes._next_shape_id}\ndef outcome(f):\n    try:\n        v=f(); return ["ok", len(str(v)) if isinstance(v,int) and v else v]\n    except Exception as e:\n        return ["err",type(e).__name__,str(e)[:60]]\ncand=build("rusty_pptx"); orac=build("pptx")\ncand[1].shapes._spTree.set("padding", random.Random(7).randbytes(12*2**20).hex())\nce=entries(*cand); oe=entries(*orac)\ndirs=[(0,640),(640,0),(4300,640),(640,4300)]\ncount=0; diffs=[]; notwaiting=0\nwhile time.monotonic()-t0<budget:\n    name=rng.choice(list(ce)); s,a=rng.choice(dirs)\n    sys.set_int_max_str_digits(a); expected=outcome(oe[name])\n    sys.set_int_max_str_digits(s)\n    res=[]; done=threading.Event()\n    def save():\n        cand[0].save(io.BytesIO()); done.set()\n    sv=threading.Thread(target=save); sv.start(); time.sleep(0.02)\n    w=threading.Thread(target=lambda: res.append(outcome(ce[name]))); w.start(); time.sleep(0.03)\n    waiting=w.is_alive() and not done.is_set()\n    sys.set_int_max_str_digits(a)\n    w.join(30); sv.join(30)\n    count+=1\n    if not waiting: notwaiting+=1; continue\n    if res[0]!=expected: diffs.append([name,s,a,expected,res[0]])\nsys.set_int_max_str_digits(0)\nprint("SUMMARY",json.dumps({"seed":seed,"cases":count,"not_waiting":notwaiting,"differences":len(diffs),"seconds":round(time.monotonic()-t0,1)}))\nseen=set()\nfor d in diffs:\n    k=(d[0],d[1],d[2])\n    if k in seen: continue\n    seen.add(k); print("DIFF",json.dumps(d))\n'


@pytest.mark.parametrize("seed", [1, 2])
def test_contended_conversions_match_upstream_at_the_limit_of_the_moment(seed):
    source = DIGIT_CASES.replace("@BUDGET@", "10").replace("@SEED@", str(seed))
    out = run("rusty_pptx", source, timeout=120)
    assert out.startswith("rc=0"), out
    summary = json.loads(
        next(l for l in out.splitlines() if l.startswith("SUMMARY"))[8:]
    )
    assert summary["cases"] - summary["not_waiting"] >= 5, out
    assert summary["differences"] == 0, out


INT_TYPE = re.compile(
    r"\b(?:nonzero|atomic)?(?:[ui](?:8|16|32|64|128)|usize|isize)\b", re.IGNORECASE
)
LIMIT_NAME = re.compile(r"\b\w*limit\w*\b", re.IGNORECASE)
DIGITS_NAME = re.compile(r"\b\w*digits\w*\b", re.IGNORECASE)


def balanced_end(text, i):
    """Index just past the bracket group that opens at text[i] (one of ( < [)."""
    depth = 0
    while True:
        c = text[i]
        if c in "(<[":
            depth += 1
        elif c in ")]" or (c == ">" and text[i - 1] != "-"):
            depth -= 1
        i += 1
        if depth == 0:
            return i


def top_level_split(text, separator):
    """Split on `separator` outside any bracket group, ignoring the `>` of `->`."""
    parts, depth, start = [], 0, 0
    for i, c in enumerate(text):
        if c in "(<[":
            depth += 1
        elif c in ")]" or (c == ">" and text[i - 1] != "-"):
            depth -= 1
        elif c == separator and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def names_a_limit(items):
    """True when an item `pattern: type` names a limit, or names digits and has an integer type."""
    for item in items:
        pieces = top_level_split(item, ":")
        pattern, kind = pieces[0], ":".join(pieces[1:])
        if LIMIT_NAME.search(pattern):
            return True
        if DIGITS_NAME.search(pattern) and INT_TYPE.search(kind):
            return True
    return False


def parameter_lists(text):
    """Yield (name, generic text, parameter text) of every `fn` in Rust source."""
    for found in re.finditer(r"\bfn\s+(\w+)", text):
        i = found.end()
        while text[i].isspace():
            i += 1
        generics = ""
        if text[i] == "<":
            end = balanced_end(text, i)
            generics = text[i + 1 : end - 1]
            i = end
        while text[i] != "(":
            i += 1
        end = balanced_end(text, i)
        yield found.group(1), generics, text[i + 1 : end - 1]


def limit_parameters(text):
    return [
        name
        for name, generics, params in parameter_lists(text)
        if names_a_limit(top_level_split(params, ","))
        or names_a_limit(top_level_split(generics, ","))
        or name.endswith("_limited")
    ]


def test_the_limit_scan_sees_parameters_after_a_nested_parenthesis():
    planted = """
    fn planted_a(limit: usize) {}
    fn planted_b(g: impl Fn() -> usize, limit: usize) {}
    fn planted_c(s: &str, max_digits: usize) {}
    fn planted_d<F: Fn() -> usize>(f: F,
        digit_limit: u32) {}
    fn planted_e(s: &str, max_digits: Option<usize>) {}
    fn planted_f(s: &str, max_digits: &usize) {}
    fn planted_g(s: &str, max_digits: NonZeroUsize) {}
    fn planted_h<const LIMIT: usize>(s: &str) {}
    fn planted_i((s, limit): (&str, usize)) {}
    fn planted_j(s: &str, mut limit: usize) {}
    fn planted_k(s: &str, max_digits: NonZeroU32) {}
    fn planted_l(s: &str, max_digits: AtomicUsize) {}
    fn fine(digits: &str, neg: bool) {}
    fn also_fine<F: Fn(&str) -> (usize, bool)>(f: F, text: &str) {}
    """
    assert limit_parameters(planted) == [
        "planted_a",
        "planted_b",
        "planted_c",
        "planted_d",
        "planted_e",
        "planted_f",
        "planted_g",
        "planted_h",
        "planted_i",
        "planted_j",
        "planted_k",
        "planted_l",
    ]


def test_no_conversion_takes_the_digit_limit_as_an_argument():
    root = pathlib.Path(__file__).resolve().parent.parent / "crates"
    core = root / "rusty-pptx-core" / "src"
    offenders = sorted(
        f"{path.relative_to(core)}::{name}"
        for path in core.rglob("*.rs")
        if path.relative_to(core).parts[0] not in {"fonts", "image"}
        for name in limit_parameters(path.read_text())
        if name != "set_int_digit_limit"
    )
    assert offenders == []
    py = root / "rusty-pptx-py" / "src"
    readers = sorted(
        path.name
        for path in py.glob("*.rs")
        if "sync_int_digit_limit(" in path.read_text()
        and path.name not in {"handle.rs", "convert.rs"}
    )
    assert readers == []


PATCHED_GETTER = """
import json, os, resource, sys, threading, time
def _watch():
    t0 = time.monotonic()
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss < 768 * 2**20 and time.monotonic() - t0 < 15:
        time.sleep(0.05)
    print("WATCHDOG", flush=True)
    os._exit(97)
threading.Thread(target=_watch, daemon=True).start()
kind, when, touch = "@KIND@", "@WHEN@", "@TOUCH@"
state = {"prs": None, "other": None, "inside": False, "seen": []}
def inner():
    if state["prs"] is None or state["inside"]:
        return
    state["inside"] = True
    try:
        if touch == "none":
            state["seen"].append("ran")
        elif touch == "thread":
            t = threading.Thread(target=lambda: state["seen"].append(["thread", state["prs"].core_properties.revision]))
            t.start()
            t.join()
        else:
            target = state["prs"] if touch == "same" else state["other"]
            state["seen"].append(["inner", target.core_properties.revision])
    finally:
        state["inside"] = False
class Seq:
    def __getitem__(self, i):
        raise IndexError
    def __len__(self):
        inner()
        return 4300
def pyfunc():
    inner()
    return 4300
f = None
if kind == "pyfunc":
    f = pyfunc
elif kind == "length_hint":
    f = iter(Seq()).__length_hint__
elif kind == "breakpoint":
    sys.breakpointhook = lambda *a, **k: (inner(), 4300)[1]
    f = breakpoint
elif kind == "len":
    f = len
real_sys = sys
def copy_into(m):
    for k, v in real_sys.__dict__.items():
        if k != "get_int_max_str_digits":
            m.__dict__.setdefault(k, v)
    return m
fake = None
if kind == "py-module":
    import types
    fake = copy_into(types.ModuleType("sys"))
    fake.get_int_max_str_digits = pyfunc
elif kind == "subclass-module":
    import types
    class S(types.ModuleType):
        @property
        def get_int_max_str_digits(self):
            inner()
            return pyfunc
    fake = copy_into(S("sys"))
elif kind == "class-swap":
    import types
    class S(types.ModuleType):
        def __getattribute__(self, name):
            if name == "get_int_max_str_digits":
                inner()
                return pyfunc
            return types.ModuleType.__getattribute__(self, name)
    sys.__class__ = S
elif kind == "c-module":
    import ctypes
    class MethodDef(ctypes.Structure):
        _fields_ = [("ml_name", ctypes.c_char_p), ("ml_meth", ctypes.c_void_p),
                    ("ml_flags", ctypes.c_int), ("ml_doc", ctypes.c_char_p)]
    class ModuleDef(ctypes.Structure):
        _fields_ = [("ob_refcnt", ctypes.c_ssize_t), ("ob_type", ctypes.c_void_p),
                    ("m_init", ctypes.c_void_p), ("m_index", ctypes.c_ssize_t), ("m_copy", ctypes.c_void_p),
                    ("m_name", ctypes.c_char_p), ("m_doc", ctypes.c_char_p), ("m_size", ctypes.c_ssize_t),
                    ("m_methods", ctypes.c_void_p), ("m_slots", ctypes.c_void_p),
                    ("m_traverse", ctypes.c_void_p), ("m_clear", ctypes.c_void_p), ("m_free", ctypes.c_void_p)]
    CB = ctypes.CFUNCTYPE(ctypes.py_object, ctypes.c_void_p, ctypes.c_void_p)
    ccb = CB(lambda _self, _args: pyfunc())
    methods = (MethodDef * 2)()
    methods[0] = MethodDef(b"get_int_max_str_digits", ctypes.cast(ccb, ctypes.c_void_p), 0x0004, None)
    mdef = ModuleDef(ob_refcnt=1 << 40, m_name=b"sys", m_size=-1,
                     m_methods=ctypes.cast(methods, ctypes.c_void_p))
    create = ctypes.pythonapi.PyModule_Create2
    create.argtypes = [ctypes.c_void_p, ctypes.c_int]
    create.restype = ctypes.py_object
    fake = copy_into(create(ctypes.byref(mdef), 1013))
if when == "before" and f:
    sys.get_int_max_str_digits = f
if fake is not None:
    sys.modules["sys"] = fake
try:
    import rusty_pptx
except ImportError as e:
    print(json.dumps({"import_error": str(e), "seen": state["seen"]}), flush=True)
    os._exit(0)
finally:
    sys.modules["sys"] = real_sys
if when == "after" and f:
    sys.get_int_max_str_digits = f
prs = rusty_pptx.Presentation()
state["other"] = rusty_pptx.Presentation()
state["prs"] = prs
sys.set_int_max_str_digits(0)
prs.core_properties.revision = int("1" * 700)
reads = []
for limit in (640, 0, 4300):
    sys.set_int_max_str_digits(limit)
    reads.append(prs.core_properties.revision == 0)
print(json.dumps({"reads": reads, "seen": state["seen"]}), flush=True)
os._exit(0)
"""


REPLACED_FUNCTIONS = [
    (kind, when)
    for kind in ("pyfunc", "length_hint", "breakpoint", "len")
    for when in ("before", "after")
]
REPLACED_MODULES = [("py-module", "before"), ("subclass-module", "before")]


def run_patched_getter(kind, when, touch):
    source = (
        PATCHED_GETTER.replace("@KIND@", kind)
        .replace("@WHEN@", when)
        .replace("@TOUCH@", touch)
    )
    try:
        out = subprocess.run(
            [sys.executable, "-I", "-c", source],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("the revision read hung")
    assert out.returncode == 0 and "WATCHDOG" not in out.stdout, (
        out.stdout,
        out.stderr,
    )
    return json.loads(out.stdout)


@pytest.mark.parametrize("touch", ["same", "other", "thread", "none"])
@pytest.mark.parametrize(
    "kind, when",
    REPLACED_FUNCTIONS + [("class-swap", "before")] + REPLACED_MODULES,
)
def test_a_replaced_limit_getter_is_never_called_and_cannot_deadlock(kind, when, touch):
    result = run_patched_getter(kind, when, touch)
    assert result["seen"] == [], result
    if (kind, when) in REPLACED_MODULES:
        assert "sys.modules['sys']" in result["import_error"], result
    else:
        assert result["reads"] == [True, False, False], result


def test_a_forged_c_level_sys_module_is_refused_at_import():
    result = run_patched_getter("c-module", "before", "thread")
    assert result["seen"] == [], result
    assert "sys.modules['sys']" in result["import_error"], result


REPLACED_SYS_IMPORT = """
import sys, types
real = sys
fake = types.ModuleType("sys")
fake.__dict__.update({k: v for k, v in real.__dict__.items() if k != "__name__"})
sys.modules["sys"] = fake
try:
    import @LIB@
    print("imported")
except ImportError as e:
    print("ImportError:", e)
finally:
    real.modules["sys"] = real
"""


def test_div_103_importing_with_a_replaced_sys_module_is_an_import_error():
    def outcome(lib):
        done = subprocess.run(
            [sys.executable, "-I", "-c", REPLACED_SYS_IMPORT.replace("@LIB@", lib)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    assert outcome("pptx") == "imported"
    assert outcome("rusty_pptx").startswith("ImportError: ")
    assert "sys.modules['sys']" in outcome("rusty_pptx")


# A native call to the patched sys._getframe runs while some Python frame of importlib or the
# application is current, so the caller's filename cannot tell it from a call the standard library
# makes (functools and typing call sys._getframe(1) from Python on 3.9). Python code that calls
# sys._getframe names it, so a caller whose code does not is a native one.
SPY = """
def frame_spy(*args):
    caller = original(1)
    if os.sep + "rusty_pptx" + os.sep in caller.f_code.co_filename or (
        "_getframe" not in caller.f_code.co_names
    ):
        calls.append("_getframe")
    return original(*args)
"""

SYS_SHAPES = """
import json, os, sys, threading, time, types
def _watch():
    time.sleep(20)
    print("WATCHDOG", flush=True)
    os._exit(97)
threading.Thread(target=_watch, daemon=True).start()
import zipfile
kind = "@KIND@"
NAME = "_rusty_pptx_sys_check"
real = sys
original = real._getframe
calls = []
@SPY@
def copy_into(m):
    for k, v in real.__dict__.items():
        if k != "__name__":
            m.__dict__.setdefault(k, v)
    return m
replacement = None
if kind == "collide":
    fake = copy_into(types.ModuleType("sys"))
    fake.get_int_max_str_digits = lambda: 4300
    busy = []
    class K:
        def __hash__(self):
            return hash(NAME)
        def __eq__(self, other):
            if not busy and NAME in real.__dict__:
                busy.append(1)
                fake.__dict__[NAME] = real.__dict__[NAME]
            return False
    fake.__dict__[K()] = None
    replacement = fake
elif kind == "spy-module":
    fake = copy_into(types.ModuleType("sys"))
    fake._getframe = frame_spy
    replacement = fake
elif kind == "object":
    replacement = object()
elif kind == "int":
    replacement = 42
elif kind == "spy-attribute":
    real._getframe = frame_spy
elif kind != "plain":
    raise SystemExit(kind)
if replacement is not None:
    sys.modules["sys"] = replacement
outcome = None
try:
    import rusty_pptx
    outcome = "imported"
except ImportError as e:
    outcome = "ImportError: " + str(e)
finally:
    sys.modules["sys"] = real
result = {"outcome": outcome, "calls": calls, "leftover": hasattr(real, NAME)}
if outcome != "imported":
    import rusty_pptx
    result["retry"] = rusty_pptx.Presentation().core_properties.revision
print(json.dumps(result), flush=True)
os._exit(0)
"""


def run_sys_shape(kind):
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            SYS_SHAPES.replace("@KIND@", kind).replace("@SPY@", SPY),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0 and "WATCHDOG" not in done.stdout, (
        done.stdout,
        done.stderr,
    )
    return json.loads(done.stdout)


def test_a_hash_colliding_key_cannot_pass_a_plain_module_as_sys():
    result = run_sys_shape("collide")
    assert result["outcome"].startswith("ImportError: "), result
    assert "sys.modules['sys']" in result["outcome"], result
    assert result["retry"] == 1, result


@pytest.mark.parametrize("kind", ["object", "int"])
def test_a_non_module_in_sys_modules_is_an_import_error_not_a_crash(kind):
    result = run_sys_shape(kind)
    assert "sys.modules['sys']" in result["outcome"], result


def test_the_frame_function_is_bound_from_the_verified_sys_only():
    refused = run_sys_shape("spy-module")
    assert refused["outcome"].startswith("ImportError: "), refused
    assert refused["calls"] == [], refused
    patched = run_sys_shape("spy-attribute")
    assert patched["outcome"] == "imported", patched
    assert patched["calls"] == [], patched


SPY_CONTROL = """
import ctypes, os, sys
original = sys._getframe
calls = []
@SPY@
call = ctypes.pythonapi.PyObject_CallObject
call.argtypes = [ctypes.py_object, ctypes.py_object]
call.restype = ctypes.py_object
def from_c():
    call(frame_spy, ())
def from_python():
    return sys._getframe(0)
sys._getframe = frame_spy
try:
    from_python()
    python_calls = len(calls)
    from_c()
finally:
    sys._getframe = original
print(python_calls, len(calls))
"""


def test_the_frame_spy_sees_native_calls_and_ignores_python_ones():
    done = subprocess.run(
        [sys.executable, "-I", "-c", SPY_CONTROL.replace("@SPY@", SPY)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["0", "1"], done.stdout


@pytest.mark.parametrize("kind", ["plain", "collide", "object"])
def test_the_sys_sentinel_is_removed_after_every_import(kind):
    result = run_sys_shape(kind)
    assert result["leftover"] is False, result
