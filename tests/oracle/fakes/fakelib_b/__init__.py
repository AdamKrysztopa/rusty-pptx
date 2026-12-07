"""Synthetic library B: A with exactly one planted difference per entry point."""

import os

from fakelib_b.util import Pt

__version__ = "1.0"


def length():
    return Pt(1)


def pair():
    return (1, 2)


def fail():
    raise ValueError("bad value!")


def save(out):
    with open(os.path.join(out, "deck.pptx"), "wb") as f:
        f.write(b"deck")
    with open(os.path.join(out, "deck.pptx.tmp"), "wb") as f:
        f.write(b"")


class Counter:
    def __init__(self):
        self.value = 0

    def bump(self, by):
        self.value += by
        if by < 0:
            raise ValueError("negative step")
