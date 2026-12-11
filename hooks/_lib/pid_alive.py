"""Safe "is this process alive?" check for Windows, Mac and Linux.

Why this exists: on Windows, os.kill(pid, 0) is NOT a probe. Python maps it to
TerminateProcess, so it KILLS the target. Never call os.kill(pid, 0) directly;
use pid_alive(). tests/test_pid_alive.py fails on a new bare os.kill(pid, 0).
"""
from __future__ import annotations

import os


def pid_alive(pid: int) -> bool:
    """True if `pid` is a running process. Errs toward True when unsure."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == "nt":
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)  # POSIX only: signal 0 checks, never delivers
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by someone else
    except OSError:
        return True


def _alive_windows(pid: int) -> bool:
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    k32.GetExitCodeProcess.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    k32.CloseHandle.argtypes = (ctypes.c_void_p,)
    h = k32.OpenProcess(0x1000, 0, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ctypes.get_last_error() == 5  # access denied -> exists; else gone
    try:
        code = ctypes.c_uint32(0)
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return True
        return code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)
