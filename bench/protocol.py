"""Frozen parameters of the preregistered protocol in docs/experiments.md.

Changing any value here after the protocol commit requires a dated amendment there.
"""

from __future__ import annotations

from dataclasses import dataclass

ALPHA = 0.05
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 20261119
ORDER_SEED = 1119
WARMUPS = 3
BLOCKS = 30
MIN_BLOCKS = 5
MIN_TIMED_SECONDS = 0.100
BLOCK_BUDGET_SECONDS = 600.0
CALIBRATION_REPS = 5
CALIBRATION_MARGIN = 1.25
CHILD_TIMEOUT_SECONDS = 1800.0
LOAD_CEILING = 2.0
LOAD_WAIT_SECONDS = 900.0


@dataclass(frozen=True)
class Fixture:
    slides: int
    seed: int
    committed: bool
    content_sha256: str
    file_sha256: str


FIXTURES: dict[str, Fixture] = {
    "deck10": Fixture(
        10,
        10,
        True,
        "64c4d82aad972e4ea63c7d56884e7ba1ab09e476d70658402ebb2f77fc68a981",
        "645f41a97258fca753b47e5e7b185ef1d1b7b997a8faac4990bb929db96bfc51",
    ),
    "deck100": Fixture(
        100,
        100,
        True,
        "1a59f60f4a6ffa14fa0015b2c47a0da46bfe26bca4c1a977ca4e074092ce7e1e",
        "d141c64ea42165e89923010e352bffa748ea219068ee8586fbcf1fcf3acc76fa",
    ),
    "deck300": Fixture(
        300,
        300,
        True,
        "8c34127de7a77ce48908909d95913c5f915070db5d44869beb0c502a6159d553",
        "4bf6c5776e1ff57a523465e7f673aa6f3242244aa19aa0250a7ca359c0680d76",
    ),
    "deck1000": Fixture(
        1000,
        1000,
        False,
        "f10d384092dc3dcfa3c682f613f7e76975e04b02fcdcc45c8ad6c4117cd98110",
        "6f9019b83f3765bdda05da61433c4dec6b5286e5f334adbf3ad2a0b05be995df",
    ),
    "deck5000": Fixture(
        5000,
        5000,
        False,
        "119d7560805c88a7d576ee9cd916cd9cecaf0954626dfeed96ddc816b2132742",
        "c465841e9114d3bef98ff3e4e99f099ba6c3086d20a8af20c58a35db376fc507",
    ),
    "deck300b": Fixture(
        300,
        3002,
        False,
        "7c41f13faa9eaa7176b2a56cd18be4e462e65a6a3e6fff1fe5f27674d6511efe",
        "cc2c8dded56a369dbcd75fcea4c7577e815393ef484c84d4e0f5565044dc5370",
    ),
}


@dataclass(frozen=True)
class Gate:
    workload: str
    speedup: float | None
    rss: bool = True


GATES: tuple[Gate, ...] = (
    Gate("W1", 10.0),
    Gate("W2", 10.0),
    Gate("W4", 10.0),
    Gate("W3", 1.0),
    Gate("W5", 1.0),
    Gate("W6r-plain", 1.0),
    Gate("W6r-inherited", 1.0),
    Gate("W6w", 1.0),
    Gate("W7", 1.0),
)

HEADLINE: dict[str, int] = {
    "W0": 1,
    "W1": 200,
    "W2": 300,
    "W3": 300,
    "W4": 50,
    "W5": 61,
    "W6r-plain": 100_000,
    "W6r-inherited": 100_000,
    "W6w": 100_000,
    "W7": 300,
    "W7-open": 300,
}

SCALE: dict[str, tuple[int, ...]] = {
    "W1": (10, 100, 300, 1000, 5000),
    "W2": (10, 100, 300, 1000, 5000),
    "W3": (10, 100, 300, 1000, 5000),
    "W7": (10, 100, 300, 1000, 5000),
    "W4": (5, 50, 250),
}

DECK_FOR_SIZE = {
    10: "deck10",
    100: "deck100",
    300: "deck300",
    1000: "deck1000",
    5000: "deck5000",
}
