"""`public.json`: the frozen Python surface of python-pptx 1.0.2."""

from __future__ import annotations

import ast
import collections.abc as cabc
import enum
import fnmatch
import importlib
import inspect
import itertools
import pathlib
import re
import sys
import types
import warnings
from collections import deque
from dataclasses import dataclass, field

from .common import REPO, ContractError, assign_owners, jsonable, short_hash

CORPUS = REPO / "tests" / "corpus" / "upstream"
INSTANCES_PER_CLASS = 12
ITEMS_PER_COLLECTION = 40
PROTOCOL_DUNDERS = (
    "__bool__",
    "__call__",
    "__contains__",
    "__delitem__",
    "__enter__",
    "__eq__",
    "__exit__",
    "__float__",
    "__get__",
    "__getitem__",
    "__hash__",
    "__index__",
    "__int__",
    "__iter__",
    "__len__",
    "__ne__",
    "__repr__",
    "__reversed__",
    "__set__",
    "__setitem__",
    "__str__",
)
GETTER_ERRORS = (
    AttributeError,
    IndexError,
    KeyError,
    LookupError,
    NotImplementedError,
    TypeError,
    ValueError,
)
ABCS = (
    ("MutableMapping", cabc.MutableMapping),
    ("Mapping", cabc.Mapping),
    ("MutableSequence", cabc.MutableSequence),
    ("Sequence", cabc.Sequence),
    ("Iterable", cabc.Iterable),
    ("Sized", cabc.Sized),
    ("Container", cabc.Container),
    ("Hashable", cabc.Hashable),
)
ANNOTATION_ONLY = "annotation-only declaration: typing information, no runtime member"
TOKEN = re.compile(r"\b_?[A-Za-z]\w*\b")


def qualified(obj) -> str:
    return f"{obj.__module__}.{obj.__qualname__}"


def is_private(name: str) -> bool:
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def in_scope_module(name: str) -> bool:
    return name.startswith("pptx") and not name.startswith(
        ("pptx.oxml", "pptx.opc.oxml")
    )


@dataclass
class Module:
    name: str
    rel: str
    tree: ast.Module
    is_package: bool
    defs: dict[str, ast.stmt] = field(default_factory=dict)


@dataclass
class Exclusions:
    modules: list[dict]
    names: list[dict]
    fallback: list[dict]

    @staticmethod
    def _hit(section, rules, row_id):
        for index, rule in enumerate(rules):
            if row_id in rule.get("except", ()):
                continue
            if fnmatch.fnmatchcase(row_id, rule["match"]):
                return {"reason": rule["reason"], "by": f"{section}[{index}]"}
        return None

    def module(self, name):
        return self._hit("module", self.modules, name)

    def name(self, row_id):
        return self._hit("name", self.names, row_id)

    def fallback_reason(self, row_id):
        return self._hit("fallback", self.fallback, row_id)


def module_name(rel: pathlib.PurePosixPath) -> str:
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def is_type_checking(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"
    )


def target_names(target: ast.expr):
    if isinstance(target, ast.Name):
        yield target.id
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            yield from target_names(elt)


def body_defs(body: list[ast.stmt]) -> dict[str, ast.stmt]:
    out: dict[str, ast.stmt] = {}

    def visit(stmts):
        for node in stmts:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                out.setdefault(node.name, node)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    for name in target_names(target):
                        out.setdefault(name, node)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                out.setdefault(node.target.id, node)
            elif isinstance(node, ast.If) and not is_type_checking(node):
                visit(node.body)
                visit(node.orelse)
            elif isinstance(node, ast.Try):
                visit(node.body)
                for handler in node.handlers:
                    visit(handler.body)
                visit(node.orelse)
                visit(node.finalbody)

    visit(body)
    return out


def instance_attrs(cls_node: ast.ClassDef) -> dict[str, int]:
    found: dict[str, int] = {}
    for node in cls_node.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for sub in ast.walk(node):
            targets = []
            if isinstance(sub, ast.Assign):
                targets = sub.targets
            elif isinstance(sub, (ast.AugAssign, ast.AnnAssign)):
                targets = [sub.target]
            for target in targets:
                for elt in getattr(target, "elts", [target]):
                    if (
                        isinstance(elt, ast.Attribute)
                        and isinstance(elt.value, ast.Name)
                        and elt.value.id == "self"
                    ):
                        found.setdefault(elt.attr, elt.lineno)
    return found


