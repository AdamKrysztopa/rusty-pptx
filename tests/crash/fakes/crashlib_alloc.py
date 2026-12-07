import time


def walk(n):
    held = bytearray(400 * 1024 * 1024)
    for i in range(0, len(held), 4096):
        held[i] = 1
    time.sleep(8)
    return len(held)
