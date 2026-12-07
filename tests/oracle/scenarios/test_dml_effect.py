"""`pptx.dml.effect`: `ShadowFormat` and the `shadow` property of every shape class."""

import inspect

from tests.oracle.dml_kit import fresh, sp_pr, xml
from tests.oracle.harness import scenario

TRUTH = [
    True,
    False,
    1,
    0,
    "",
    "x",
    [],
    [0],
    None,
    1.5,
    0.0,
    float("nan"),
    object(),
    b"",
]


class Falsy:
    def __bool__(self):
        return False


class Raises:
    def __bool__(self):
        raise RuntimeError("no truth")


@scenario
def scn_shadow_inherit(m, out):
    prs = m.root.Presentation(m.fixture("dml-effect.pptx"))
    shapes = prs.slides[0].shapes
    for idx in (0, 1):
        shadow = shapes[idx].shadow
        m.record(
            f"fixture {idx}",
            [type(shadow).__name__, shadow.inherit, shapes[idx].shadow is shadow],
        )
        m.record(f"fixture {idx} xml", xml(sp_pr(shapes[idx])))
    for idx in (0, 1):
        for n, value in enumerate(TRUTH + [Falsy(), Raises()]):
            deck = m.root.Presentation(m.fixture("dml-effect.pptx"))
            shape = deck.slides[0].shapes[idx]
            label = f"{idx} set {n} {type(value).__name__}"
            m.attempt(label, setattr, shape.shadow, "inherit", value)
            m.attempt(f"{label} get", lambda s=shape: s.shadow.inherit)
            m.record(f"{label} xml", xml(sp_pr(shape)))
    prs2 = m.root.Presentation(m.fixture("dml-effect.pptx"))
    shape = prs2.slides[0].shapes[0]
    shape.shadow.inherit = False
    shape.shadow.inherit = False
    m.record("false twice", xml(sp_pr(shape)))
    shape.shadow.inherit = True
    shape.shadow.inherit = True
    m.record("true twice", xml(sp_pr(shape)))
    prs2.save(f"{out}/shadow.pptx")
    _prs3, _slide, rect = fresh(m)
    effect_list = m.imp("oxml").parse_xml(
        f'<a:effectLst {m.imp("oxml.ns").nsdecls("a")}><a:outerShdw blurRad="50800"/><a:glow rad="1"/></a:effectLst>'
    )
    sp_pr(rect).append(effect_list)
    m.record("explicit", [rect.shadow.inherit, xml(sp_pr(rect))])
    rect.shadow.inherit = True
    m.record("cleared", [rect.shadow.inherit, xml(sp_pr(rect))])
    ShadowFormat = m.imp("dml.effect").ShadowFormat
    m.record("signature", list(inspect.signature(ShadowFormat).parameters))
    m.record(
        "init signature", list(inspect.signature(ShadowFormat.__init__).parameters)
    )
    m.record("mro", [c.__name__ for c in ShadowFormat.__mro__])
    m.attempt("no args", ShadowFormat)
    m.attempt("two args", ShadowFormat, 1, 2)
    m.attempt("keyword", lambda: type(ShadowFormat(spPr=1)).__name__)
    m.attempt("bad keyword", ShadowFormat, sppr=1)
    m.attempt("inherit of int", lambda: ShadowFormat(1).inherit)
    m.attempt("set on int", setattr, ShadowFormat(1), "inherit", True)

    class Holder:
        def __init__(self, lst):
            self.effectLst = lst
            self.calls = []

        def _remove_effectLst(self):
            self.calls.append("remove")

        def get_or_add_effectLst(self):
            self.calls.append("add")

    for n, lst in enumerate((None, 0, "", object())):
        holder = Holder(lst)
        shadow = ShadowFormat(holder)
        m.attempt(f"holder {n}", lambda s=shadow: s.inherit)
        shadow.inherit = True
        shadow.inherit = False
        m.record(f"holder calls {n}", holder.calls)
    m.record("repr", repr(ShadowFormat(1)).split(" at ")[0])
    m.record("members", sorted(vars(ShadowFormat(2))))
    common = m.root.Presentation(m.fixture("shp-common-props.pptx"))
    for idx, shape in enumerate(common.slides[0].shapes):
        label = f"common {idx} {type(shape).__name__}"
        m.attempt(
            label, lambda s=shape: [type(s.shadow).__name__, s.shadow is s.shadow]
        )
        m.attempt(f"{label} inherit", lambda s=shape: s.shadow.inherit)
        m.attempt(f"{label} set", lambda s=shape: setattr(s.shadow, "inherit", False))
        m.record(f"{label} xml", xml(shape.element))
    group = common.slides[0].shapes.add_group_shape()
    m.record(
        "group",
        [
            type(group.shadow).__name__,
            group.shadow.inherit,
            group.shadow is group.shadow,
            xml(group.element),
        ],
    )
    group.shadow.inherit = False
    m.record("group false", [group.shadow.inherit, xml(group.element)])
    group.shadow.inherit = True
    m.record("group true", [group.shadow.inherit, xml(group.element)])
    common.save(f"{out}/shadow-common.pptx")
