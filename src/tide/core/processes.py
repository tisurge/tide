"""Read-only process liveness without sending termination signals on Windows."""
import os
import sys


def alive(pid):
    try: pid = int(pid)
    except (ValueError, TypeError): return False
    if pid <= 0: return False
    if os.name != 'nt':
        try:
            reaped, _ = os.waitpid(pid, os.WNOHANG)
            if reaped == pid:
                return False
        except (ChildProcessError, OSError):
            pass
        if sys.platform.startswith('linux'):
            # A container's PID 1 may leave detached children in the process table after exit.
            try:
                with open(f'/proc/{pid}/stat', 'rb') as stat:
                    if stat.read().rpartition(b') ')[2].startswith(b'Z '):
                        return False
            except OSError:
                pass
        try: os.kill(pid, 0); return True
        except ProcessLookupError: return False
        except PermissionError: return True
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle: return ctypes.get_last_error() == 5  # Permission denied is not proof of exit.
    try:
        code = wintypes.DWORD()
        return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value == 259)
    finally: kernel.CloseHandle(handle)
