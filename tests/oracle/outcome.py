"""Outcome encoding (worker side) and comparison (parent side).

Standard library only at import: the worker interpreters load this module. Saved packages
are compared by T05's `tests.oracle.canon` (lxml, openpyxl), imported in the parent on use.

The encoder decides what a value is from `type(value)` and class-level attributes alone. It
reads instance state only of value types (builtins and their subclasses, enum members,
datetimes, exceptions); any other object is recorded as its exact type plus an identity
reference, so encoding never runs library code on a returned proxy.
"""

from __future__ import annotations

import base64
import datetime as dt
import enum
import hashlib
import importlib.util
import io
import json
import posixpath
import re
import sys
import types
import zipfile
from dataclasses import dataclass, field
from xml.etree import ElementTree

CLOCK = "<clock>"
ADDRESS = re.compile(r"(?<= at )0x[0-9a-fA-F]+(?=>)")
CORE_PROPERTIES_REL = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
CORE_STAMP = re.compile(
    rb"(<(?:[\w.-]+:)?(?:created|modified)\b[^>]*>)"
    rb"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)(Z|[+-]\d\d:\d\d)?(<)"
)
_STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"builtins"}

_VALUE_BASES = (
    (int, "int", int.__int__),
    (float, "float", float.__float__),
    (
        complex,
        "complex",
        lambda v: complex(complex.real.__get__(v), complex.imag.__get__(v)),
    ),
    (str, "str", str.__str__),
    (bytes, "bytes", lambda v: bytes.__getitem__(v, slice(None))),
    (bytearray, "bytearray", lambda v: bytes(memoryview(v))),
    (tuple, "tuple", lambda v: tuple.__getitem__(v, slice(None))),
    (list, "list", lambda v: list.__getitem__(v, slice(None))),
    (dict, "dict", lambda v: dict(dict.items(v))),
    (frozenset, "frozenset", lambda v: frozenset(frozenset.__iter__(v))),
    (set, "set", lambda v: set(set.__iter__(v))),
)


class HarnessError(Exception):
    """The harness itself could not produce a trustworthy outcome."""


class HarnessFault(BaseException):
    """A harness defect inside a worker job; scenario code cannot catch it as Exception."""


def _class_attr(cls: type, name: str):
    return type.__getattribute__(cls, name)


def _utc_naive(value: dt.datetime) -> dt.datetime:
    if value.tzinfo is not None:
        value = value.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return value


def in_window(stamp: dt.datetime, window: tuple[dt.datetime, dt.datetime]) -> bool:
    """`window` is [start floored to the second, end rounded up to the second], naive UTC."""
    return window[0] <= _utc_naive(stamp) <= window[1]


def window_start() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None, microsecond=0)


def window_end() -> dt.datetime:
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    return now.replace(microsecond=0) + dt.timedelta(seconds=1)


