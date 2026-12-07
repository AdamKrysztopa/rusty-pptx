"""K2: native property getters/setters and native methods keep upstream's callable contract, and a
generated generator rejects what CPython's generator rejects.

The oracle is python-pptx 1.0.2 (`inspect.signature`, `__name__`, `__qualname__`, `fget(self=..)`, the
argument errors the interpreter words) and, for the generator, a real generator of the running
interpreter."""

from __future__ import annotations

import importlib
import inspect
import json
import os
import pathlib
import subprocess
import sys

import pytest

from tests.binding_support import native

REPO = pathlib.Path(__file__).resolve().parents[2]
LIMITS = (200, 1000, 10000)
SENTINEL = object()


def shape(function):
    return str(inspect.signature(function))


def upstream_picture():
    from pptx.shapes.picture import _BasePicture

    return _BasePicture


# ---------------------------------------------------------------- native property getters and setters


class Target:
    def __init__(self):
        self._probe = 0.25


def picture_pair():
    cls = native()._KitPictureish
    return cls, upstream_picture()


@pytest.mark.parametrize("name", ["crop_left", "ln"])
def test_a_native_getter_has_the_callable_upstream_has(name):
    ours_cls, theirs_cls = picture_pair()
    ours = vars(ours_cls)[name].fget
    theirs = vars(theirs_cls)[name].fget
    assert inspect.isfunction(ours)
    assert shape(ours) == shape(theirs)
    assert ours.__name__ == theirs.__name__ == name
    assert ours.__qualname__ == theirs.__qualname__ == f"_BasePicture.{name}"
    assert repr(ours).startswith(f"<function _BasePicture.{name} at ")


def test_a_native_setter_has_the_callable_upstream_has():
    ours_cls, theirs_cls = picture_pair()
    ours = vars(ours_cls)["crop_left"].fset
    theirs = vars(theirs_cls)["crop_left"].fset
    assert inspect.isfunction(ours)
    assert shape(ours) == shape(theirs)
    assert ours.__name__ == theirs.__name__ == "crop_left"
    assert ours.__qualname__ == theirs.__qualname__ == "_BasePicture.crop_left"


def test_a_setter_takes_the_parameter_name_its_row_gives():
    ours = vars(native()._KitAuto)["auto_shape_type"].fset
    from pptx.shapes.picture import Picture

    theirs = vars(Picture)["auto_shape_type"].fset
    assert shape(ours) == shape(theirs) == "(self, member: 'MSO_SHAPE')"
    assert ours.__name__ == theirs.__name__ == "auto_shape_type"


def test_a_read_only_native_property_has_no_setter():
    assert vars(native()._KitPictureish)["ln"].fset is None


def test_a_native_getter_and_setter_take_self_by_keyword():
    cls = native()._KitPictureish
    target = Target()
    obj = cls(target)
    assert vars(cls)["crop_left"].fget(self=obj) == 0.25
    vars(cls)["crop_left"].fset(self=obj, value=0.5)
    assert target._probe == 0.5
    assert vars(cls)["ln"].fget(self=obj) == "ln"
    assert obj.crop_left == 0.5
    obj.crop_left = 0.75
    assert target._probe == 0.75


def test_a_native_property_reports_the_argument_errors_the_interpreter_words():
    ours_cls, theirs_cls = picture_pair()
    for part in ("fget", "fset"):
        ours = getattr(vars(ours_cls)["crop_left"], part)
        theirs = getattr(vars(theirs_cls)["crop_left"], part)
        for args, kwargs in (
            ((), {}),
            ((1, 2, 3), {}),
            ((1,), {"self": 2}),
            ((), {"self": 1, "value": 1, "extra": 2}),
            ((), {"value": 1}),
        ):
            want = outcome(theirs, *args, **kwargs)
            got = outcome(ours, *args, **kwargs)
            assert want[0] == "TypeError", (part, args, kwargs)
            assert got == want, (part, args, kwargs)


def test_a_native_property_still_reads_and_writes_through_the_instance():
    cls = native()._KitPictureish
    target = Target()
    obj = cls(target)
    assert obj.crop_left == 0.25
    obj.crop_left = 1.5
    assert target._probe == 1.5
    with pytest.raises(AttributeError):
        obj.ln = 1


# ---------------------------------------------------------------- native methods


