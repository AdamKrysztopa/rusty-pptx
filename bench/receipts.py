"""Shared validity checks for official receipts."""

from __future__ import annotations

import random

from bench import protocol

OFFICIAL_SETTINGS = {
    "official": True,
    "blocks": protocol.BLOCKS,
    "warmups": protocol.WARMUPS,
    "budget_seconds": protocol.BLOCK_BUDGET_SECONDS,
    "min_timed_seconds": protocol.MIN_TIMED_SECONDS,
    "order_seed": protocol.ORDER_SEED,
    "calibration_reps": protocol.CALIBRATION_REPS,
    "calibration_margin": protocol.CALIBRATION_MARGIN,
    "child_timeout_seconds": protocol.CHILD_TIMEOUT_SECONDS,
    "max_load": protocol.LOAD_CEILING,
    "evidence_per_repetition": True,
}


def block_orders(n: int, key: str) -> list[str]:
    orders = ["AB", "BA"] * (n // 2) + (["AB"] if n % 2 else [])
    random.Random(f"{protocol.ORDER_SEED}:{key}").shuffle(orders)
    return orders


def block_schedule_problem(rec: dict, planned: int) -> str:
    blocks = rec["blocks"]
    if type(planned) is not int or planned <= 0 or len(blocks) > planned:
        return "invalid block schedule length"
    if rec.get("truncated") and not protocol.MIN_BLOCKS <= len(blocks) < planned:
        return "invalid truncated block schedule length"
    orders = block_orders(planned, f"{rec['workload']}:{rec['size']}")
    for i, block in enumerate(blocks):
        if (
            type(block.get("index")) is not int
            or block["index"] != i
            or block.get("order") != orders[i]
        ):
            return f"block {i} does not match the seeded schedule"
    return ""


def official_protocol_problems(settings: dict) -> tuple[str, ...]:
    return tuple(
        f"official protocol requires {key}={value!r} (recorded {settings.get(key)!r})"
        for key, value in OFFICIAL_SETTINGS.items()
        if settings.get(key) != value
    )
