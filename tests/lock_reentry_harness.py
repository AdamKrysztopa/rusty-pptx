# ruff: noqa: B023, BLE001, S110
"""Re-enter every binding from every Python callback it can trigger (run by test_lock_reentry.py).

A native method that runs Python - a finalizer of a value it replaces, `__eq__`/`__hash__`/`__bool__`
of an argument it compares - while it holds one of its own locks deadlocks the moment that callback
reads the same object. Each (object, member) pair is called with probe arguments whose callbacks call
back into every object of the world; a hang is killed by faulthandler and the pair that hung is left
in the progress file."""

from __future__ import annotations

import atexit
import faulthandler
import gc
import io
import os
import random
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

PROGRESS = Path(sys.argv[1]).resolve()
TRIALS = int(os.environ.get("REENTRY_TRIALS", "25"))
HANG_SECONDS = 30
SANDBOX = Path(tempfile.mkdtemp(prefix="reentry-"))
DECK = SANDBOX / "deck.pptx"
shutil.copy(
    Path(__file__).resolve().parent / "corpus" / "upstream" / "minimal.pptx", DECK
)
os.chdir(SANDBOX)
atexit.register(shutil.rmtree, SANDBOX, ignore_errors=True)

from rusty_pptx.opc.package import (
    OpcPackage,
    Part,
    XmlPart,
    _ContentTypeMap,
    _PackageLoader,
    _Relationships,
)
from rusty_pptx.opc.packuri import PackURI
from rusty_pptx.opc.serialized import (
    PackageReader,
    PackageWriter,
    _ContentTypesItem,
    _DirPkgReader,
    _ZipPkgReader,
    _ZipPkgWriter,
)
from rusty_pptx.oxml import parse_xml

STATE = {"active": False, "callbacks": 0, "touches": 0}
WORLD: dict[str, object] = {}


def touch():
    """Call every public member of every world object; nothing here may be stopped by a lock."""
    if STATE["active"]:
        return
    STATE["active"] = True
    STATE["touches"] += 1
    try:
        for obj in list(WORLD.values()):
            for name in dir(type(obj)):
                if name.startswith("_") and name not in (
                    "_rels",
                    "_target",
                    "_element",
                ):
                    continue
                try:
                    member = getattr(obj, name)
                    if callable(member):
                        member()
                except Exception:
                    pass
            for action in (
                lambda: list(obj),
                lambda: len(obj),
                lambda: obj["rId1"],
                lambda: "rId1" in obj,
                lambda: obj.save(io.BytesIO()),
                lambda: obj.pop("rId99", None),
                lambda: obj.relate_to(WORLD["part"], "urn:probe"),
                lambda: setattr(obj, "blob", b"touched"),
                lambda: setattr(obj, "partname", PackURI("/touched.bin")),
                lambda: setattr(obj, "text", "touched"),
                lambda: obj.append(parse_xml("<z/>")),
            ):
                try:
                    action()
                except Exception:
                    pass
    finally:
        STATE["active"] = False


def fire():
    STATE["callbacks"] += 1
    touch()


class ProbeObject:
    def __del__(self):
        fire()

    def __lt__(self, other):
        fire()
        return False

    def __gt__(self, other):
        fire()
        return False

    def __le__(self, other):
        fire()
        return True

    def __ge__(self, other):
        fire()
        return True

    def __eq__(self, other):
        fire()
        return False

    def __hash__(self):
        fire()
        return 7

    def __bool__(self):
        fire()
        return True

    def __len__(self):
        fire()
        return 1

    def __iter__(self):
        fire()
        return iter(())

    def __fspath__(self):
        fire()
        return str(DECK)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        fire()
        return lambda *a, **k: self


class ProbeStr(str):
    __slots__ = ()

    def __del__(self):
        fire()

    def __lt__(self, other):
        fire()
        return str.__lt__(self, other)

    def __gt__(self, other):
        fire()
        return str.__gt__(self, other)

    def __le__(self, other):
        fire()
        return str.__le__(self, other)

    def __ge__(self, other):
        fire()
        return str.__ge__(self, other)

    def __eq__(self, other):
        fire()
        return str.__eq__(self, other)

    def __hash__(self):
        fire()
        return str.__hash__(self)

    def __bool__(self):
        fire()
        return True


