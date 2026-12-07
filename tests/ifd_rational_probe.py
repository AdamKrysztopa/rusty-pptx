"""Every operation of Pillow's `IFDRational` surface, run on any class with its constructor.

`run(make)` is executed in-process on the candidate class and in a subprocess on Pillow's class
(`python tests/ifd_rational_probe.py` prints its JSON), and the two outcome maps are compared.
"""

# ruff: noqa: B023, BLE001
# Each lambda runs in the iteration that creates it; the probe records any exception it raises.
from __future__ import annotations

import json
import math
import numbers
import operator
import pickle
import sys
from fractions import Fraction

RATIONALS = [
    (150, 1),
    (0, 1),
    (1, 1),
    (-3, 4),
    (1, 3),
    (7, 2),
    (5, 0),
    (0, 0),
    (-5, 0),
    (1.5, 1),
    (2.5, 2),
    (Fraction(2, 3), 1),
    (True, 1),
]

OPERANDS = [
    0,
    1,
    -1,
    7,
    -7,
    2**40,
    True,
    2.5,
    0.0,
    float("nan"),
    float("inf"),
    Fraction(1, 3),
    Fraction(-5, 2),
    Fraction(0),
    complex(1, 2),
    "x",
    None,
    ("same", 3, 4),
    ("same", 5, 0),
]

BINARY = [
    "add",
    "sub",
    "mul",
    "truediv",
    "floordiv",
    "mod",
    "pow",
    "lt",
    "le",
    "gt",
    "ge",
    "eq",
    "ne",
]
DUNDERS = [
    "__add__",
    "__radd__",
    "__sub__",
    "__rsub__",
    "__mul__",
    "__rmul__",
    "__truediv__",
    "__rtruediv__",
    "__floordiv__",
    "__rfloordiv__",
    "__mod__",
    "__rmod__",
    "__divmod__",
    "__rdivmod__",
    "__pow__",
    "__rpow__",
    "__lt__",
    "__le__",
    "__gt__",
    "__ge__",
    "__eq__",
    "__ne__",
    "__hash__",
    "__repr__",
]
UNARY = [
    "__pos__",
    "__neg__",
    "__abs__",
    "__trunc__",
    "__ceil__",
    "__floor__",
    "__round__",
    "__float__",
    "__int__",
    "__bool__",
    "__complex__",
    "__repr__",
    "__str__",
    "conjugate",
    "numerator",
    "denominator",
    "real",
    "imag",
]
BUILTINS = [
    ("divmod", divmod),
    ("rdivmod", lambda x, o: divmod(o, x)),
    ("pow3", lambda x, o: pow(x, 2, o)),
    ("rpow", lambda x, o: o**x),
    ("round0", lambda x, o: round(x)),
    ("round1", lambda x, o: round(x, 1)),
    ("round-1", lambda x, o: round(x, -1)),
    ("roundNone", lambda x, o: round(x, None)),
    ("math.floor", lambda x, o: math.floor(x)),
    ("math.ceil", lambda x, o: math.ceil(x)),
    ("math.trunc", lambda x, o: math.trunc(x)),
    ("float", lambda x, o: float(x)),
    ("int", lambda x, o: int(x)),
    ("complex", lambda x, o: complex(x)),
    ("bool", lambda x, o: bool(x)),
    ("abs", lambda x, o: abs(x)),
    ("index", lambda x, o: operator.index(x)),
    ("fraction", lambda x, o: Fraction(x)),
    ("fraction_eq", lambda x, o: Fraction(1, 3) == x),
    ("fraction_lt", lambda x, o: Fraction(1, 3) < x),
    ("float_eq", lambda x, o: 1.5 == x),
    ("hash_dict", lambda x, o: {x: 1}.get(Fraction(1, 3))),
]


def shown(value):
    if isinstance(value, float) and math.isnan(value):
        return "float:nan"
    if isinstance(value, complex):
        return f"complex:{value!r}"
    if isinstance(value, (tuple, list)):
        return [shown(v) for v in value]
    if type(value).__name__ == "IFDRational":
        return f"IFDRational:{value!r}:{value.numerator!r}/{value.denominator!r}"
    return f"{type(value).__name__}:{value!r}"


