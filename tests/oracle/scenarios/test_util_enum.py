"""Value types needing no package: the Length family, lazyproperty, every enum class, exceptions."""

import enum
import pickle

from tests.oracle.harness import scenario

LENGTHS = ("Length", "Inches", "Centipoints", "Cm", "Emu", "Mm", "Pt")
UNITS = ("inches", "centipoints", "cm", "emu", "mm", "pt")
ENUM_MODULES = ("action", "chart", "dml", "lang", "shapes", "text")


@scenario
def scn_length_family(m, out):
    util = m.imp("util")
    for name in LENGTHS:
        cls = getattr(util, name)
        m.record(f"{name}.__mro__", cls.__mro__)
        m.record(
            f"{name} constants",
            {k: v for k, v in vars(util.Length).items() if k.startswith("_EMUS")},
        )
        for arg in (0, 1, -1, 7, 1.5, -2.75, 2.54, 12700, 10**30, True, None, "x"):
            value = m.attempt(f"{name}({arg!r})", cls, arg)
            if value is None:
                continue
            for unit in UNITS:
                m.attempt(f"{name}({arg!r}).{unit}", getattr, value, unit)
            m.record(f"{name}({arg!r}) repr", repr(value))
            m.record(f"{name}({arg!r}) == int", value == int(value))
            m.record(f"{name}({arg!r}) hash", hash(value) == hash(int(value)))
            m.record(f"{name}({arg!r}) + 1", value + 1)
            m.record(f"{name}({arg!r}).emu is self", value.emu is value)
            m.attempt(
                f"{name}({arg!r}) pickled",
                lambda v: pickle.loads(pickle.dumps(v)),
                value,
            )
    m.attempt("Emu('12')", util.Emu, "12")
    m.attempt("Length('12')", util.Length, "12")
    m.attempt("Emu(inf)", util.Emu, float("inf"))
    m.attempt("Emu(nan)", util.Emu, float("nan"))
    m.attempt("Pt(inf)", util.Pt, float("inf"))
    m.attempt("Length()", util.Length)
    m.attempt("Inches(1, 2)", util.Inches, 1, 2)
    m.attempt("Emu(Pt(1))", util.Emu, util.Pt(1))
    m.relate("Pt(1) vs Emu(12700)", util.Pt(1), util.Emu(12700))
    return util.Inches(1).cm


@scenario
def scn_lazyproperty(m, out):
    util = m.imp("util")
    calls = []

    class Host:
        @util.lazyproperty
        def thing(self):
            """The thing."""
            calls.append("thing")
            return ["value", len(calls)]

        @util.lazyproperty
        def nothing(self):
            calls.append("nothing")

    host = Host()
    m.record("descriptor type", type(Host.__dict__["thing"]))
    m.record("class access is descriptor", Host.thing is Host.__dict__["thing"])
    m.record("__name__", Host.thing.__name__)
    m.record("__doc__", Host.thing.__doc__)
    m.record("__wrapped__ name", Host.thing.__wrapped__.__name__)
    m.record("first", host.thing)
    m.record("second", host.thing)
    m.record("same object", host.thing is host.thing)
    m.record("instance dict", sorted(host.__dict__))
    m.attempt("set", setattr, host, "thing", 1)
    m.attempt("delete", delattr, host, "thing")
    m.record("None is not cached", (host.nothing, host.nothing))
    m.record("calls", list(calls))
    m.record("other instance", Host().thing)
    m.attempt("__get__ None", Host.__dict__["thing"].__get__, None, Host)
    m.attempt("__set__ direct", Host.__dict__["thing"].__set__, host, 2)
    m.attempt("wrap non-function", util.lazyproperty, 3)
    m.record("Generic subscript", util.lazyproperty[int].__origin__)
    return calls


def _enum_classes(module):
    return sorted(
        (name, obj)
        for name, obj in vars(module).items()
        if isinstance(obj, type) and issubclass(obj, enum.Enum)
    )


def _member_records(m, cls, label):
    m.record(f"{label} names", list(cls.__members__))
    m.record(f"{label} canonical", [x.name for x in cls])
    for name, member in cls.__members__.items():
        key = f"{label}.{name}"
        m.record(key, member)
        m.record(f"{key} str", str(member))
        m.record(f"{key} repr", repr(member))
        m.record(f"{key} doc", member.__doc__)
        m.record(f"{key} is canonical", cls[name] is getattr(cls, member.name))
        m.record(f"{key} lookup", cls(member.value) is member)
        if hasattr(cls, "from_xml"):
            xml = member.xml_value
            m.attempt(f"{key} to_xml", cls.to_xml, member)
            m.attempt(f"{key} to_xml(int)", cls.to_xml, int(member))
            m.attempt(f"{key} from_xml", cls.from_xml, xml)
            m.attempt(f"{key} validate", cls.validate, member)


