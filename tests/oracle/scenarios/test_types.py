"""`pptx.types`: the module's names, the two protocols' flags, errors, members and docstrings."""

import inspect
import sys

from tests.oracle.harness import scenario

PROTOCOLS = ("ProvidesExtents", "ProvidesPart")


@scenario
def scn_types_module_names(m, out):
    types = m.imp("types")
    m.record("names", sorted(n for n in vars(types) if not n.startswith("_")))
    m.record("module docstring", types.__doc__)
    m.record("type checking", types.TYPE_CHECKING)
    for name in PROTOCOLS:
        cls = getattr(types, name)
        m.record(
            f"{name} names",
            [cls.__name__, cls.__qualname__, cls.__module__.split(".")[-1]],
        )


@scenario
def scn_protocol_flags_and_errors(m, out):
    types = m.imp("types")
    for name in PROTOCOLS:
        cls = getattr(types, name)
        m.record(
            f"{name} flags",
            [
                cls._is_protocol,
                getattr(cls, "_is_runtime_protocol", False),
                sorted(cls.__abstractmethods__),
                list(cls.__parameters__),
            ],
        )
        m.attempt(f"{name}()", cls)
        m.attempt(f"{name}(1)", cls, 1)
        try:
            cls[int]
        except TypeError as error:
            # The message holds the class repr, whose root package is the one renamed.
            m.record(f"{name}[int]", str(error).replace(f"'{m.name}.", "'pptx."))
        m.record(f"{name} hash is identity", hash(cls) == object.__hash__(cls))
        # DIV-220: on 3.9 `typing.Protocol` answers isinstance (and after it issubclass) where
        # `typing_extensions` raises; before 3.12 it keeps no `__protocol_attrs__`.
        m.attempt(f"issubclass {name}", issubclass, int, cls)
        if sys.version_info >= (3, 10):
            m.attempt(f"isinstance {name}", isinstance, 1, cls)
            m.attempt(f"issubclass {name} after isinstance", issubclass, int, cls)
        if sys.version_info >= (3, 12):
            m.record(f"{name} attrs", sorted(cls.__protocol_attrs__))


@scenario
def scn_protocol_subclass_members(m, out):
    types = m.imp("types")

    class Extents(types.ProvidesExtents):
        pass

    class Parted(types.ProvidesPart):
        pass

    class Both(types.ProvidesExtents, types.ProvidesPart):
        height = 7

    extents, parted, both = Extents(), Parted(), Both()
    m.record("extents", [extents.height, extents.width])
    m.record("part", parted.part)
    m.record("override", [both.height, both.width, both.part])
    for cls in (Extents, Parted, Both):
        m.record(f"{cls.__name__} mro", [c.__name__ for c in cls.__mro__])
    m.record("own instance", [isinstance(extents, Extents), issubclass(Both, Both)])
    m.attempt("set height", setattr, extents, "height", 1)
    m.attempt("del part", delattr, parted, "part")


@scenario
def scn_protocol_member_kinds_and_docs(m, out):
    types = m.imp("types")
    for name, members in zip(PROTOCOLS, (("height", "width"), ("part",))):
        cls = getattr(types, name)
        m.record(f"{name} doc", cls.__doc__)
        for member in members:
            prop = inspect.getattr_static(cls, member)
            m.record(
                f"{name}.{member}",
                [
                    type(prop).__name__,
                    prop.fset,
                    prop.fdel,
                    prop.__doc__,
                    prop.fget.__name__,
                    prop.fget.__qualname__,
                    dict(prop.fget.__annotations__),
                    str(inspect.signature(prop.fget)),
                ],
            )
