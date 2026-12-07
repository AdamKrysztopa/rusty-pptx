import pathlib
import sys

# `oracle.canon` lives in tests/, which pytest only puts on sys.path for packages under it.
TESTS = str(pathlib.Path(__file__).resolve().parents[1])
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)
