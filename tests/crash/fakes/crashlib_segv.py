import ctypes
import sys


def walk(n):
    if sys.platform == "win32":
        # ctypes turns a fault inside a foreign call into OSError; a thread started at address 0
        # faults outside any call it guards, so the process really ends.
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateThread.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetErrorMode(0x0003)
        thread = kernel32.CreateThread(None, 0, None, None, 0, None)
        kernel32.WaitForSingleObject(thread, 0xFFFFFFFF)
    else:
        ctypes.string_at(0)
