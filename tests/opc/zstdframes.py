"""Hand-built Zstandard frames whose literals are Huffman-coded with a chosen table log,
stream count and (through the compression ratio) single- or double-symbol decoder."""

from __future__ import annotations

import random

TIME = [
    [(0, 0), (1, 1)],
    [(0, 0), (1, 1)],
    [(150, 216), (381, 119)],
    [(170, 205), (514, 112)],
    [(177, 199), (539, 110)],
    [(197, 194), (644, 107)],
    [(221, 192), (735, 107)],
    [(256, 189), (881, 106)],
    [(359, 188), (1167, 109)],
    [(582, 187), (1570, 114)],
    [(688, 187), (1712, 122)],
    [(825, 186), (1965, 136)],
    [(976, 185), (2131, 150)],
    [(1180, 186), (2070, 175)],
    [(1377, 185), (1731, 202)],
    [(1412, 185), (1695, 202)],
]


def selects_double(size: int, csize: int) -> bool:
    q = 15 if csize >= size else csize * 16 // size
    d256 = size >> 8
    t0 = TIME[q][0][0] + TIME[q][0][1] * d256
    t1 = TIME[q][1][0] + TIME[q][1][1] * d256
    return t1 + (t1 >> 5) < t0


class Table:
    """Code lengths 1, 2, ..., log-1, log, log over log+1 symbols (log 1: two of length 1)."""

    def __init__(self, log: int):
        self.log = log
        self.lengths = [*range(1, log), log, log] if log > 1 else [1, 1]
        self.symbols = len(self.lengths)
        self.longest = list(range(max(self.symbols - 3, 0), self.symbols))
        weights = [log + 1 - n for n in self.lengths]
        self.codes: dict[int, tuple[int, int]] = {}
        at = 0
        for w in range(1, log + 1):
            for sym, sw in enumerate(weights):
                if sw == w:
                    nb = log + 1 - w
                    self.codes[sym] = (at >> (log - nb), nb)
                    at += (1 << w) >> 1
        listed = weights[:-1]
        body = bytearray([127 + len(listed)])
        padded = listed + [0] * (len(listed) % 2)
        for i in range(0, len(padded), 2):
            body.append(padded[i] << 4 | padded[i + 1])
        self.header = bytes(body)

    def stream(self, literals: bytes) -> bytes:
        acc = pos = 0
        for sym in reversed(literals):
            code, nb = self.codes[sym]
            acc |= code << pos
            pos += nb
        acc |= 1 << pos
        return acc.to_bytes((pos + 8) // 8, "little")

    def streams(self, literals: bytes, count: int) -> bytes:
        if count == 1:
            return self.stream(literals)
        seg = (len(literals) + 3) // 4
        parts = [self.stream(literals[i * seg : (i + 1) * seg]) for i in range(3)]
        parts.append(self.stream(literals[3 * seg :]))
        jump = b"".join(len(p).to_bytes(2, "little") for p in parts[:3])
        return jump + b"".join(parts)


def literals_block(table: Table, literals: bytes, count: int, repeat: bool) -> bytes:
    body = table.streams(literals, count)
    if not repeat:
        body = table.header + body
    assert len(body) < 1024 and len(literals) < 1024
    kind = 3 if repeat else 2
    code = 0 if count == 1 else 1
    head = kind | code << 2 | len(literals) << 4 | len(body) << 14
    return head.to_bytes(3, "little") + body + b"\x00"


def frame(blocks: list[tuple[Table, bytes, int, bool]]) -> bytes:
    total = sum(len(b[1]) for b in blocks)
    out = bytearray(b"\x28\xb5\x2f\xfd\x60") + (total - 256).to_bytes(2, "little")
    for i, (table, literals, count, repeat) in enumerate(blocks):
        content = literals_block(table, literals, count, repeat)
        last = i == len(blocks) - 1
        out += (int(last) | 2 << 1 | len(content) << 3).to_bytes(3, "little")
        out += content
    return bytes(out)


def draw(table: Table, size: int, p0: float, rng: random.Random) -> bytes:
    rest = list(range(1, table.symbols))
    return bytes(
        0 if rng.random() < p0 else rng.choice(rest) if rest else 0 for _ in range(size)
    )


def skewed(table: Table, size: int, rng: random.Random) -> bytes:
    """Data the decoder-selection heuristic sends to the double-symbol decoder."""
    for p0 in [0.97, 0.94, 0.9, 0.85, 0.8, 0.75, 0.7, 0.6, 0.5]:
        data = draw(table, size, p0, rng)
        body = table.header + table.streams(data, 4)
        if selects_double(size, len(body)):
            return data
    raise AssertionError(f"no skewed data for log {table.log}")


def flat(table: Table, size: int, rng: random.Random) -> bytes:
    data = bytes(rng.randrange(table.symbols) for _ in range(size))
    if table.log > 1:
        assert not selects_double(size, len(table.header + table.streams(data, 4)))
    return data