def outcome(call, *args, **kwargs):
    try:
        return ("value", call(*args, **kwargs))
    except BaseException as error:  # noqa: BLE001 - the transcript records every kind
        return (type(error).__name__, str(error))


def test_a_native_method_takes_self_by_keyword_when_called_through_its_class():
    cls = native()._KitPictureish
    obj = cls(Target())
    assert cls.get_or_add_ln(self=obj) == "added"
    assert cls.get_or_add_ln(obj) == "added"
    assert obj.get_or_add_ln() == "added"


def test_a_native_method_has_the_name_and_qualname_its_row_gives():
    ours = vars(native()._KitPictureish)["get_or_add_ln"]
    theirs = vars(upstream_picture())["get_or_add_ln"]
    assert ours.__name__ == theirs.__name__
    assert ours.__qualname__ == theirs.__qualname__ == "_BasePicture.get_or_add_ln"
    assert shape(ours) == shape(theirs)


def test_a_native_method_called_through_its_class_words_a_wrong_receiver_as_upstream():
    ours_cls, theirs_cls = picture_pair()
    ours = ours_cls.get_or_add_ln
    theirs = vars(theirs_cls)["get_or_add_ln"]
    obj = ours_cls(Target())
    for args, kwargs in (
        ((), {}),
        ((obj,), {"self": obj}),
        ((obj, 1), {}),
        ((), {"self": obj, "extra": 1}),
        ((), {"self": obj, "value": 1}),
    ):
        peer = object()
        theirs_args = [peer if a is obj else a for a in args]
        theirs_kwargs = {k: (peer if v is obj else v) for k, v in kwargs.items()}
        want = outcome(theirs, *theirs_args, **theirs_kwargs)
        got = outcome(ours, *args, **kwargs)
        assert got[0] == want[0] == "TypeError", (args, kwargs, got, want)
        assert got[1] == want[1], (args, kwargs)


# ---------------------------------------------------------------- every kit member with a row

LEDGER = [
    row
    for name in ("public", "private-signatures")
    for row in json.loads((REPO / "contracts" / f"{name}.json").read_text())["rows"]
]
ROWS = {row["id"]: row for row in LEDGER}


def kit_classes():
    n = native()
    return {
        f"{module.replace('rusty_pptx', 'pptx', 1)}.{name}": getattr(n, name)
        for module, name, _ in n._kit_classes()
        if hasattr(n, name)
    }


def upstream_member(class_id, member):
    module, name = class_id.rsplit(".", 1)
    try:
        cls = getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError):
        return None
    return inspect.getattr_static(cls, member, None)


def declared_in_python():
    """`Class.member = property(Class.member)` lines of python/rusty_pptx: a property of the older
    kind, made of a native descriptor outside the kit (its binding is not migrated yet)."""
    found = set()
    for path in (REPO / "python" / "rusty_pptx").rglob("*.py"):
        for line in path.read_text().splitlines():
            head, _, tail = line.partition(" = ")
            if tail.startswith("property(") and "." in head:
                found.add((path.stem, head.rsplit(".", 1)[1]))
    return found


LEGACY = declared_in_python()


def own_properties():
    found = []
    for class_id, cls in sorted(kit_classes().items()):
        for member, value in vars(cls).items():
            row = ROWS.get(f"{class_id}.{member}")
            if row is None or not isinstance(value, property):
                continue
            if (
                not inspect.isfunction(value.fget)
                and (
                    class_id.split(".")[-2],
                    member,
                )
                in LEGACY
            ):
                continue
            theirs = upstream_member(class_id, member)
            if isinstance(theirs, property):
                found.append((f"{class_id}.{member}", value, theirs))
    return found


def own_methods():
    found = []
    for class_id, cls in sorted(kit_classes().items()):
        for member, value in vars(cls).items():
            row = ROWS.get(f"{class_id}.{member}")
            if row is None or row["kind"] != "method":
                continue
            if type(value).__name__ != "method_descriptor":
                continue
            theirs = upstream_member(class_id, member)
            if inspect.isfunction(theirs):
                found.append((f"{class_id}.{member}", value, theirs))
    return found


def case_id(case):
    return case[0] if isinstance(case, tuple) else str(case)


def test_the_kit_has_properties_and_methods_to_compare():
    assert len(own_properties()) > 30
    assert len(own_methods()) > 50


