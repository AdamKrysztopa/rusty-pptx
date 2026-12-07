"""Synthetic library A: the reference behaviour the harness tests compare against."""

import os

from fakelib_a.util import Emu

__version__ = "1.0"


def length():
    return Emu(12700)


def pair():
    return [1, 2]


def fail():
    raise ValueError("bad value")


def save(out):
    with open(os.path.join(out, "deck.pptx"), "wb") as f:
        f.write(b"deck")


class Counter:
    def __init__(self):
        self.value = 0

    def bump(self, by):
        if by < 0:
            raise ValueError("negative step")
        self.value += by