class Encoder:
    def __init__(self, root: str, paths: dict[str, str], started: dt.datetime):
        self.root = root
        self.paths = sorted(paths.items(), key=lambda kv: -len(kv[0]))
        self.started = started
        self.refs: dict[int, int] = {}
        self.keep: list = []
        self._active: set[int] = set()
        self._clock = False

    def module(self, name: str) -> str:
        if name == self.root or name.startswith(self.root + "."):
            return "pptx" + name[len(self.root) :]
        return name

    def qual(self, cls: type) -> str:
        return f"{self.module(_class_attr(cls, '__module__'))}.{_class_attr(cls, '__qualname__')}"

    def text(self, value: str, message: bool = False) -> str:
        for raw, token in self.paths:
            value = value.replace(raw, token)
        return ADDRESS.sub("0x?", value) if message else value

    def clock_stamp(self, value: dt.datetime) -> dict:
        """A nominated clock value inside the job window, keeping its format visible."""
        encoded = {"t": "datetime", "v": value.isoformat()}
        if in_window(value, (self.started, window_end())):
            encoded = {
                "t": "datetime",
                "v": CLOCK,
                "utcoffset": str(value.utcoffset()),
                "microsecond_set": value.microsecond != 0,
            }
        return encoded

    def encode(self, value, message: bool = False):
        try:
            return self._encode(value, message)
        except HarnessFault:
            raise
        except Exception as exc:
            raise HarnessFault(f"cannot encode a {type(value)!r}") from exc

    def encode_clock(self, value):
        """Like `encode`, but a datetime written inside the job window becomes `<clock>`."""
        self._clock = True
        try:
            return self.encode(value)
        finally:
            self._clock = False

    def encode_with_context(self, exc: BaseException) -> dict:
        """Encode each exception in the implicit context chain, including cycles."""
        result = self.encode(exc)
        chain = []
        seen = {id(exc)}
        while (exc := BaseException.__context__.__get__(exc)) is not None:
            if id(exc) in seen:
                chain.append({"t": "cycle"})
                break
            seen.add(id(exc))
            chain.append(self.encode(exc))
        result["context"] = chain
        return result

    def _encode(self, value, message: bool = False):
        cls = type(value)
        if value is None:
            return {"t": "none"}
        if cls is bool:
            return {"t": "bool", "v": value}
        if cls is int:
            return {"t": "int", "v": value}
        if cls is float:
            return {"t": "float", "v": float.__repr__(value)}
        if cls is complex:
            return {"t": "complex", "v": complex.__repr__(value)}
        if cls is str:
            return {"t": "str", "v": self.text(value, message)}
        if cls in (bytes, bytearray):
            return {
                "t": cls.__name__,
                "len": len(value),
                "sha256": hashlib.sha256(value).hexdigest(),
            }
        if cls is dt.datetime and self._clock:
            return self.clock_stamp(value)
        if cls in (dt.datetime, dt.date, dt.time):
            return {"t": cls.__name__, "v": value.isoformat()}
        if cls in (dt.timedelta, dt.timezone):
            return {"t": cls.__name__, "v": repr(value)}
        if issubclass(cls, type):
            return {"t": "class", "name": self.qual(value)}
        if cls is types.ModuleType:
            return {
                "t": "module",
                "name": self.module(
                    types.ModuleType.__getattribute__(value, "__name__")
                ),
            }
        if issubclass(cls, BaseException):
            return self.exception(value)
        if cls in (list, tuple, dict, set, frozenset):
            return self.container(cls.__name__, value, message)
        if issubclass(cls, enum.Enum):
            return self.member(value)
        for base, name, extract in _VALUE_BASES:
            if issubclass(cls, base):
                return {
                    "t": "sub",
                    "type": self.qual(cls),
                    "base": name,
                    "v": self.encode(extract(value), message),
                }
        return self.ref(value)

    def is_value(self, value) -> bool:
        """True when rendering `value` (str/repr) cannot run library code."""
        cls = type(value)
        if value is None or cls in (bool, int, float, complex, str, bytes, bytearray):
            return True
        if cls in (list, tuple, set, frozenset):
            return all(self.is_value(v) for v in value)
        if cls is dict:
            return all(self.is_value(k) and self.is_value(v) for k, v in value.items())
        if cls in (dt.datetime, dt.date, dt.time, dt.timedelta) or issubclass(
            cls, enum.Enum
        ):
            return True
        for base, _, extract in _VALUE_BASES:
            if issubclass(cls, base):
                return self.is_value(extract(value))
        return False

    def ref(self, value) -> dict:
        key = id(value)
        if key not in self.refs:
            self.refs[key] = len(self.refs)
            self.keep.append(value)
        return {"t": "obj", "type": self.qual(type(value)), "ref": self.refs[key]}

    def container(self, kind: str, value, message: bool) -> dict:
        if id(value) in self._active:
            return {"t": "cycle"}
        self._active.add(id(value))
        try:
            if kind == "dict":
                items = [
                    [self.encode(k, message), self.encode(v, message)]
                    for k, v in value.items()
                ]
            else:
                items = [self.encode(item, message) for item in value]
                if kind in ("set", "frozenset"):
                    items.sort(key=lambda e: json.dumps(e, sort_keys=True))
        finally:
            self._active.discard(id(value))
        return {"t": kind, "items": items}

    def member(self, value: enum.Enum) -> dict:
        state = object.__getattribute__(value, "__dict__")
        extra = {
            k: self.encode(v)
            for k, v in sorted(state.items())
            if not k.startswith("_") and k not in ("name", "value")
        }
        return {
            "t": "enum",
            "type": self.qual(type(value)),
            "name": state.get("_name_"),
            "value": self.encode(state.get("_value_")),
            "attrs": extra,
        }

    def exception(self, exc: BaseException) -> dict:
        cls = type(exc)
        mro = _class_attr(cls, "__mro__")
        top = _class_attr(cls, "__module__").split(".")[0]
        args = BaseException.args.__get__(exc)
        if not all(self.is_value(a) for a in args):
            message = "<not rendered: args hold library objects>"
        else:
            try:
                message = self.text(str(exc), message=True)
            except Exception as err:  # noqa: BLE001
                message = f"<str() raised {type(err).__qualname__}>"
        cause = BaseException.__cause__.__get__(exc)
        return {
            "t": "exc",
            "type": self.qual(cls),
            "name": _class_attr(cls, "__qualname__"),
            "foreign": top not in _STDLIB and top != self.root.split(".")[0],
            "mro": [self.qual(c) for c in mro],
            "builtin_bases": [
                _class_attr(c, "__qualname__")
                for c in mro
                if _class_attr(c, "__module__") == "builtins"
            ],
            "args": [self.encode(a, message=True) for a in args],
            "msg": message,
            "cause": None if cause is None else self.qual(type(cause)),
        }


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