@pytest.mark.parametrize("case", own_properties(), ids=case_id)
def test_every_native_property_has_the_callables_upstream_has(case):
    row_id, ours, theirs = case
    assert (ours.fset is None) == (theirs.fset is None), row_id
    for part in ("fget", "fset"):
        a, b = getattr(ours, part), getattr(theirs, part)
        if b is None:
            continue
        assert shape(a) == shape(b), (row_id, part)
        assert a.__name__ == b.__name__, (row_id, part)
        assert a.__qualname__ == b.__qualname__, (row_id, part)
        assert a.__module__ == b.__module__.replace("pptx", "rusty_pptx", 1), (
            row_id,
            part,
        )


@pytest.mark.parametrize("case", own_methods(), ids=case_id)
def test_every_native_method_has_the_name_upstream_has(case):
    row_id, ours, theirs = case
    assert ours.__name__ == theirs.__name__, row_id
    assert ours.__qualname__ == theirs.__qualname__, row_id
    assert shape(ours) == shape(theirs), row_id


@pytest.mark.parametrize("case", own_methods(), ids=case_id)
def test_every_native_method_called_without_a_receiver_says_what_upstream_says(case):
    row_id, ours, theirs = case
    want = outcome(theirs)
    got = outcome(ours)
    assert want[0] == "TypeError", row_id
    assert got == want, row_id


@pytest.mark.parametrize("case", own_properties(), ids=case_id)
def test_every_native_property_called_without_a_receiver_says_what_upstream_says(case):
    row_id, ours, theirs = case
    assert outcome(ours.fget) == outcome(theirs.fget), row_id
    if theirs.fset is not None:
        assert outcome(ours.fset) == outcome(theirs.fset), row_id


# ---------------------------------------------------------------- real objects, both libraries


def scenario(lib):
    """The calls a user of `lib` can make through the classes' own getters, setters and methods."""
    mod = importlib.import_module(lib)
    presentation_cls = importlib.import_module(f"{lib}.presentation").Presentation
    slide_cls = importlib.import_module(f"{lib}.slide").Slide
    prs = mod.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    width = vars(presentation_cls)["slide_width"]
    seen = [
        width.fget(self=prs),
        vars(presentation_cls)["slide_height"].fget(self=prs),
        vars(slide_cls)["slide_id"].fget(self=slide),
        outcome(lambda: width.fget()),
        outcome(lambda: width.fset(self=prs)),
        outcome(lambda: width.fset(prs, 1, 2)),
        outcome(lambda: vars(slide_cls)["slide_id"].fget(1, self=slide)),
    ]
    width.fset(self=prs, width=4000000)
    seen.append(prs.slide_width)
    vars(presentation_cls)["slide_height"].fset(prs, height=3000000)
    seen.append(prs.slide_height)
    return seen


def test_real_getters_and_setters_take_self_by_keyword_as_upstream_does():
    assert scenario("rusty_pptx") == scenario("pptx")


# ---------------------------------------------------------------- recursion accounting of a native getter


class PyPictureish:
    def __init__(self, target):
        self.target = target

    @property
    def crop_left(self):
        return self.target._probe


def getter_survives(make, levels, limit):
    left = [levels]

    class Loop:
        @property
        def _probe(self):
            if left[0] > 0:
                left[0] -= 1
                return obj.crop_left
            return 0

    obj = make(Loop())
    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(limit)
    try:
        _ = obj.crop_left
        return True
    except RecursionError:
        return False
    finally:
        sys.setrecursionlimit(incoming)


def first_failing(make, limit):
    low, high = 1, limit + 500
    while low < high:
        middle = (low + high) // 2
        if getter_survives(make, middle, limit):
            low = middle + 1
        else:
            high = middle
    return low


def test_the_getter_probe_gives_the_recursion_limit_back():
    incoming = sys.getrecursionlimit()
    sys.setrecursionlimit(1234)
    try:
        getter_survives(PyPictureish, 1, 200)
        assert sys.getrecursionlimit() == 1234
    finally:
        sys.setrecursionlimit(incoming)


