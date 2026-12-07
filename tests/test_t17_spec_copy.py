"""`python/rusty_pptx/spec.py` is the pinned python-pptx `pptx/spec.py` with only the `pptx` imports
rewritten to `rusty_pptx`: the autoshape table and the graphic-data URIs are data, not behaviour.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

from contracts_gen.common import upstream_source
from gen_enums import rewrite_imports

SPEC = REPO / "python" / "rusty_pptx" / "spec.py"


def test_spec_module_is_the_rewritten_upstream_module():
    with upstream_source() as src:
        upstream = (src / "pptx" / "spec.py").read_text("utf-8")
    assert SPEC.read_text("utf-8") == rewrite_imports(upstream)


def test_spec_module_holds_no_function():
    import ast

    tree = ast.parse(SPEC.read_text("utf-8"))
    assert not [
        n
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
    ]
