"""The test-hooks build of `rusty_pptx._native` for the binding tests.

Build it into the dev environment with `uv run maturin develop --release --features test-hooks`.
"""

from __future__ import annotations


def native():
    from rusty_pptx import _native

    if not hasattr(_native, "_raise_for_test"):
        raise RuntimeError(
            "rusty_pptx._native lacks the binding test hooks: "
            "build with `uv run maturin develop --release --features test-hooks`"
        )
    return _native