class ProbeBytes(bytes):
    def __del__(self):
        fire()

    def __lt__(self, other):
        fire()
        return bytes.__lt__(self, other)

    def __gt__(self, other):
        fire()
        return bytes.__gt__(self, other)

    def __le__(self, other):
        fire()
        return bytes.__le__(self, other)

    def __ge__(self, other):
        fire()
        return bytes.__ge__(self, other)

    def __eq__(self, other):
        fire()
        return bytes.__eq__(self, other)

    def __hash__(self):
        fire()
        return bytes.__hash__(self)

    def __bool__(self):
        fire()
        return True

    def __len__(self):
        fire()
        return bytes.__len__(self)


class ProbeUri(PackURI):
    def __del__(self):
        fire()

    def __lt__(self, other):
        fire()
        return str.__lt__(self, other)

    def __gt__(self, other):
        fire()
        return str.__gt__(self, other)

    def __le__(self, other):
        fire()
        return str.__le__(self, other)

    def __ge__(self, other):
        fire()
        return str.__ge__(self, other)

    def __eq__(self, other):
        fire()
        return str.__eq__(self, other)

    def __hash__(self):
        fire()
        return str.__hash__(self)


FLAVORS = [
    ProbeObject,
    lambda: ProbeStr("rId1"),
    lambda: ProbeBytes(b"probe"),
    lambda: ProbeUri("/probe.bin"),
]


def build_world():
    WORLD.clear()
    pkg = OpcPackage(None)
    peer = Part(PackURI("/peer.bin"), "application/octet-stream", pkg, b"peer")
    local = Part(PackURI("/local.bin"), "application/octet-stream", None, b"local")
    xml = XmlPart(
        PackURI("/x.xml"), "application/xml", pkg, parse_xml("<r><c/><d/></r>")
    )
    part = Part(PackURI("/p.bin"), "application/octet-stream", pkg, b"p")
    part.relate_to(peer, "urn:peer")
    local.relate_to(Part(PackURI("/l2.bin"), "application/x", None, b"2"), "urn:l")
    pkg.relate_to(part, "urn:part")
    pkg.relate_to(xml, "urn:xml")
    standalone = _Relationships("/")
    standalone.get_or_add_ext_rel("urn:ext", "http://example")
    for n in range(3):
        standalone.get_or_add_ext_rel(
            ProbeStr(f"urn:held{n}"), ProbeStr(f"http://held/{n}")
        )
    WORLD.update(
        {
            "package": pkg,
            "part": part,
            "peer": peer,
            "local": local,
            "xml": xml,
            "rels": part.rels,
            "local_rels": local.rels,
            "standalone": standalone,
            "rel": part.rels["rId1"],
            "local_rel": local.rels["rId1"],
            "ext_rel": standalone["rId1"],
            "element": xml._element,
            "child": xml._element[0],
            "ctm": _ContentTypeMap.from_xml(
                b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                b'<Default Extension="xml" ContentType="application/xml"/></Types>'
            ),
            "loader": _PackageLoader(str(DECK), None),
            "reader": PackageReader(_ZipPkgReader(str(DECK))),
            "zip_reader": _ZipPkgReader(str(DECK)),
            "dir_reader": _DirPkgReader(str(SANDBOX)),
            "zip_writer": _ZipPkgWriter(io.BytesIO()),
            "writer": PackageWriter(io.BytesIO(), standalone, []),
            "ctypes": _ContentTypesItem([]),
        }
    )
    return WORLD


def plain_pool():
    w = WORLD
    return [
        None,
        "rId1",
        "urn:x",
        b"bytes",
        True,
        0,
        PackURI("/pool.bin"),
        w["part"],
        w["local"],
        w["package"],
        w["rel"],
        w["standalone"],
        w["element"],
        io.BytesIO(),
    ]


