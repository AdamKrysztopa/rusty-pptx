"""Objects that append every instance-level access to `<out>/spy.log` once armed."""

import os

__version__ = "1.0"
_state = {"armed": False, "log": None}


def arm(out):
    _state["armed"] = True
    _state["log"] = os.path.join(out, "spy.log")
    open(_state["log"], "w").close()


def _hit(tag, what):
    if _state["armed"]:
        with open(_state["log"], "a") as f:
            f.write(f"{tag} {what}\n")


def _logged(name):
    def method(self, *args):
        _hit(object.__getattribute__(self, "_tag"), name)
        return getattr(object, name, lambda *a: NotImplemented)(self, *args)

    method.__name__ = name
    return method


_DUNDERS = (
    "__eq__",
    "__ne__",
    "__lt__",
    "__le__",
    "__gt__",
    "__ge__",
    "__hash__",
    "__repr__",
    "__str__",
    "__format__",
    "__bool__",
    "__len__",
    "__iter__",
    "__contains__",
    "__getitem__",
    "__int__",
    "__index__",
    "__float__",
    "__reduce__",
    "__reduce_ex__",
    "__dir__",
    "__sizeof__",
    "__getstate__",
    "__copy__",
    "__deepcopy__",
    "__fspath__",
    "__bytes__",
    "__length_hint__",
)


class Spy:
    def __init__(self, tag):
        object.__setattr__(self, "_tag", tag)

    def __getattribute__(self, name):
        _hit(object.__getattribute__(self, "_tag"), f"getattr {name}")
        return object.__getattribute__(self, name)

    def __getattr__(self, name):
        _hit(object.__getattribute__(self, "_tag"), f"getattr-missing {name}")
        raise AttributeError(name)

    def __setattr__(self, name, value):
        _hit(object.__getattribute__(self, "_tag"), f"setattr {name}")

    @property
    def __class__(self):
        _hit(object.__getattribute__(self, "_tag"), "__class__")
        return Spy


for _name in _DUNDERS:
    setattr(Spy, _name, _logged(_name))
Spy.__hash__ = lambda self: (
    _hit(object.__getattribute__(self, "_tag"), "__hash__"),
    7,
)[1]


class SpyInt(int):
    def __getattribute__(self, name):
        _hit("int", f"getattr {name}")
        return int.__getattribute__(self, name)

    def __int__(self):
        _hit("int", "__int__")
        return 99

    def __index__(self):
        _hit("int", "__index__")
        return 99

    def __repr__(self):
        _hit("int", "__repr__")
        return "99"


class SpyList(list):
    def __iter__(self):
        _hit("list", "__iter__")
        return iter([])

    def __getitem__(self, index):
        _hit("list", "__getitem__")

    def __len__(self):
        _hit("list", "__len__")
        return 0
