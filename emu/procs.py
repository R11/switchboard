"""Process control for emu/sbemu.py by pid file, on macOS, Linux and Windows: no process groups, no pkill."""

import json
import os
import signal
import subprocess
import sys
import time

WINDOWS = os.name == "nt"


def spawn(cmd, log, env=None, detach=False, cwd=None):
    """Popen with output to `log`, in its own session/process group so a terminal Ctrl-C reaches only sbemu."""
    kw = dict(stdin=subprocess.DEVNULL, stdout=open(log, "ab"), stderr=subprocess.STDOUT, env=env, cwd=cwd)
    if WINDOWS:
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        if detach:
            flags |= getattr(subprocess, "DETACHED_PROCESS", 0)
        kw["creationflags"] = flags
    else:
        kw["start_new_session"] = True
    try:
        return subprocess.Popen(cmd, **kw)
    finally:
        kw["stdout"].close()


def end(p, grace=5.0):
    """Popen.terminate, then kill after `grace` seconds."""
    if p.poll() is not None:
        return p.returncode
    p.terminate()
    try:
        return p.wait(grace)
    except subprocess.TimeoutExpired:
        p.kill()
        return p.wait()


def alive(pid):
    if not pid:
        return False
    if WINDOWS:                         # os.kill(pid, 0) on Windows terminates the process
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        h = k32.OpenProcess(0x1000, False, int(pid))        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259               # STILL_ACTIVE
    try:                                # our own exited child stays a zombie until reaped
        if os.waitpid(int(pid), os.WNOHANG)[0]:
            return False
    except ChildProcessError:
        pass
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill(pid, grace=5.0):
    """Terminate a process we only know by pid (SIGTERM, then SIGKILL; TerminateProcess on Windows)."""
    if not alive(pid):
        return
    try:
        os.kill(int(pid), signal.SIGTERM)
    except OSError:
        return
    end_t = time.monotonic() + grace
    while time.monotonic() < end_t:
        if not alive(pid):
            return
        time.sleep(0.1)
    if not WINDOWS:
        try:
            os.kill(int(pid), signal.SIGKILL)
        except OSError:
            pass


def write_pids(path, **pids):
    tmp = "%s.tmp" % path
    with open(tmp, "w") as f:
        json.dump(pids, f)
    os.replace(tmp, path)


def read_pids(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def python_ok(python, code, args=(), env=None, timeout=60):
    """(ok, output) of `python -c code args...`."""
    try:
        r = subprocess.run([python or sys.executable, "-c", code] + list(args), stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, env=env, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return r.returncode == 0, r.stdout.decode(errors="replace").strip()