@dataclass
class Outcome:
    status: str = "ok"
    results: list = field(default_factory=list)
    trace: list = field(default_factory=list)
    artifacts: dict = field(default_factory=dict)
    fixtures: dict = field(default_factory=dict)
    window: tuple = ()
    info: str = ""
    dirs: list = field(default_factory=list)
    deleted: list = field(default_factory=list)
    generated_workbooks: list = field(default_factory=list)
    stderr: str = ""

    @classmethod
    def from_json(cls, data: dict) -> Outcome:
        window = tuple(dt.datetime.fromisoformat(s) for s in data.get("window", ()))
        return cls(
            status=data.get("status", "ok"),
            results=data.get("results", []),
            trace=data.get("trace", []),
            artifacts={k: unb64(v) for k, v in data.get("artifacts", {}).items()},
            fixtures=data.get("fixtures", {}),
            window=window,
            info=data.get("info", ""),
            dirs=data.get("dirs", []),
            deleted=data.get("deleted", []),
            generated_workbooks=data.get("generated_workbooks", []),
            stderr=data.get("stderr", ""),
        )


CANON = "tests.oracle.canon"


def compare_saved(a: bytes, b: bytes, generated_workbooks=frozenset()) -> list[str]:
    """Saved-file comparison: equal bytes are equal; two ZIP packages go to T05's strict
    comparator; anything else is compared as exact bytes."""
    if a == b:
        return []
    if not (_is_zip(a) and _is_zip(b)):
        return [
            f"bytes differ ({len(a)} vs {len(b)} bytes, sha256 {_sha(a)} vs {_sha(b)})"
        ]
    canon = _canon()
    found = canon.compare(a, b, generated_workbooks=frozenset(generated_workbooks))
    return [str(d) for d in found]


def compare_workbooks(a: bytes, b: bytes) -> list[str]:
    """Workbooks the library generates carry its clock; compare their facts, not bytes."""
    if a == b:
        return []
    _canon()
    from tests.oracle.canon.compare import workbook_facts

    fa, fb = (
        json.loads(json.dumps(workbook_facts(x), sort_keys=True, default=repr))
        for x in (a, b)
    )
    return [f"workbook {d}" for d in diff_values(fa, fb)]


def _canon():
    if importlib.util.find_spec(CANON) is None:
        raise HarnessError(f"saved-package comparator {CANON} (T05) is missing")
    from tests.oracle import canon

    return canon


def _is_zip(data: bytes) -> bool:
    return zipfile.is_zipfile(io.BytesIO(data))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _core_member(z: zipfile.ZipFile) -> str | None:
    try:
        rels = ElementTree.fromstring(z.read("_rels/.rels"))
    except (KeyError, ElementTree.ParseError):
        return None
    for rel in rels:
        if (
            rel.get("Type") == CORE_PROPERTIES_REL
            and rel.get("TargetMode") != "External"
        ):
            return posixpath.normpath(rel.get("Target", "").lstrip("/"))
    return None


def _stamp_time(text: str, zone: str | None) -> dt.datetime:
    """Parse a W3CDTF stamp without fromisoformat, which rejects 1-2 digit fractions on 3.9/3.10."""
    date, _, clock = text.partition("T")
    seconds, _, fraction = clock.partition(".")
    stamp = dt.datetime(
        *map(int, date.split("-")),
        *map(int, seconds.split(":")),
        int(fraction[:6].ljust(6, "0")) if fraction else 0,
    )
    if zone and zone != "Z":
        hours, minutes = map(int, zone[1:].split(":"))
        offset = dt.timedelta(hours=hours, minutes=minutes)
        stamp = stamp.replace(tzinfo=dt.timezone(-offset if zone[0] == "-" else offset))
    return stamp


def normalize_clock(data: bytes, window: tuple) -> bytes:
    """Mask core-property `created`/`modified` stamps written inside `window`.

    Only the digits are replaced (by `#`), so a fraction, a `Z` or an offset written by one
    side and not the other stays visible to the comparator.
    """
    if not window or not _is_zip(data):
        return data

    def sub(match):
        if not in_window(
            _stamp_time(match.group(2).decode(), (match.group(3) or b"").decode()),
            window,
        ):
            return match.group(0)
        masked = re.sub(rb"\d", b"#", match.group(2))
        return match.group(1) + masked + (match.group(3) or b"") + match.group(4)

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            core = _core_member(z)
            if core is None or core not in z.namelist():
                return data
            members = [(info, z.read(info)) for info in z.infolist()]
    except (zipfile.BadZipFile, OSError, EOFError, ValueError, NotImplementedError):
        return data
    rewritten, changed = [], False
    for info, payload in members:
        new = CORE_STAMP.sub(sub, payload) if info.filename == core else payload
        changed |= new != payload
        rewritten.append((info, new))
    if not changed:
        return data
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info, payload in rewritten:
            z.writestr(info, payload)
    return buf.getvalue()