def make_args(rng):
    pool = plain_pool()
    n = rng.randrange(0, 6)
    slots = []
    for _ in range(n):
        if rng.random() < 0.55:
            slots.append(("probe", rng.randrange(len(FLAVORS))))
        else:
            slots.append(("plain", rng.randrange(len(pool))))

    def mk():
        pool = plain_pool()
        return [FLAVORS[i]() if kind == "probe" else pool[i] for kind, i in slots]

    return mk


def log(label):
    os.pwrite(PROGRESS_FD, label.encode().ljust(200)[:200], 0)
    faulthandler.cancel_dump_traceback_later()
    faulthandler.dump_traceback_later(HANG_SECONDS, exit=True)


def swallow(fn, *a):
    try:
        return fn(*a)
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise


def rows(flavor):
    return SimpleNamespace(
        relationship_lst=[
            SimpleNamespace(
                rId=f"rId{n}",
                reltype=flavor(f"urn:{9 - n}"),
                targetMode="External",
                target_ref=flavor(f"http://x/{n}"),
            )
            for n in range(1, 5)
        ]
    )


def valid_calls():
    """Arguments each member accepts, with probes where the member compares, sorts or stores them."""
    pr = lambda text: ProbeStr(text)
    return {
        "load_from_xml": lambda: ("/", rows(pr), {}),
        "get_or_add_ext_rel": lambda: (pr("urn:new"), pr("http://new")),
        "get_or_add": lambda: (pr("urn:new"), WORLD["peer"]),
        "relate_to": lambda: (WORLD["peer"], pr("urn:new")),
        "pop": lambda: (pr("rId1"),),
        "part_with_reltype": lambda: (pr("urn:held0"),),
    }


def exercise(label, obj, name, rng):
    cls = type(obj)
    attr = getattr(cls, name, None)
    log(f"{label}.{name}")
    is_data = hasattr(attr, "__set__") or isinstance(attr, property)
    valid = valid_calls().get(name)
    for _ in range(TRIALS):
        mk = make_args(rng)
        if valid is not None:
            swallow(lambda: getattr(obj, name)(*valid()))
            swallow(lambda: getattr(obj, name)(*valid()))
        if name == "__init__":
            swallow(lambda: obj.__init__(*mk()))
            swallow(lambda: obj.__init__(*mk()))
        elif name == "__setitem__":
            swallow(lambda: obj.__setitem__(*mk()[:2]))
        elif name == "__delitem__":
            swallow(lambda: obj.__delitem__(*mk()[:1]))
        elif name == "__getitem__":
            swallow(lambda: obj[mk()[0]] if mk() else None)
        elif name == "__contains__":
            swallow(lambda: (mk() or [None])[0] in obj)
        elif name == "__eq__":
            swallow(lambda: obj == (mk() or [None])[0])
        elif is_data:
            for _ in range(2):
                swallow(lambda: setattr(obj, name, (mk() or [FLAVORS[0]()])[0]))
        elif callable(getattr(obj, name, None)):
            method = getattr(obj, name)
            swallow(lambda: method(*mk()))
            swallow(lambda: method(*mk()))
        gc.collect() if rng.random() < 0.02 else None


MEMBERS = (
    "__init__",
    "__setitem__",
    "__delitem__",
    "__getitem__",
    "__contains__",
    "__eq__",
)


def main():
    global PROGRESS_FD
    PROGRESS_FD = os.open(PROGRESS, os.O_WRONLY | os.O_CREAT)
    rng = random.Random(14112026)
    faulthandler.enable()
    pairs = 0
    labels = list(build_world())
    for label in labels:
        for name in sorted(
            {n for n in dir(type(WORLD[label])) if not n.startswith("_")} | set(MEMBERS)
        ):
            if name in ("open", "factory") and label not in ("package",):
                continue
            build_world()
            exercise(label, WORLD[label], name, rng)
            pairs += 1
    faulthandler.cancel_dump_traceback_later()
    assert STATE["callbacks"] > 1000, STATE
    print(f"ok pairs={pairs} callbacks={STATE['callbacks']} touches={STATE['touches']}")


if __name__ == "__main__":
    main()
