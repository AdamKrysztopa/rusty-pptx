"""One crash-matrix cell in a fresh interpreter, started as `python -I child.py '<json>'`.

Prints one JSON line `{"stage": "build"|"drive", "outcome": ...}`; anything else on stdout, a
signal or a non-zero exit is the runner's verdict "crash".
"""

import importlib
import json
import sys

try:
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
except (ImportError, ValueError, OSError):
    pass


def outcome_of(exc: BaseException) -> str:
    return "RecursionError" if isinstance(exc, RecursionError) else type(exc).__name__


def main(argv: list) -> int:
    spec = json.loads(argv[1])
    sys.path[:0] = [spec["repo"], *spec.get("extra_path", [])]
    registry = importlib.import_module(spec.get("registry", "tests.crash.targets"))
    target = registry.TARGETS[spec["target"]]
    cell = spec["cell"]
    if cell["limit"] != "default":
        sys.setrecursionlimit(int(cell["limit"]))
    stage = "build"
    try:
        built = target.build(spec["lib"], cell)
        stage = "drive"
        outcome = target.drive(built, cell) or "ok"
    except BaseException as exc:  # noqa: BLE001
        outcome = outcome_of(exc)
    print(json.dumps({"stage": stage, "outcome": outcome}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
