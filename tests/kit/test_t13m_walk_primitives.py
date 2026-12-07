"""T13m (C-7): the kit's construction guard, the `__init__` it installs, and one lock fewer for
each step of a generator."""

from __future__ import annotations

from tests.binding_support import native


def test_a_generator_step_takes_the_state_lock_twice():
    nat = native()
    values = iter([1, 2, 3])
    end = object()
    walk = nat._kit_iter(lambda: next(values, end), end)
    before = nat._kit_iter_state_locks()
    assert next(walk) == 1
    assert nat._kit_iter_state_locks() - before == 2


def shapes_of_a_slide():
    from rusty_pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, 1, 1)
    return slide.shapes, slide.shapes._spTree.xpath("./p:sp")[0]


def test_init_descriptor_is_the_one_the_kit_installed():
    nat = native()
    from rusty_pptx.shapes.autoshape import Shape

    installed = Shape.__dict__["__init__"]
    assert nat._kit_init_descriptor(Shape) is installed
    Shape.__init__ = lambda self, *args: None
    try:
        assert nat._kit_init_descriptor(Shape) is installed
    finally:
        Shape.__init__ = installed


def test_construct_answers_what_the_class_call_answers():
    nat = native()
    from rusty_pptx.shapes.autoshape import Shape
    from rusty_pptx.shapes.placeholder import SlidePlaceholder

    parent, sp = shapes_of_a_slide()

    class Plain(Shape):
        pass

    for cls in (Shape, SlidePlaceholder, Plain):
        made = nat._kit_construct_shape(cls, sp, parent)
        assert type(made) is cls
        assert list(vars(made).items()) == list(vars(cls(sp, parent)).items())


def test_construct_declines_a_class_a_program_changed():
    nat = native()
    from rusty_pptx.shapes.autoshape import Shape

    parent, sp = shapes_of_a_slide()

    class Initialising(Shape):
        def __init__(self, *args):
            super().__init__(*args)

    class Making(Shape):
        def __new__(cls, *args):
            return super().__new__(cls)

    class Meta(type):
        pass

    class Metaclassed(Shape, metaclass=Meta):
        pass

    class Unrelated:
        def __init__(self, *args):
            pass

    for cls in (Initialising, Making, Metaclassed, Unrelated):
        assert nat._kit_construct_shape(cls, sp, parent) is None, cls.__name__
    own = Shape.__dict__["__init__"]
    Shape.__init__ = lambda self, *args: None
    try:
        assert nat._kit_construct_shape(Shape, sp, parent) is None
    finally:
        Shape.__init__ = own
    assert nat._kit_construct_shape(Shape, sp, parent) is not None


def test_construct_declines_a_descriptor_that_answers_the_class_with_the_original():
    """Reading the attribute on the class runs the descriptor, which may answer anything: only
    what the class dictionaries hold says what a call of the class runs."""
    nat = native()
    from rusty_pptx.shapes.autoshape import Shape

    parent, sp = shapes_of_a_slide()
    original = Shape.__init__
    own = Shape.__dict__["__init__"]
    reads = []

    class Original:
        def __get__(self, instance, owner):
            reads.append(instance)
            return original

    class Raising:
        def __get__(self, instance, owner):
            reads.append(instance)
            raise KeyError("read on the class")

    for descriptor in (Original(), Raising()):
        Shape.__init__ = descriptor
        try:
            assert nat._kit_construct_shape(Shape, sp, parent) is None
        finally:
            Shape.__init__ = own
    assert reads == []
    assert nat._kit_construct_shape(Shape, sp, parent) is not None


def test_construct_follows_a_class_changed_after_it_was_first_checked():
    nat = native()
    from rusty_pptx.shapes.autoshape import Shape

    parent, sp = shapes_of_a_slide()

    def accepted(cls):
        return nat._kit_construct_shape(cls, sp, parent) is not None

    class Mixin:
        pass

    class Overriding:
        def __init__(self, *args):
            pass

    class Changed(Mixin, Shape):
        pass

    assert accepted(Changed)
    Mixin.__init__ = lambda self, *args: None
    assert not accepted(Changed)
    del Mixin.__init__
    assert accepted(Changed)
    Changed.__bases__ = (Overriding, Shape)
    assert not accepted(Changed)
    Changed.__bases__ = (Mixin, Shape)
    assert accepted(Changed)


def test_construct_answers_for_more_classes_than_it_keeps():
    nat = native()
    from rusty_pptx.shapes.autoshape import Shape

    parent, sp = shapes_of_a_slide()
    classes = [type(f"Shape{i}", (Shape,), {}) for i in range(200)]
    for _ in range(2):
        for cls in classes:
            assert type(nat._kit_construct_shape(cls, sp, parent)) is cls
    classes[150].__init__ = lambda self, *args: None
    assert nat._kit_construct_shape(classes[150], sp, parent) is None
