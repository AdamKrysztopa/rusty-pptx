"""Deterministic, bounded mutations of a single ZIP package."""

import copy
import dataclasses
import io
import random
import warnings
import zipfile

KINDS = ("bit_flip", "truncate", "removed", "duplicated", "oversized")
OVERSIZED_BYTES = 1024 * 1024


@dataclasses.dataclass(frozen=True)
class Mutation:
    kind: str
    data: bytes


def mutate(data: bytes, *, seed: int, index: int):
    if not data or index < 0:
        raise ValueError("a nonempty package and nonnegative index are required")
    rng = random.Random(f"{seed}:{index}")
    kind = KINDS[index % len(KINDS)]
    if kind == "bit_flip":
        out = bytearray(data)
        out[rng.randrange(len(out))] ^= 1 << rng.randrange(8)
        return Mutation(kind, bytes(out))
    if kind == "truncate":
        return Mutation(kind, data[: rng.randrange(len(data))])
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = [(info, archive.read(info)) for info in archive.infolist()]
    if not entries:
        raise ValueError("the source package has no entries")
    chosen = rng.randrange(len(entries))
    if kind == "removed":
        del entries[chosen]
    elif kind == "duplicated":
        info, payload = entries[chosen]
        entries.insert(chosen, (copy.copy(info), payload))
    else:
        info, payload = entries[chosen]
        payload = payload or b"x"
        entries[chosen] = (
            info,
            (payload * (OVERSIZED_BYTES // len(payload) + 1))[:OVERSIZED_BYTES],
        )
    output = io.BytesIO()
    with warnings.catch_warnings(), zipfile.ZipFile(output, "w") as archive:
        warnings.filterwarnings("ignore", message="Duplicate name:")
        for info, payload in entries:
            archive.writestr(info, payload)
    return Mutation(kind, output.getvalue())