def load_modules(src: pathlib.Path) -> dict[str, Module]:
    modules = {}
    for path in sorted((src / "pptx").rglob("*.py")):
        rel = pathlib.PurePosixPath(path.relative_to(src).as_posix())
        tree = ast.parse(path.read_text("utf-8"))
        name = module_name(rel)
        modules[name] = Module(
            name=name,
            rel=f"src/{rel}",
            tree=tree,
            is_package=rel.name == "__init__.py",
            defs=body_defs(tree.body),
        )
    return modules


def annotation_text(annotation) -> str | None:
    if annotation is inspect.Parameter.empty:
        return None
    if isinstance(annotation, str):
        return annotation
    return inspect.formatannotation(annotation)


def signature_of(obj) -> dict | None:
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError):
        return None
    params = []
    for param in sig.parameters.values():
        entry = {"name": param.name, "kind": param.kind.name}
        if param.default is not inspect.Parameter.empty:
            entry["default"] = jsonable(param.default)
        text = annotation_text(param.annotation)
        if text is not None:
            entry["annotation"] = text
        params.append(entry)
    return {"params": params, "return": annotation_text(sig.return_annotation)}


def defining_class(cls, name):
    for klass in cls.__mro__:
        if klass is object:
            continue
        if name in klass.__dict__:
            return klass
    return None


def class_facts(cls) -> dict:
    eq_owner = defining_class(cls, "__eq__")
    if cls.__hash__ is None:
        hash_policy = "unhashable"
    else:
        owner = defining_class(cls, "__hash__")
        hash_policy = "identity" if owner is None else qualified(owner)
    protocols = sorted(
        d for d in PROTOCOL_DUNDERS if defining_class(cls, d) is not None
    )
    abcs = []
    for label, abc in ABCS:
        try:
            if issubclass(cls, abc):
                abcs.append(label)
        except TypeError:
            pass
    return {
        "bases": [qualified(b) for b in cls.__bases__],
        "mro": [qualified(k) for k in cls.__mro__],
        "eq": "identity" if eq_owner is None else qualified(eq_owner),
        "hash": hash_policy,
        "protocols": protocols,
        "abcs": abcs,
        "metaclass": qualified(type(cls)),
    }


def member_facts(cls, name):
    from pptx.util import lazyproperty

    raw = cls.__dict__[name]
    facts: dict = {}
    if isinstance(cls, enum.EnumMeta) and name in cls.__members__:
        member = cls.__members__[name]
        facts["kind"] = "enum-member"
        facts["value"] = jsonable(member.value)
        if member.name != name:
            facts["alias_of"] = member.name
        xml_value = getattr(member, "xml_value", None)
        if xml_value is not None:
            facts["xml_value"] = xml_value
        facts["doc_hash"] = short_hash(getattr(member, "__doc__", None))
        return facts
    func = None
    if isinstance(raw, lazyproperty):
        facts["kind"] = "lazyproperty"
        func = raw._fget
    elif isinstance(raw, property):
        facts["kind"] = "property-rw" if raw.fset is not None else "property-ro"
        func = raw.fget
        if raw.fset is not None:
            facts["setter"] = signature_of(raw.fset)
        if raw.fdel is not None:
            facts["deleter"] = True
    elif isinstance(raw, staticmethod):
        facts["kind"] = "staticmethod"
        func = raw.__func__
    elif isinstance(raw, classmethod):
        facts["kind"] = "classmethod"
        func = raw.__func__
    elif isinstance(raw, types.FunctionType):
        facts["kind"] = "method"
        func = raw
    elif isinstance(raw, type):
        facts["kind"] = "class"
        facts["value"] = {"class": qualified(raw)}
    else:
        facts["kind"] = "attribute"
        facts["value"] = jsonable(raw)
    if func is not None:
        facts["signature"] = signature_of(func)
        facts["doc_hash"] = short_hash(func.__doc__)
    return facts


def proxy_class(cls) -> bool:
    return isinstance(cls, type) and in_scope_module(getattr(cls, "__module__", ""))


def data_descriptor_names(cls) -> list[str]:
    from pptx.util import lazyproperty

    names = set()
    for klass in cls.__mro__:
        for name, raw in vars(klass).items():
            if not name.startswith("_") and isinstance(raw, (property, lazyproperty)):
                names.add(name)
    return sorted(names)


