import pathlib
import sys

import pytest

# `oracle.canon` lives in tests/, which pytest only puts on sys.path for packages under it.
TESTS = str(pathlib.Path(__file__).resolve().parents[1])
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)


_LXML_DEFAULT_PREFIXES = {
    "http://www.w3.org/XML/1998/namespace": "xml",
    "http://www.w3.org/1999/xhtml": "html",
    "http://www.w3.org/1999/XSL/Transform": "xsl",
    "http://www.w3.org/1999/02/22-rdf-syntax-ns#": "rdf",
    "http://schemas.xmlsoap.org/wsdl/": "wsdl",
    "http://www.w3.org/2001/XMLSchema": "xs",
    "http://www.w3.org/2001/XMLSchema-instance": "xsi",
    "http://purl.org/dc/elements/1.1/": "dc",
    "http://codespeak.net/lxml/objectify/pytype": "py",
}


def reset_lxml_prefix_registry(uris):
    """Undo `etree.register_namespace` calls (openpyxl makes them on import) for `uris`.

    The native tree models lxml's built-in registry only (DIV-024). lxml cannot delete an
    entry, but registering a prefix moves it: map the uri to `html`, then give `html` back
    to XHTML, and the uri has no entry left.
    """
    from lxml import etree

    for uri in uris:
        if uri not in _LXML_DEFAULT_PREFIXES:
            etree.register_namespace("html", uri)
            etree.register_namespace("html", "http://www.w3.org/1999/xhtml")
    for uri, prefix in _LXML_DEFAULT_PREFIXES.items():
        if prefix != "xml":
            etree.register_namespace(prefix, uri)


@pytest.fixture(autouse=True)
def _pristine_lxml_prefixes():
    from pptx.oxml.ns import _nsmap

    try:
        from openpyxl.xml import constants as xl
    except ImportError:
        xl = None
    uris = set(_nsmap.values()) | {"S", "u", "v", "X", "urn:p", "urn:x", "urn:y"}
    if xl is not None:
        uris |= {
            v for k, v in vars(xl).items() if k.endswith("_NS") and isinstance(v, str)
        }
    reset_lxml_prefix_registry(uris)
    yield