@pytest.mark.skipif(sys.version_info[:2] != (3, 13), reason="depth numbers are 3.13's")
@pytest.mark.parametrize("limit", (200, 1000))
def test_a_native_getter_behind_its_function_costs_what_a_python_getter_costs(limit):
    # a second charge for the native body would halve the first failing depth
    ours = first_failing(native()._KitPictureish, limit)
    theirs = first_failing(PyPictureish, limit)
    assert abs(ours - theirs) <= 1, (limit, ours, theirs)


@pytest.mark.skipif(sys.version_info[:2] != (3, 13), reason="depth numbers are 3.13's")
def test_a_native_getter_at_a_raised_limit_stops_where_the_c_stack_allows():
    ours = first_failing(native()._KitPictureish, 10000)
    assert 1900 <= ours <= 2100, ours


# ---------------------------------------------------------------- every argument error is the interpreter's

PEER = object()
SHAPES = (
    ("receiver by keyword only", (), {"self": PEER}),
    ("receiver only", (PEER,), {}),
    ("too many positional", (PEER, 1, 2, 3, 4, 5, 6, 7, 8, 9), {}),
    ("unknown keyword", (PEER,), {"bogus_keyword": 1}),
    ("receiver twice", (PEER, 1), {"self": PEER}),
    ("receiver by keyword, too many", (), {"self": PEER, "bogus_keyword": 1}),
    ("nothing", (), {}),
)


def binding_fails(theirs, args, kwargs):
    try:
        inspect.signature(theirs).bind(*args, **kwargs)
    except TypeError:
        return True
    return False


@pytest.mark.parametrize("case", own_methods(), ids=case_id)
def test_every_native_method_called_through_its_class_words_argument_errors_as_upstream(
    case,
):
    row_id, ours, theirs = case
    seen = 0
    for label, args, kwargs in SHAPES:
        if not binding_fails(theirs, args, kwargs):
            continue
        seen += 1
        want = outcome(theirs, *args, **kwargs)
        got = outcome(ours, *args, **kwargs)
        assert want[0] == "TypeError", (row_id, label)
        assert got == want, (row_id, label)
    assert seen, row_id


def instances(lib):
    mod = importlib.import_module(lib)
    prs = mod.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    shape = slide.shapes.add_shape(1, 0, 0, 10, 10)
    writer = importlib.import_module(f"{lib}.opc.serialized").PackageWriter(
        None, None, None
    )
    return {
        "presentation": prs,
        "slides": prs.slides,
        "slide": slide,
        "shapes": slide.shapes,
        "shape": shape,
        "layouts": prs.slide_layouts,
        "master": prs.slide_master,
        "writer": writer,
        "part": prs.part,
    }


def bound_cases():
    ours_all, theirs_all = instances("rusty_pptx"), instances("pptx")
    found = []
    for key, ours in ours_all.items():
        theirs = theirs_all[key]
        for name in dir(type(ours)):
            value = inspect.getattr_static(type(ours), name)
            if type(value).__name__ != "method_descriptor" or not hasattr(
                value, "__signature__"
            ):
                continue
            function = inspect.getattr_static(type(theirs), name, None)
            if inspect.isfunction(function):
                found.append((f"{key}.{name}", ours, theirs, name))
    return found


BOUND_SHAPES = (
    ("too many positional", (1, 2, 3, 4, 5, 6, 7, 8, 9), {}),
    ("unknown keyword", (), {"bogus_keyword": 1}),
    ("receiver by keyword", (), {"self": 1}),
    ("nothing", (), {}),
    ("one", (1,), {}),
    ("one, receiver by keyword", (1,), {"self": 1}),
)


def test_there_are_bound_methods_to_compare():
    assert len(bound_cases()) > 40


@pytest.mark.parametrize("case", bound_cases(), ids=case_id)
def test_every_bound_native_method_words_argument_errors_as_upstream(case):
    row_id, ours, theirs, name = case
    function = inspect.getattr_static(type(theirs), name)
    for label, args, kwargs in BOUND_SHAPES:
        if not binding_fails(function, (theirs, *args), kwargs):
            continue
        want = outcome(getattr(theirs, name), *args, **kwargs)
        got = outcome(getattr(ours, name), *args, **kwargs)
        assert want[0] == "TypeError", (row_id, label)
        assert got == want, (row_id, label)