def walk(roots: list, label: str, found: dict[type, str]) -> None:
    counts: dict[type, int] = {}
    seen: set[int] = set()
    keep_alive = []
    queue = deque()

    def enqueue(value):
        if isinstance(value, (tuple, list)) and not proxy_class(type(value)):
            for item in itertools.islice(value, ITEMS_PER_COLLECTION):
                enqueue(item)
        elif proxy_class(type(value)) and id(value) not in seen:
            seen.add(id(value))
            keep_alive.append(value)
            queue.append(value)

    for root in roots:
        enqueue(root)
    while queue:
        obj = queue.popleft()
        cls = type(obj)
        if counts.get(cls, 0) >= INSTANCES_PER_CLASS:
            continue
        counts[cls] = counts.get(cls, 0) + 1
        found.setdefault(cls, label)
        if isinstance(obj, (enum.Enum, str, int, float)):
            continue
        for name in data_descriptor_names(cls):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    value = getattr(obj, name)
            except GETTER_ERRORS:
                value = None
            enqueue(value)
        try:
            if isinstance(obj, cabc.Mapping):
                items = list(itertools.islice(obj.values(), ITEMS_PER_COLLECTION))
            elif defining_class(cls, "__iter__") or defining_class(cls, "__getitem__"):
                items = list(itertools.islice(iter(obj), ITEMS_PER_COLLECTION))
            else:
                items = []
        except GETTER_ERRORS:
            items = []
        for item in items:
            enqueue(item)


def built_objects() -> list:
    """Objects only public calls produce: chart XML writers, gradient stops, new shapes."""
    from pptx import Presentation
    from pptx.chart.data import BubbleChartData, CategoryChartData, XyChartData
    from pptx.chart.xmlwriter import ChartXmlWriter, SeriesXmlRewriterFactory
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
    from pptx.util import Inches

    category = CategoryChartData()
    category.categories = ["a", "b"]
    category.add_series("s", (1, 2))
    xy = XyChartData()
    xy.add_series("s").add_data_point(1, 2)
    bubble = BubbleChartData()
    bubble.add_series("s").add_data_point(1, 2, 3)

    objects: list = [category, xy, bubble]
    for chart_type in XL_CHART_TYPE:
        name = chart_type.name
        data = bubble if "BUBBLE" in name else xy if name.startswith("XY") else category
        for factory in (ChartXmlWriter, SeriesXmlRewriterFactory):
            try:
                objects.append(factory(chart_type, data))
            except NotImplementedError:
                continue

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    one = Inches(1)
    for setup in ("gradient", "patterned", "solid", "background"):
        shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, one, one)
        getattr(shape.fill, setup)()
        objects.append(shape)
    freeform = slide.shapes.build_freeform(0, 0)
    freeform.add_line_segments([(10, 10), (20, 0)], close=True)
    freeform.move_to(30, 30)
    freeform.add_line_segments([(40, 40)], close=False)
    textbox = slide.shapes.add_textbox(0, 0, one, one)
    textbox.text_frame.paragraphs[0].add_run().hyperlink.address = "https://example.com"
    objects += [
        prs,
        textbox,
        slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, 0, 0, one, one),
        slide.shapes.add_group_shape(),
        freeform,
        slide.shapes.add_table(2, 2, 0, 0, one, one),
        slide.shapes.add_chart(XL_CHART_TYPE.LINE_MARKERS, 0, 0, one, one, category),
        slide.shapes.add_chart(XL_CHART_TYPE.BUBBLE, 0, 0, one, one, bubble),
        slide.notes_slide,
    ]
    return objects


def walk_corpus() -> dict[type, str]:
    import pptx

    found: dict[type, str] = {}
    decks = sorted(CORPUS.glob("*.ppt[xm]"))
    if not decks:
        raise ContractError(f"no corpus decks under {CORPUS}")
    for deck in decks:
        walk([pptx.Presentation(str(deck))], deck.name, found)
    walk(built_objects(), "built", found)
    return found


