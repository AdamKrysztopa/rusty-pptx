"""`pptx.shapes.freeform`: `FreeformBuilder`, its drawing operations, and `build_freeform` on a
slide and on a group."""

# ruff: noqa: B023, PLR0124
# (the lambdas handed to `m.attempt` run inside the loop that makes them)

import fractions
import itertools

from tests.oracle.harness import scenario


def blank(m):
    prs = m.root.Presentation()
    return prs, prs.slides.add_slide(prs.slide_layouts[6])


def geometry(shape):
    return [
        type(shape),
        shape.shape_type,
        shape.name,
        shape.left,
        shape.top,
        shape.width,
        shape.height,
    ]


def ops(builder):
    return [
        (type(o).__name__, getattr(o, "x", None), getattr(o, "y", None))
        for o in builder
    ]


@scenario
def scn_freeform_closed_open_scaled_offset(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    triangle = [(100, 25), (25, 100)]
    for start, scale, close, origin in itertools.product(
        ((0, 0), (25, 25), (25, 10), (-30, 40), (3.5, 4.5)),
        (1.0, 2.0, (2.0, 3.0), 0.5, (1, 1), 914400 / 1000, 0, (0.25, 4)),
        (True, False),
        ((0, 0), (42, 7), (-100, 1000)),
    ):
        label = f"start {start} scale {scale!r} close {close} origin {origin}"
        builder = shapes.build_freeform(start[0], start[1], scale)
        builder.add_line_segments(triangle, close=close)
        shape = builder.convert_to_shape(*origin)
        m.record(label, [geometry(shape), ops(builder), str(shape.element.xml)])
    m.record("count", len(shapes))
    prs.save(f"{out}/freeform-matrix.pptx")
    back = m.root.Presentation(f"{out}/freeform-matrix.pptx")
    m.record(
        "reopened",
        [geometry(s) for s in back.slides[0].shapes][:12],
    )


@scenario
def scn_freeform_contours_and_repeat(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    builder = shapes.build_freeform(10, 20, scale=2.0)
    chained = builder.add_line_segments([(50, 60), (10, 90)]).move_to(200, 200)
    m.record("chained", [chained is builder, ops(builder)])
    builder.add_line_segments([(250, 200), (250, 260)], close=False)
    builder.move_to(-20, -30).add_line_segments([(-50, -30)])
    m.record("ops", ops(builder))
    m.record("offsets", [builder.shape_offset_x, builder.shape_offset_y])
    m.record(
        "privates",
        [
            builder._dx,
            builder._dy,
            builder._width,
            builder._height,
            builder._left,
            builder._top,
            builder._local_to_shape(77, 88),
            [type(v) for v in (builder._dx, builder._left, builder._width)],
        ],
    )
    first = builder.convert_to_shape(100, 100)
    second = builder.convert_to_shape(1000, 2000)
    m.record("first", [geometry(first), str(first.element.xml)])
    m.record("second", [geometry(second), str(second.element.xml)])
    m.record("ids", [s.shape_id for s in shapes])
    builder.add_line_segments([(0, 0)])
    third = builder.convert_to_shape()
    m.record("third", [geometry(third), str(third.element.xml)])
    empty = shapes.build_freeform()
    only_start = empty.convert_to_shape()
    m.record("empty", [len(empty), geometry(only_start), str(only_start.element.xml)])
    moved = shapes.build_freeform(5, 6).move_to(7, 8).convert_to_shape(1, 1)
    m.record("move only", [geometry(moved), str(moved.element.xml)])
    prs.save(f"{out}/freeform-contours.pptx")


@scenario
def scn_freeform_number_types(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    values = {
        "half up": 0.5,
        "one half": 1.5,
        "two half": 2.5,
        "neg half": -0.5,
        "neg one half": -1.5,
        "third": 1 / 3,
        "bool": True,
        "fraction": fractions.Fraction(7, 2),
        "fraction odd": fractions.Fraction(5, 2),
        "big int": 10**30,
        "big float": 1e30,
        "neg big": -(10**30),
        "str": "5",
        "none": None,
        "nan": float("nan"),
        "inf": float("inf"),
        "list": [1],
        "complex": 1j,
        "decimal": __import__("decimal").Decimal("2.5"),
    }
    for label, value in values.items():
        m.attempt(
            f"start {label}",
            lambda: ops(
                shapes.build_freeform(value, value).add_line_segments([(1, 1)])
            ),
        )
        m.attempt(
            f"vertex {label}",
            lambda: ops(
                shapes.build_freeform(0, 0).add_line_segments([(value, value)])
            ),
        )
        m.attempt(
            f"move {label}", lambda: ops(shapes.build_freeform(0, 0).move_to(value, 1))
        )
        m.attempt(
            f"scale {label}",
            lambda: geometry(
                shapes.build_freeform(3, 4, value)
                .add_line_segments([(100, 25), (25, 100)])
                .convert_to_shape(7, 9)
            ),
        )
        m.attempt(
            f"origin {label}",
            lambda: geometry(
                shapes.build_freeform(3, 4)
                .add_line_segments([(100, 25), (25, 100)])
                .convert_to_shape(value, value)
            ),
        )
    m.record("shape count", len(shapes))
    m.record("ids", [s.shape_id for s in shapes])
    for label, scale in {
        "tuple of one": (2.0,),
        "tuple of three": (1, 2, 3),
        "empty tuple": (),
        "list pair": [2.0, 3.0],
        "str pair": "ab",
        "tuple of tuples": ((1, 2), (3, 4)),
        "tuple none": (None, 2.0),
        "bool pair": (True, False),
    }.items():
        m.attempt(
            f"scale shape {label}",
            lambda: geometry(
                shapes.build_freeform(3, 4, scale)
                .add_line_segments([(100, 25), (25, 100)])
                .convert_to_shape()
            ),
        )
    prs.save(f"{out}/freeform-numbers.pptx")


@scenario
def scn_freeform_sequence_protocol(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    freeform = m.imp("shapes.freeform")
    import typing
    from collections import abc

    builder = shapes.build_freeform(10, 20, 3.0)
    m.record(
        "class",
        [
            type(builder),
            type(builder).__mro__,
            type(builder).__module__.split(".", 1)[1],
            isinstance(builder, abc.Sequence),
            isinstance(builder, abc.Sized),
            isinstance(builder, typing.Generic),
            type(builder).__hash__ is object.__hash__,
            type(builder).__eq__ is object.__eq__,
            type(builder).__orig_bases__,
            type(builder).__parameters__,
            hash(builder) == hash(builder),
            builder == builder,
            builder == shapes.build_freeform(10, 20, 3.0),
        ],
    )
    m.record(
        "attributes",
        [
            builder._shapes is shapes,
            builder._start_x,
            builder._start_y,
            type(builder._start_x),
            builder._x_scale,
            builder._y_scale,
            sorted(vars(builder)),
        ],
    )
    m.record("empty", [len(builder), list(builder), bool(builder)])
    m.attempt("empty item", lambda: builder[0])
    builder.add_line_segments([(1, 2), (3, 4), (5, 6)], close=True)
    builder.move_to(7, 8)
    builder.add_line_segments([(9, 10)], close=False)
    m.record("sizes", [len(builder), bool(builder), type(builder._drawing_operations)])
    m.record("iter", ops(builder))
    m.record("list ops", [type(o) for o in builder])
    m.record(
        "getitem", [type(builder[0]), builder[0].x, builder[-1].y, type(builder[2])]
    )
    m.record(
        "slice",
        [
            type(builder[1:3]),
            len(builder[1:3]),
            builder[::-1] == list(reversed(builder)),
        ],
    )
    m.record("slice step", [len(builder[::2]), len(builder[10:])])
    for label, idx in {
        "far": 100,
        "far negative": -100,
        "float": 1.0,
        "str": "a",
        "none": None,
        "bool": True,
        "big": 10**30,
        "tuple": (1,),
    }.items():
        m.attempt(f"getitem {label}", lambda: builder[idx])
    m.record(
        "mixins",
        [
            builder[0] in builder,
            object() in builder,
            builder.index(builder[2]),
            builder.count(builder[2]),
            [type(o) for o in reversed(builder)],
            len(list(iter(builder))),
        ],
    )
    m.attempt("index missing", lambda: builder.index(object()))
    m.attempt("setitem", lambda: builder.__setitem__(0, 1))
    m.attempt("delitem", lambda: builder.__delitem__(0))
    m.attempt("append", lambda: builder.append(1))
    m.attempt("len call", lambda: builder.__len__())
    m.attempt("iter call", lambda: type(builder.__iter__()).__name__)
    m.attempt("getitem call", lambda: type(builder.__getitem__(0)))
    m.record(
        "lazy cell",
        [
            "_drawing_operations" in vars(builder),
            builder._drawing_operations is builder._drawing_operations,
            len(builder._drawing_operations),
        ],
    )
    other = shapes.build_freeform()
    m.record("fresh lazy cell", ["_drawing_operations" in vars(other)])
    len(other)
    m.record("after len", ["_drawing_operations" in vars(other)])
    m.record(
        "descriptors",
        [
            type(freeform.FreeformBuilder.__dict__.get("shape_offset_x")),
            type(freeform.FreeformBuilder.__dict__.get("shape_offset_y")),
            type(freeform.FreeformBuilder.__dict__.get("_drawing_operations")),
            type(freeform.FreeformBuilder.__dict__.get("new")),
            type(freeform._BaseDrawingOperation.__dict__.get("x")),
            type(freeform._BaseDrawingOperation.__dict__.get("y")),
            type(freeform._Close.__dict__.get("new")),
            type(freeform._LineSegment.__dict__.get("new")),
            type(freeform._MoveTo.__dict__.get("new")),
        ],
    )
    m.attempt("offset set", lambda: setattr(builder, "shape_offset_x", 1))
    m.attempt("op x set", lambda: setattr(builder[0], "x", 1))
    m.record("constants", [freeform.CT_DrawingOperation, freeform.DrawingOperation])
    prs.save(f"{out}/freeform-sequence.pptx")


@scenario
def scn_freeform_state_attributes(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    builder = shapes.build_freeform(0, 0)
    builder.add_line_segments([(100, 25), (25, 100)])
    builder._start_x = 25
    builder._start_y = 10
    builder._x_scale = 2.0
    builder._y_scale = 3.0
    shape = builder.convert_to_shape()
    m.record("assigned", [geometry(shape), str(shape.element.xml)])
    builder._start_x = fractions.Fraction(1, 3)
    builder._x_scale = fractions.Fraction(3, 2)
    m.attempt(
        "fraction",
        lambda: [builder.shape_offset_x, builder._dx, builder._left, builder._width],
    )
    m.attempt("fraction shape", lambda: geometry(builder.convert_to_shape()))
    builder._start_x = None
    m.attempt("none start offset", lambda: builder.shape_offset_x)
    m.attempt("none start dx", lambda: builder._dx)
    m.attempt("none start convert", lambda: builder.convert_to_shape())
    m.record("count after none", len(shapes))
    builder._start_x = 0
    kept = vars(builder)["_drawing_operations"]
    m.attempt("assign ops", lambda: setattr(builder, "_drawing_operations", [1, 2]))
    m.attempt("delete ops", lambda: delattr(builder, "_drawing_operations"))
    vars(builder)["_drawing_operations"] = [1, 2]
    m.attempt("replaced ops iter", lambda: list(builder))
    m.attempt("replaced ops len", lambda: len(builder))
    m.attempt("replaced ops offset", lambda: builder.shape_offset_x)
    m.attempt("replaced ops dx", lambda: builder._dx)
    vars(builder)["_drawing_operations"] = kept
    m.record("restored", [len(builder), ops(builder)])
    builder._shapes = None
    m.attempt("no shapes convert", lambda: builder.convert_to_shape())
    m.attempt("no shapes record", lambda: len(shapes))
    plain = shapes.build_freeform()
    del plain._start_y
    m.attempt("missing start_y", lambda: plain.shape_offset_y)
    m.attempt("missing start_y dy", lambda: plain._dy)
    m.attempt(
        "missing start_y add",
        lambda: plain.add_line_segments([(1, 1)]).convert_to_shape(),
    )
    prs.save(f"{out}/freeform-state.pptx")


@scenario
def scn_freeform_vertices_and_arguments(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    builder = shapes.build_freeform(0, 0)
    pulled = []

    def gen(items, label):
        for item in items:
            pulled.append((label, item))
            yield item

    for label, vertices in {
        "generator pairs": gen([(1, 2), (3, 4)], "g"),
        "list of lists": [[1, 2], [3, 4]],
        "strings of two": ["ab", "cd"],
        "dict keys": {(1, 2): 0, (3, 4): 0},
        "set": {(5, 6)},
        "range": range(2),
        "empty": [],
        "string": "ab",
        "tuple of tuple": ((1, 2),),
        "triples": [(1, 2, 3)],
        "singles": [(1,)],
        "empty pair": [()],
        "ints": [1, 2],
        "none item": [None],
        "none": None,
        "int": 5,
        "dict": {1: 2},
        "after error": [(1, 2), (3,), (5, 6)],
        "string pair item": [("a", "b")],
        "float strings": [("1.5", 2)],
        "item gen": [gen([1, 2], "i")],
        "item gen long": [gen([1, 2, 3, 4, 5], "j")],
        "item count": [itertools.count()],
        "enum item": [m.imp("enum.shapes").MSO_SHAPE.RECTANGLE],
        "triple list item": [[1, 2, 3]],
        "dict item": [{1: 0, 2: 0, 3: 0}],
        "item chain": [itertools.chain([1], [2], [3])],
    }.items():
        before = len(builder)
        pulled.clear()
        m.attempt(
            f"vertices {label}", lambda: builder.add_line_segments(vertices) is builder
        )
        m.record(
            f"vertices {label} after",
            [len(builder) - before, ops(builder)[before:], list(pulled)],
        )
    for label, close in {
        "false": False,
        "zero": 0,
        "empty": "",
        "none": None,
        "str": "no",
        "list": [],
        "one": 1,
    }.items():
        before = len(builder)
        m.attempt(f"close {label}", lambda: builder.add_line_segments([(1, 1)], close))
        m.record(f"close {label} ops", ops(builder)[before:])
        m.attempt(
            f"close kw {label}",
            lambda: builder.add_line_segments([(2, 2)], close=close) is builder,
        )
    m.attempt("no args", builder.add_line_segments)
    m.attempt("three args", builder.add_line_segments, [], True, 1)
    m.attempt("typo", lambda: builder.add_line_segments(vertices=[], closed=True))
    m.attempt(
        "keyword vertices",
        lambda: builder.add_line_segments(vertices=[(8, 8)]) is builder,
    )
    m.attempt("dup", lambda: builder.add_line_segments([], vertices=[]))
    m.attempt("move no args", builder.move_to)
    m.attempt("move one arg", builder.move_to, 1)
    m.attempt("move three", builder.move_to, 1, 2, 3)
    m.attempt("move kw", lambda: builder.move_to(y=3, x=4) is builder)
    m.attempt("move typo", lambda: builder.move_to(x=1, z=2))
    m.attempt("convert three", builder.convert_to_shape, 1, 2, 3)
    m.attempt(
        "convert kw", lambda: geometry(builder.convert_to_shape(origin_y=5, origin_x=6))
    )
    m.attempt("convert typo", lambda: builder.convert_to_shape(origin=5))
    m.attempt("convert dup", lambda: builder.convert_to_shape(1, origin_x=2))
    m.attempt("offset call", lambda: builder.shape_offset_x())
    m.record("final ops", ops(builder))
    m.record("count", len(shapes))
    prs.save(f"{out}/freeform-vertices.pptx")


@scenario
def scn_build_freeform_arguments(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    freeform = m.imp("shapes.freeform")
    m.record(
        "defaults",
        [
            [
                (b._start_x, b._start_y, b._x_scale, b._y_scale, type(b._start_x))
                for b in (
                    shapes.build_freeform(),
                    shapes.build_freeform(5),
                    shapes.build_freeform(5, 6),
                    shapes.build_freeform(5, 6, 2),
                    shapes.build_freeform(5, 6, (2, 3)),
                    shapes.build_freeform(scale=4.0),
                    shapes.build_freeform(start_y=3),
                )
            ],
            type(shapes.build_freeform()),
            type(shapes.build_freeform()) is freeform.FreeformBuilder,
            shapes.build_freeform()._shapes is shapes,
        ],
    )
    m.attempt("too many", lambda: shapes.build_freeform(1, 2, 3, 4))
    m.attempt("scale triple", lambda: shapes.build_freeform(scale=(1, 2, 3)))
    m.attempt("scale dict", lambda: shapes.build_freeform(scale={1: 0}))
    m.attempt("duplicate self", lambda: shapes.build_freeform(self=1))
    m.attempt("typo", lambda: shapes.build_freeform(start=1))
    m.attempt("dup", lambda: shapes.build_freeform(1, start_x=2))
    group = shapes.add_group_shape()
    gb = group.shapes.build_freeform(0, 0, 2.0).add_line_segments([(10, 20), (30, 5)])
    shape = gb.convert_to_shape(100, 200)
    m.record(
        "in group",
        [
            geometry(shape),
            [group.left, group.top, group.width, group.height],
            str(group.element.xml),
            gb._shapes is group.shapes,
        ],
    )
    sub = type("Sub", (freeform.FreeformBuilder,), {})
    m.attempt(
        "subclass new",
        lambda: [
            type(sub.new(shapes, 1.5, 2.5, 1, 1)),
            sub.new(shapes, 1.5, 2.5, 1, 1)._start_x,
        ],
    )
    m.attempt(
        "new rounding",
        lambda: [
            (b._start_x, b._start_y, type(b._start_x), type(b._x_scale))
            for b in (
                freeform.FreeformBuilder.new(shapes, 0.5, 1.5, "a", None),
                freeform.FreeformBuilder.new(shapes, 2.5, -2.5, 1, 2),
            )
        ],
    )
    m.attempt("new none", lambda: freeform.FreeformBuilder.new(shapes, None, 1, 1, 1))
    m.attempt("new few", lambda: freeform.FreeformBuilder.new(shapes, 1, 1, 1))
    m.attempt(
        "new kw",
        lambda: vars(
            freeform.FreeformBuilder.new(
                shapes=shapes, start_x=1, start_y=2, x_scale=3, y_scale=4
            )
        ),
    )
    m.attempt(
        "new typo", lambda: freeform.FreeformBuilder.new(shapes, 1, 1, 1, 1, extra=1)
    )
    m.attempt(
        "init",
        lambda: sorted(vars(freeform.FreeformBuilder(shapes, 1.5, "a", None, [1]))),
    )
    m.attempt(
        "init values",
        lambda: [
            v
            for _, v in sorted(
                vars(freeform.FreeformBuilder(shapes, 1.5, "a", None, [1])).items()
            )
        ],
    )
    m.attempt("init few", lambda: freeform.FreeformBuilder(shapes, 1, 2, 3))
    m.attempt("init none", freeform.FreeformBuilder)
    m.attempt(
        "init kw",
        lambda: sorted(
            vars(
                freeform.FreeformBuilder(
                    shapes=1, start_x=2, start_y=3, x_scale=4, y_scale=5
                )
            )
        ),
    )
    m.attempt("init many", lambda: freeform.FreeformBuilder(1, 2, 3, 4, 5, 6))
    m.attempt(
        "layout shapes",
        lambda: m.root.Presentation().slide_layouts[0].shapes.build_freeform(),
    )
    m.attempt(
        "master shapes",
        lambda: m.root.Presentation().slide_master.shapes.build_freeform(),
    )
    prs.save(f"{out}/freeform-arguments.pptx")


@scenario
def scn_freeform_drawing_operations(m, out):
    prs, slide = blank(m)
    shapes = slide.shapes
    freeform = m.imp("shapes.freeform")
    builder = shapes.build_freeform(0, 0)
    Base = freeform._BaseDrawingOperation
    m.record(
        "classes",
        [
            [
                c.__mro__
                for c in (
                    freeform._Close,
                    freeform._LineSegment,
                    freeform._MoveTo,
                    Base,
                )
            ],
            [
                c.__module__.split(".", 1)[1]
                for c in (
                    freeform._Close,
                    freeform._LineSegment,
                    freeform._MoveTo,
                    Base,
                )
            ],
            [c.__hash__ is object.__hash__ for c in (freeform._Close, Base)],
            [
                type(c)
                for c in (
                    freeform._Close,
                    freeform._LineSegment,
                    freeform._MoveTo,
                    Base,
                )
            ],
        ],
    )
    for cls in (freeform._LineSegment, freeform._MoveTo):
        for label, (x, y) in {
            "ints": (3, 4),
            "floats": (2.5, 3.5),
            "neg": (-1.5, -2.5),
            "big": (10**25, -(10**25)),
            "bool": (True, False),
            "str": ("a", 1),
            "none": (None, 1),
            "nan": (float("nan"), 1),
        }.items():
            m.attempt(
                f"{cls.__name__}.new {label}",
                lambda: [
                    type(op := cls.new(builder, x, y)),
                    type(op.x),
                    op.x,
                    op.y,
                    op._freeform_builder is builder,
                    sorted(vars(op)),
                ],
            )
        m.attempt(f"{cls.__name__}.new few", cls.new, builder, 1)
        m.attempt(
            f"{cls.__name__}.new kw",
            lambda: cls.new(freeform_builder=builder, x=1, y=2).x,
        )
        m.attempt(f"{cls.__name__} init", lambda: sorted(vars(cls(builder, 5, "y"))))
        m.attempt(f"{cls.__name__} init few", cls, builder, 1)
        m.attempt(f"{cls.__name__} init many", cls, builder, 1, 2, 3)
        m.attempt(
            f"{cls.__name__} init kw", lambda: cls(freeform_builder=builder, x=1, y=2).y
        )
        m.attempt(
            f"{cls.__name__} init typo", lambda: cls(freeform_builder=builder, x=1, z=2)
        )
    m.attempt(
        "close new", lambda: [type(freeform._Close.new()), vars(freeform._Close.new())]
    )
    m.attempt("close new arg", freeform._Close.new, 1)
    m.attempt("close init", lambda: type(freeform._Close()))
    m.attempt("close init arg", freeform._Close, 1)
    m.attempt("close init kw", lambda: freeform._Close(a=1))
    m.attempt("base init", lambda: sorted(vars(Base(builder, 1, 2))))
    m.attempt("base init few", Base)
    base_op = Base(builder, 1, 2)
    m.attempt("base apply", lambda: base_op.apply_operation_to(None))
    m.attempt("base apply none", base_op.apply_operation_to)
    m.attempt("base x y", lambda: [base_op.x, base_op.y])
    sp = shapes.build_freeform(10, 20, 2.0)
    sp.add_line_segments([(50, 60)], close=False)
    shape = sp.convert_to_shape()
    path = shape.element.xpath("//a:path")[0]
    m.record("path before", str(path.xml))
    cls_move = freeform._MoveTo.new(sp, 33, 44)
    cls_line = freeform._LineSegment.new(sp, 55, 66)
    cls_close = freeform._Close.new()
    m.attempt("apply move", lambda: [path.tag, cls_move.apply_operation_to(path).tag])
    m.attempt("apply line", lambda: cls_line.apply_operation_to(path).tag)
    m.attempt("apply close", lambda: cls_close.apply_operation_to(path).tag)
    m.record("path after", str(path.xml))
    for op in (cls_move, cls_line, cls_close):
        m.attempt(
            f"apply {type(op).__name__} none", lambda: op.apply_operation_to(None)
        )
        m.attempt(
            f"apply {type(op).__name__} object", lambda: op.apply_operation_to(object())
        )
        m.attempt(f"apply {type(op).__name__} noargs", op.apply_operation_to)
    m.attempt("op x set", lambda: setattr(cls_move, "x", 1))
    m.record("path final", str(path.xml))
    prs.save(f"{out}/freeform-operations.pptx")