def test_the_reported_package_writer_calls_say_what_upstream_says():
    mine, theirs = instances("rusty_pptx")["writer"], instances("pptx")["writer"]
    for call in (
        lambda w: type(w).__init__(self=w),
        lambda w: w.__init__(1, 2, 3, 4),
        lambda w: w.__init__(self=w),
    ):
        assert outcome(call, mine) == outcome(call, theirs)


def test_a_successful_bound_call_is_still_the_native_method_bound_to_its_instance():
    cls = native()._KitPictureish
    obj = cls(Target())
    bound = obj.get_or_add_ln
    assert type(bound).__name__ == "builtin_function_or_method"
    assert bound.__self__ is obj
    assert bound.__name__ == "get_or_add_ln"
    assert str(inspect.signature(bound)) == "()"
    assert bound() == "added"


# ---------------------------------------------------------------- a walk below outer virtual frames

NESTED_WALKS = r"""
import importlib, sys

root = sys.argv[1]
Subshape = importlib.import_module(root + ".shapes").Subshape


class End:
    part = "PART"


class Bridge:
    def __init__(self, child):
        self.child = child

    @property
    def part(self):
        return self.child.part


def chain(n, parent):
    for _ in range(n):
        parent = Subshape(parent)
    return parent


def first_failing(outer, wrap):
    low, high = 1, 300
    while low < high:
        middle = (low + high) // 2
        node = chain(outer, wrap(chain(middle, End())))
        sys.setrecursionlimit(200)
        try:
            node.part
        except RecursionError:
            high = middle
        else:
            low = middle + 1
        finally:
            sys.setrecursionlimit(1000)
    return low


def twice(inner):
    return Bridge(chain(3, Bridge(inner)))


for name, wrap in (("bridge", Bridge), ("twice", twice)):
    print(name, [(o, first_failing(o, wrap)) for o in (0, 1, 2, 10, 30)])
"""


def nested_walks(root):
    done = subprocess.run(
        [sys.executable, "-I", "-c", NESTED_WALKS, root],
        env={"PYTHONPATH": os.pathsep.join(sys.path)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]
    return done.stdout.splitlines()


def test_a_stock_walk_below_outer_stock_walks_stops_where_upstream_stops():
    ours, theirs = nested_walks("rusty_pptx"), nested_walks("pptx")
    assert len(theirs) == 2
    if sys.version_info >= (3, 14):
        # python-pptx's Subshape chain runs past the limit on 3.14.10: none of the probed lengths
        # fails. rusty_pptx stops where both libraries do on 3.12 and 3.13.
        assert all(line.count(", 300)") == 5 for line in theirs), theirs
        assert ours == [
            "bridge [(0, 198), (1, 197), (2, 196), (10, 188), (30, 168)]",
            "twice [(0, 194), (1, 193), (2, 192), (10, 184), (30, 164)]",
        ]
        return
    assert ours == theirs


# ---------------------------------------------------------------- a generated generator takes what CPython's takes


def step_of(items):
    it = iter(items)
    return lambda: next(it, SENTINEL)


def real():
    def gen():
        yield 1
        yield 2

    return gen()


def kit():
    return native()._kit_iter(step_of([1, 2]), SENTINEL)


CALLS = [
    ("send", (), {}),
    ("send", (None,), {"value": None}),
    ("send", (), {"value": None}),
    ("send", (1, 2), {}),
    ("throw", (), {}),
    ("throw", (), {"typ": ValueError("x")}),
    ("throw", (ValueError("x"),), {"val": None}),
    ("throw", (ValueError, None, None, None), {}),
    ("close", (1,), {}),
    ("close", (), {"x": 1}),
]


@pytest.mark.parametrize("method,args,kwargs", CALLS)
def test_a_rejected_generator_call_says_what_the_interpreter_says_and_changes_nothing(
    method, args, kwargs
):
    for make in (real, kit):
        it = make()
        got = outcome(getattr(it, method), *args, **kwargs)
        if make is real:
            want = got
            assert got[0] == "TypeError"
        assert got == want, (method, args, kwargs)
        assert next(it) == 1
        assert next(it) == 2


def test_the_accepted_shapes_still_work():
    it = kit()
    assert it.send(None) == 1
    with pytest.raises(ValueError):
        it.throw(ValueError("x"))
    with pytest.raises(StopIteration):
        next(it)
    again = kit()
    again.close()
    with pytest.raises(StopIteration):
        next(again)
