import ctypes


def walk(n):
    if n >= 50000:
        ctypes.string_at(0)
    if n >= 1000:
        raise RecursionError("maximum recursion depth exceeded")
