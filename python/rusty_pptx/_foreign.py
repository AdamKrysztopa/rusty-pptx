"""Stand-ins for the lxml and Pillow classes python-pptx lets through, used only where the
package they belong to is not installed; otherwise `rusty_pptx` raises, emits and returns lxml's
and Pillow's own classes.

Same names and builtin bases as `lxml.etree.XMLSyntaxError`, `lxml.etree.XPathEvalError`,
`PIL.UnidentifiedImageError`, `PIL.Image.DecompressionBombError` and
`PIL.Image.DecompressionBombWarning`, and not derived from `PythonPptxError`; `IFDRational` is the
native stand-in for `PIL.TiffImagePlugin.IFDRational`, a `numbers.Rational` subclass.
"""

import numbers
import sys

from rusty_pptx import _native


class IFDRational(_native._IFDRational, numbers.Rational):
    __slots__ = ()
    __repr__ = _native._IFDRational._repr
    __hash__ = _native._IFDRational._hash
    __eq__ = _native._IFDRational._eq
    __add__ = _native._IFDRational._delegate_add
    __radd__ = _native._IFDRational._delegate_radd
    __sub__ = _native._IFDRational._delegate_sub
    __rsub__ = _native._IFDRational._delegate_rsub
    __mul__ = _native._IFDRational._delegate_mul
    __rmul__ = _native._IFDRational._delegate_rmul
    __truediv__ = _native._IFDRational._delegate_truediv
    __rtruediv__ = _native._IFDRational._delegate_rtruediv
    __floordiv__ = _native._IFDRational._delegate_floordiv
    __rfloordiv__ = _native._IFDRational._delegate_rfloordiv
    __mod__ = _native._IFDRational._delegate_mod
    __rmod__ = _native._IFDRational._delegate_rmod
    __pow__ = _native._IFDRational._delegate_pow
    __rpow__ = _native._IFDRational._delegate_rpow
    __pos__ = _native._IFDRational._delegate_pos
    __neg__ = _native._IFDRational._delegate_neg
    __abs__ = _native._IFDRational._delegate_abs
    __trunc__ = _native._IFDRational._delegate_trunc
    __lt__ = _native._IFDRational._delegate_lt
    __gt__ = _native._IFDRational._delegate_gt
    __le__ = _native._IFDRational._delegate_le
    __ge__ = _native._IFDRational._delegate_ge
    __bool__ = _native._IFDRational._delegate_bool
    __ceil__ = _native._IFDRational._delegate_ceil
    __floor__ = _native._IFDRational._delegate_floor
    __round__ = _native._IFDRational._delegate_round
    if sys.version_info >= (3, 10):
        __float__ = _native._IFDRational._delegate_float
        __int__ = _native._IFDRational._delegate_int


class XMLSyntaxError(SyntaxError):
    pass


class UnidentifiedImageError(OSError):
    pass


class XPathEvalError(Exception):
    pass


class DecompressionBombError(Exception):
    pass


class DecompressionBombWarning(RuntimeWarning):
    pass
