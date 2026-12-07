"""DIV-104: the binding kit's hidden forwarding methods show in introspection."""

from __future__ import annotations

import pptx.shared
import rusty_pptx.shared


def hidden(cls):
    return sorted(n for n in dir(cls) if n.startswith("__kit_"))


def test_div_104_a_native_class_lists_the_hidden_methods_its_dunders_forward_to():
    ours = hidden(rusty_pptx.shared.ElementProxy)
    assert ours == [
        "__kit_eq_ElementProxy",
        "__kit_init_ElementProxy",
        "__kit_ne_ElementProxy",
    ]
    assert hidden(pptx.shared.ElementProxy) == []