class Builder:
    def __init__(self, modules, exclusions, allowlist, evidence):
        self.modules = modules
        self.exclusions = exclusions
        self.allowlist = set(allowlist)
        self.evidence = evidence
        self.rows: dict[str, dict] = {}
        self.excluded: dict[str, dict] = {}
        self.unclassified: list[str] = []
        self.runtime: dict[str, types.ModuleType] = {}
        self.reach: dict[str, str] = {}

    def scope(self):
        for name in self.modules:
            reason = self.exclusions.module(name)
            if reason:
                self.excluded[name] = reason
                continue
            self.runtime[name] = importlib.import_module(name)

    def class_node(self, cls) -> ast.ClassDef | None:
        module = self.modules.get(cls.__module__)
        if module is None or "." in cls.__qualname__:
            return None
        node = module.defs.get(cls.__name__)
        return node if isinstance(node, ast.ClassDef) else None

    def location(self, module_name, node) -> str:
        return f"{self.modules[module_name].rel}:{node.lineno}"

    def private_class_targets(self, cls) -> set[type]:
        """Private in-scope classes named by return annotations of `cls` members."""
        module = self.runtime.get(cls.__module__)
        out = set()
        for raw in vars(cls).values():
            func = getattr(raw, "fget", None) or getattr(raw, "_fget", None)
            func = func or getattr(raw, "__func__", None) or raw
            ann = getattr(func, "__annotations__", None)
            if not isinstance(ann, dict) or "return" not in ann:
                continue
            text = annotation_text(ann["return"]) or ""
            for token in TOKEN.findall(text):
                target = getattr(module, token, None)
                if (
                    is_private(token)
                    and isinstance(target, type)
                    and in_scope_module(target.__module__)
                ):
                    out.add(target)
        return out

    def kept_classes(self, walked: dict[type, str]) -> dict[type, str]:
        kept: dict[type, str] = {}
        for name, module in self.runtime.items():
            for def_name, node in self.modules[name].defs.items():
                if isinstance(node, ast.ClassDef) and not def_name.startswith("_"):
                    cls = getattr(module, def_name, None)
                    if isinstance(cls, type) and cls.__module__ == name:
                        kept.setdefault(cls, "public")
        for cls, deck in walked.items():
            if cls.__module__ in self.runtime:
                kept.setdefault(cls, f"walk:{deck}")
        for member_id in sorted(self.allowlist):
            owner_id, _, _ = member_id.rpartition(".")
            mod_name, _, cls_name = owner_id.rpartition(".")
            cls = getattr(self.runtime.get(mod_name), cls_name, None)
            if isinstance(cls, type):
                kept.setdefault(cls, f"allowlist:{member_id}")
        pending = list(kept)
        while pending:
            cls = pending.pop()
            extra = [(k, f"base-of:{qualified(cls)}") for k in cls.__mro__[1:]]
            targets = sorted(self.private_class_targets(cls), key=qualified)
            extra += [(k, f"returned-by:{qualified(cls)}") for k in targets]
            for klass, why in extra:
                if klass not in kept and klass.__module__ in self.runtime:
                    kept[klass] = why
                    pending.append(klass)
        return kept

    def add(self, row_id, row, private_ok=False):
        explicit = self.exclusions.name(row_id)
        if explicit:
            self.excluded[row_id] = explicit
            return False
        last = row_id.rsplit(".", 1)[-1]
        if is_private(last) and not private_ok and row_id not in self.allowlist:
            self.exclude_fallback(row_id)
            return False
        row["id"] = row_id
        row.setdefault("import_path", row_id)
        row["evidence"] = sorted(self.evidence.get(row_id, []))
        self.rows[row_id] = row
        return True

    def exclude_fallback(self, row_id):
        reason = self.exclusions.name(row_id) or self.exclusions.fallback_reason(row_id)
        if reason:
            self.excluded[row_id] = reason
        else:
            self.unclassified.append(row_id)

    def build(self) -> None:
        self.scope()
        walked = walk_corpus()
        kept = self.kept_classes(walked)
        self.reach = {qualified(c): why for c, why in kept.items()}
        for name in sorted(self.runtime):
            self.module_rows(name, kept)
        for cls in sorted(kept, key=qualified):
            self.class_rows(cls)
        missing = sorted(self.allowlist - set(self.rows))
        if missing:
            raise ContractError(f"allowlisted members with no candidate: {missing}")
        if self.unclassified:
            listing = "\n  ".join(sorted(self.unclassified)[:60])
            raise ContractError(
                f"{len(self.unclassified)} candidates neither kept nor excluded:\n  {listing}"
            )

    def module_rows(self, name, kept):
        module = self.modules[name]
        live = self.runtime[name]
        self.add(
            name,
            {
                "kind": "module",
                "defining_path": name,
                "defined_at": f"{module.rel}:1",
                "doc_hash": short_hash(live.__doc__),
                "package": module.is_package,
            },
        )
        for def_name in sorted(module.defs):
            node = module.defs[def_name]
            row_id = f"{name}.{def_name}"
            value = getattr(live, def_name, None)
            row = {"defining_path": row_id, "defined_at": self.location(name, node)}
            if isinstance(node, ast.ClassDef):
                if value in kept:
                    continue
                self.exclude_fallback(row_id)
                continue
            if isinstance(value, type) and in_scope_module(value.__module__):
                row.update(kind="alias", target=qualified(value))
            elif isinstance(value, types.FunctionType):
                row.update(
                    kind="function",
                    signature=signature_of(value),
                    doc_hash=short_hash(value.__doc__),
                )
            elif isinstance(value, types.ModuleType):
                row.update(kind="module-alias", target=value.__name__)
            else:
                row.update(kind="constant", value=jsonable(value))
            self.add(row_id, row)
        if module.is_package:
            self.package_aliases(name, live)

    def package_aliases(self, name, live):
        for attr in sorted(vars(live)):
            if attr.startswith("__") or attr in self.modules[name].defs:
                continue
            value = getattr(live, attr)
            row_id = f"{name}.{attr}"
            if isinstance(value, types.ModuleType):
                if value.__name__ == row_id:
                    continue
                target = value.__name__
                kind = "module-alias"
            elif isinstance(value, (type, types.FunctionType)):
                target = qualified(value)
                kind = "alias"
            else:
                self.exclude_fallback(row_id)
                continue
            self.add(row_id, {"kind": kind, "target": target, "defining_path": target})
        for mod_name, value in sorted(sys.modules.items()):
            if (
                mod_name.startswith(name + ".")
                and mod_name.count(".") == name.count(".") + 1
                and value is not None
                and value.__name__ != mod_name
                and mod_name not in self.rows
            ):
                self.add(
                    mod_name,
                    {
                        "kind": "module-alias",
                        "target": value.__name__,
                        "defining_path": value.__name__,
                    },
                )

    def class_rows(self, cls):
        cls_id = qualified(cls)
        node = self.class_node(cls)
        if node is None:
            raise ContractError(f"no source for kept class {cls_id}")
        row = {
            "kind": "class",
            "defining_path": cls_id,
            "defined_at": self.location(cls.__module__, node),
            "signature": None if issubclass(cls, enum.Enum) else signature_of(cls),
            "doc_hash": short_hash(cls.__doc__),
            "reached_by": self.reach[cls_id],
        }
        row.update(class_facts(cls))
        if not self.add(cls_id, row, private_ok=True):
            return
        members = body_defs(node.body)
        for member in sorted(members):
            member_id = f"{cls_id}.{member}"
            if member not in cls.__dict__:
                decl = members[member]
                if isinstance(decl, ast.AnnAssign) and decl.value is None:
                    self.excluded[member_id] = {
                        "reason": ANNOTATION_ONLY,
                        "by": "annotation-only",
                    }
                else:
                    self.exclude_fallback(member_id)
                continue
            facts = member_facts(cls, member)
            facts["defining_path"] = member_id
            facts["defined_at"] = self.location(cls.__module__, members[member])
            self.add(member_id, facts)
        for attr, line in sorted(instance_attrs(node).items()):
            if attr in members or inspect.getattr_static(cls, attr, None) is not None:
                continue
            self.add(
                f"{cls_id}.{attr}",
                {
                    "kind": "instance-attribute",
                    "defining_path": f"{cls_id}.{attr}",
                    "defined_at": f"{self.modules[cls.__module__].rel}:{line}",
                },
            )


def build_public(src, exclusions_doc, owners, allowlist, evidence) -> dict:
    modules = load_modules(src)
    exclusions = Exclusions(
        modules=exclusions_doc.get("module", []),
        names=exclusions_doc.get("name", []),
        fallback=exclusions_doc.get("fallback", []),
    )
    builder = Builder(modules, exclusions, allowlist, evidence)
    builder.build()
    unknown_evidence = sorted(set(evidence) - set(builder.rows))
    if unknown_evidence:
        raise ContractError(f"evidence.toml names unknown rows: {unknown_evidence}")
    rows = [builder.rows[k] for k in sorted(builder.rows)]
    assign_owners("public", owners["public"], rows)
    classified = {m for m in modules if m in builder.runtime or m in builder.excluded}
    if classified != set(modules):
        raise ContractError(
            f"unclassified modules: {sorted(set(modules) - classified)}"
        )
    return {
        "meta": {
            "upstream": "python-pptx 1.0.2",
            "modules": len(modules),
            "modules_in_scope": sorted(builder.runtime),
            "row_count": len(rows),
            "walked_decks": len(list(CORPUS.glob("*.ppt[xm]"))),
        },
        "rows": rows,
        "excluded": dict(sorted(builder.excluded.items())),
    }