def attempt(fn):
    try:
        return shown(fn())
    except BaseException as exc:
        return f"raises {type(exc).__name__}: {exc}"


def is_nan(x):
    try:
        return math.isnan(float(x))
    except Exception:
        return False


def operand(make, o):
    if isinstance(o, tuple) and o and o[0] == "same":
        return make(o[1], o[2])
    return o


def run(make):
    out = {}
    for n, d in RATIONALS:
        key = f"{n!r}/{d!r}"
        x = make(n, d)
        out[f"{key} isinstance"] = [
            isinstance(x, numbers.Rational),
            isinstance(x, numbers.Real),
            isinstance(x, numbers.Number),
            type(x).__name__,
        ]
        for name in UNARY:
            out[f"{key} {name}"] = attempt(
                lambda: (
                    getattr(x, name)
                    if name in ("numerator", "denominator", "real", "imag")
                    else getattr(x, name)()
                )
            )
        for name in DUNDERS + UNARY[:14]:
            if hasattr(x, name):
                for args in ((), (1, 2), (1, 2, 3)):
                    result = attempt(lambda: getattr(x, name)(*args))
                    if name == "__hash__" and not args and is_nan(x):
                        result = "int:hash of nan is per object"
                    out[f"{key} {name}{args!r}"] = result
        for ndigits in (None, 0, 1, -1, 2):
            out[f"{key} __round__({ndigits})"] = attempt(lambda: x.__round__(ndigits))
        for limit in (1, 10, 1000, 0):
            out[f"{key} limit_rational({limit})"] = attempt(
                lambda: x.limit_rational(limit)
            )
        out[f"{key} hash"] = attempt(
            lambda: "nan" if math.isnan(float(x)) else hash(x) == hash(x + 0)
        )
        out[f"{key} hash_call"] = attempt(lambda: isinstance(hash(x), int))
        out[f"{key} pickle"] = attempt(lambda: shown(pickle.loads(pickle.dumps(x))))
        out[f"{key} copy"] = attempt(lambda: shown(make(x, 1)))
        for i, raw in enumerate(OPERANDS):
            o = operand(make, raw)
            tag = f"{key} [{i}]"
            for name in BINARY:
                if name == "pow" and isinstance(o, int) and abs(o) > 100:
                    continue
                fn = getattr(operator, name)
                out[f"{tag} {name}"] = attempt(lambda: fn(x, o))
                out[f"{tag} r{name}"] = attempt(lambda: fn(o, x))
            for name in DUNDERS:
                if "pow" in name and isinstance(o, int) and abs(o) > 100:
                    continue
                out[f"{tag} {name}"] = attempt(lambda: getattr(x, name)(o))
            for name, fn in BUILTINS:
                if name in ("pow3", "rpow") and isinstance(o, int) and abs(o) > 100:
                    continue
                out[f"{tag} {name}"] = attempt(lambda: fn(x, o))
        for name in ("__pow__", "__rpow__"):
            out[f"{key} {name}3"] = attempt(lambda: getattr(x, name)(3, 5))
    return out


def surface(cls):
    skip = {
        "__class__",
        "__doc__",
        "__module__",
        "__slots__",
        "__dict__",
        "__weakref__",
    }
    skip |= {
        "__subclasshook__",
        "__init_subclass__",
        "__new__",
        "__init__",
        "__abstractmethods__",
    }
    skip |= {"_abc_impl", "__getstate__", "__setstate__", "__reduce__", "__reduce_ex__"}
    skip |= {
        "__dir__",
        "__sizeof__",
        "__format__",
        "__delattr__",
        "__setattr__",
        "__getattribute__",
    }
    return sorted(set(dir(cls)) - skip)


if __name__ == "__main__":
    from PIL import TiffImagePlugin, __version__

    assert __version__ == ("13.0.0" if sys.version_info >= (3, 10) else "11.3.0"), (
        __version__
    )
    cls = TiffImagePlugin.IFDRational
    json.dump({"results": run(cls), "surface": surface(cls)}, sys.stdout)
