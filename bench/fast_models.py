"""The published `rusty_pptx.fast` mirror classes, by name, for the representation measurement.

msgspec and pydantic are imported here only; they live in the `bench` dependency group.
"""

from __future__ import annotations


def msgspec_models() -> dict[str, type]:
    """Class name -> frozen `msgspec.Struct`."""
    from rusty_pptx.fast import msgspec as mirror

    return {
        name: getattr(mirror, name) for name in mirror.__all__ if name != "from_native"
    }


def pydantic_models() -> dict[str, type]:
    """Class name -> frozen `pydantic.BaseModel`."""
    from rusty_pptx.fast import pydantic as mirror

    return {
        name: getattr(mirror, name) for name in mirror.__all__ if name != "from_native"
    }