def diff_values(a, b, path: str = "") -> list[str]:
    """Structural difference of two encoded values; `a` is the oracle side."""
    if (
        isinstance(a, dict)
        and isinstance(b, dict)
        and a.get("t") == b.get("t") == "exc"
    ):
        out = []
        if a["foreign"]:
            keys = ("name", "builtin_bases")
            leaked = [c for c in b["mro"][1:] if c.startswith("pptx.")]
            if leaked:
                out.append(
                    f"{path}.mro: stand-in for foreign {a['type']} derives from {leaked}"
                )
        else:
            keys = ("type", "mro", "args", "msg", "cause")
        for key in keys:
            out += diff_values(a[key], b[key], f"{path}.{key}")
        if "context" in a or "context" in b:
            out += diff_values(a.get("context"), b.get("context"), f"{path}.context")
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                out.append(
                    f"{path}.{key}: {_short(a.get(key, '<absent>'))} != {_short(b.get(key, '<absent>'))}"
                )
            else:
                out += diff_values(a[key], b[key], f"{path}.{key}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        out = []
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} != {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            out += diff_values(x, y, f"{path}[{i}]")
        return out
    if a != b or type(a) is not type(b):
        return [f"{path}: {_short(a)} != {_short(b)}"]
    return []


def _short(value) -> str:
    text = json.dumps(value, sort_keys=True, default=str)
    return text if len(text) <= 300 else text[:297] + "..."


# DIV-325 records the complete stderr for this scenario with Pillow 11.3.0 and 13.0.0.
_DIV_325_CASE = (
    "scenario:tests.oracle.scenarios.test_parts_image:scn_bad_and_unsupported_images"
)
_DIV_325_STDERR = frozenset(
    f"PIL/TiffImagePlugin.py:{line}: UserWarning: Corrupt EXIF data.  "
    "Expecting to read 12 bytes but only got 2. \n"
    for line in (950, 982)
)


def compare(
    oracle: Outcome, candidate: Outcome, *, case_key: str | None = None
) -> list[str]:
    shared = oracle.fixtures.keys() & candidate.fixtures.keys()
    if any(oracle.fixtures[n] != candidate.fixtures[n] for n in shared):
        raise HarnessError(
            f"sides read different fixture bytes: {oracle.fixtures} vs {candidate.fixtures}"
        )
    if oracle.status != "ok":
        raise HarnessError(f"oracle run {oracle.status}: {oracle.info}")
    if candidate.status != "ok":
        return [f"candidate run {candidate.status}: {candidate.info}"]
    diffs = []
    if not (
        case_key == _DIV_325_CASE
        and oracle.stderr in _DIV_325_STDERR
        and candidate.stderr == ""
    ):
        diffs += diff_values(oracle.stderr, candidate.stderr, "stderr")
    diffs += diff_values(oracle.trace, candidate.trace, "trace")
    diffs += diff_values(
        [r["label"] for r in oracle.results],
        [r["label"] for r in candidate.results],
        "labels",
    )
    for i, (x, y) in enumerate(zip(oracle.results, candidate.results)):
        diffs += diff_values(x, y, f"results[{i}]({x['label']})")
    diffs += diff_values(oracle.dirs, candidate.dirs, "empty directories")
    diffs += diff_values(oracle.deleted, candidate.deleted, "deleted inputs")
    diffs += diff_values(
        oracle.generated_workbooks, candidate.generated_workbooks, "generated workbooks"
    )
    for name in sorted(oracle.artifacts.keys() - candidate.artifacts.keys()):
        diffs.append(f"file missing on candidate: {name}")
    for name in sorted(candidate.artifacts.keys() - oracle.artifacts.keys()):
        diffs.append(f"extra file on candidate: {name}")
    generated = frozenset(oracle.generated_workbooks)
    for name in sorted(oracle.artifacts.keys() & candidate.artifacts.keys()):
        a, b = oracle.artifacts[name], candidate.artifacts[name]
        if name in generated:
            found = compare_workbooks(a, b)
        else:
            a = normalize_clock(a, oracle.window)
            b = normalize_clock(b, candidate.window)
            found = compare_saved(a, b, generated)
        diffs += [f"file {name}: {d}" for d in found]
    return diffs