@scenario
def scn_enum_members_aliases_xml(m, out):
    base = m.imp("enum.base")
    m.record("enum package", m.imp("enum"))
    m.record("BaseEnum mro", base.BaseEnum.__mro__)
    m.record("BaseXmlEnum mro", base.BaseXmlEnum.__mro__)
    m.attempt("BaseXmlEnum.from_xml", base.BaseXmlEnum.from_xml, "x")
    for module_name in ENUM_MODULES:
        module = m.imp(f"enum.{module_name}")
        classes = _enum_classes(module)
        m.record(f"{module_name} names", [name for name, _ in classes])
        for name, cls in classes:
            label = f"{module_name}.{name}"
            m.record(label, cls)
            if cls.__name__ != name:
                m.record(f"{label} alias of", cls.__name__)
                continue
            m.record(f"{label} mro", cls.__mro__)
            m.record(f"{label} doc", cls.__doc__)
            _member_records(m, cls, label)
            m.attempt(f"{label}(10**6)", cls, 10**6)
            m.attempt(f"{label}('TOP')", cls, "TOP")
            if hasattr(cls, "from_xml"):
                m.attempt(f"{label}.from_xml('')", cls.from_xml, "")
                m.attempt(f"{label}.from_xml(None)", cls.from_xml, None)
                m.attempt(f"{label}.from_xml('no-such')", cls.from_xml, "no-such")
                m.attempt(f"{label}.to_xml(10**6)", cls.to_xml, 10**6)
                m.attempt(f"{label}.validate(10**6)", cls.validate, 10**6)
                m.attempt(f"{label}.validate('x')", cls.validate, "x")
    shapes = m.imp("enum.shapes")
    for member in shapes.PROG_ID:
        for attr in ("value", "progId", "icon_filename", "width", "height"):
            m.record(f"PROG_ID.{member.name}.{attr}", getattr(member, attr))
        m.record(
            f"PROG_ID.{member.name} isinstance", isinstance(member, shapes.PROG_ID)
        )
    m.attempt("PROG_ID('docx')", shapes.PROG_ID, "docx")
    m.record("PROG_ID('XLSX')", shapes.PROG_ID("XLSX"))
    m.record("XLSX is PROG_ID member", isinstance("XLSX", shapes.PROG_ID))
    m.relate("MSO_ANCHOR.TOP vs 1", m.imp("enum.text").MSO_ANCHOR.TOP, 1)
    m.attempt(
        "pickled",
        lambda v: pickle.loads(pickle.dumps(v)) is v,
        m.imp("enum.text").MSO_ANCHOR.TOP,
    )
    return len(list(m.imp("enum.lang").MSO_LANGUAGE_ID))


@scenario
def scn_enum_docs_page(m, out):
    base = m.imp("enum.base")
    cls = m.imp("enum.action").PP_ACTION_TYPE
    clsdict = {
        "__doc__": cls.__doc__,
        "__members__": list(cls),
        "__ms_name__": "PpActionType",
    }
    m.record("page", base.DocsPageFormatter("PP_ACTION_TYPE", clsdict).page_str)
    del clsdict["__doc__"]
    m.record("no doc", base.DocsPageFormatter("PP_ACTION_TYPE", clsdict).page_str)
    clsdict["__doc__"] = None
    m.record("doc None", base.DocsPageFormatter("PP_ACTION_TYPE", clsdict).page_str)
    del clsdict["__ms_name__"]
    m.attempt("no ms name", lambda: base.DocsPageFormatter("X", clsdict).page_str)


@scenario
def scn_exceptions(m, out):
    exc = m.imp("exc")
    m.record("pptx.exceptions is pptx.exc", m.root.exceptions is exc)
    m.record("import alias", m.imp("exceptions") is exc)
    m.record("module", exc)
    for name in ("PythonPptxError", "PackageNotFoundError", "InvalidXmlError"):
        cls = getattr(exc, name)
        m.record(f"{name} mro", cls.__mro__)
        m.record(f"{name} doc", cls.__doc__)
        m.record(f"{name}('x')", cls("x"))
        m.record(f"{name}() str", str(cls()))
        m.record(f"{name}(1, 2) args", cls(1, 2).args)

        def boom(cls=cls):
            raise cls("boom")

        m.attempt(f"raise {name}", boom)
    return sorted(n for n in vars(exc) if not n.startswith("__"))
