#!/usr/bin/env python
"""DreamPi's own dreampi.py, run unchanged except that answering a call to the switchboard's code gives up when the
modem says NO CARRIER, or after SB_ANSWER_S, so DreamPi listens again for the Saturn's redial. Before that ATA it
sends AT+MS=<SB_ANSWER_MS> (default V32B; empty sends nothing).
  python dreampi_answer.py [dreampi.py's arguments]      (dreampi.service's ExecStart; see install-dreampi.sh)
Python 2.7 (DreamPi's python) and 3."""

import logging
import os
import sys
import time

try:
    import __builtin__ as builtins
except ImportError:
    import builtins

DREAMPI = os.environ.get("SB_DREAMPI", "/home/pi/dreampi/dreampi.py")
CODES = set(c for c in os.environ.get("SB_ANSWER_CODES", "7926").split(",") if c)
ANSWER_S = float(os.environ.get("SB_ANSWER_S", "25"))
ABORT_S = 1.0
MS = os.environ.get("SB_ANSWER_MS", "V32B").strip()
MS_S = 1.0
FAILS = (b"NO CARRIER", b"ERROR", b"BUSY", b"NO ANSWER", b"NO DIALTONE", b"NO DIAL TONE")

log = logging.getLogger("dreampi")
now, pause = time.time, time.sleep
LAST = []           # the last answer's result lines (+MCR:/+MRR: with +MR set, then CONNECT); the lab wrapper reads it


def _text(line):
    return line.decode("ascii", "replace")


def modulation(ser, ms=None, limit=MS_S):
    """AT+MS=ms before ATA; "OK", "ERROR", "TIMEOUT", or None if ms is empty (nothing sent). Never raises."""
    ms = MS if ms is None else ms
    if not ms:
        return None
    clock, sleep = now, pause
    cmd = b"AT+MS"
    try:
        cmd = ("AT+MS=%s" % ms).encode("ascii")
        ser.write(cmd + b"\r\n")
        start, line = clock(), b""
        while clock() - start < limit:
            c = ser.read(1)
            if not c:
                sleep(0.01)
                continue
            if c != b"\n":
                line += c
                continue
            text, line = line.strip(), b""
            if text in (b"OK", b"ERROR"):
                log.info("%s: %s", _text(cmd), _text(text))
                return _text(text)
        log.warning("%s: no reply in %.1f s; answering anyway", _text(cmd), limit)
        return "TIMEOUT"
    except Exception:
        log.exception("%s failed; answering anyway", _text(cmd))
        return "ERROR"


def answer(ser, limit=None):
    """ATA on DreamPi's non-blocking modem port. True at CONNECT (the port is left just past that line); False at a
    failure result, or after limit seconds (the answer is then cut short and the modem left to DreamPi's reset)."""
    limit = ANSWER_S if limit is None else limit
    clock, sleep = now, pause
    del LAST[:]
    ser.write(b"ATA\r\n")
    log.info("ATA")
    start, line = clock(), b""
    while clock() - start < limit:
        c = ser.read(1)
        if not c:
            sleep(0.01)
            continue
        if c != b"\n":
            line += c
            continue
        text, line = line.strip(), b""
        if not text:
            continue
        LAST.append(_text(text))
        if b"CONNECT" in text:
            log.info(_text(text))
            return True
        if any(f in text for f in FAILS):
            log.info("ATA: %s after %.1f s", _text(text), clock() - start)
            return False
        log.info("ATA: %s", _text(text))
    ser.write(b"\r")                     # any character ends a handshake still under way
    end = clock() + ABORT_S
    while clock() < end:
        c = ser.read(1)
        if not c:
            sleep(0.01)
        elif c == b"\n" and line.strip():
            break
        else:
            line += c
    log.info("ATA: no CONNECT in %.0f s; listening again%s", limit,
             " (%s)" % _text(line.strip()) if line.strip() else "")
    return False


def patch(mod):
    """netlink.Netlink.modem_answer, for CODES only. False (DreamPi unchanged) if upstream no longer has it."""
    cls = getattr(mod, "Netlink", None)
    orig = getattr(cls, "modem_answer", None)
    if orig is None:
        log.warning("sbhelper: netlink has no Netlink.modem_answer; answers to %s wait as long as DreamPi's own",
                    ",".join(sorted(CODES)))
        return False

    def modem_answer(self):
        if getattr(self, "dial_string", None) not in CODES:
            return orig(self)
        ser, start = self.modem._serial, now()
        if not getattr(self, "_sb_lab_setup", False):          # a live lab setup is the whole experiment
            modulation(ser)
        return answer(ser, ANSWER_S - (now() - start))         # the Saturn's redial window counts from here

    cls.modem_answer = modem_answer
    return True


_import = builtins.__import__


def _answer_patch(m):
    try:
        return patch(m)
    except Exception:
        log.exception("sbhelper: patching netlink failed; DreamPi answers as before")
        return False


def _hooked(mark, patcher):
    """An __import__ that applies patcher(netlink) once, its result in netlink.<mark>."""
    def hook(name, *args, **kwargs):
        m = _import(name, *args, **kwargs)
        if name == "netlink" and getattr(m, mark, None) is None:
            setattr(m, mark, patcher(m))
        return m
    return hook


def _hook(name, *args, **kwargs):
    return _hooked("_sb_answer", _answer_patch)(name, *args, **kwargs)


def run(argv, mark, patcher, here=None):
    """DreamPi's own dreampi.py, unchanged, with patcher(netlink) applied once when it imports netlink; its result goes
    in netlink.<mark>. here: a folder to keep importable (a wrapper beside this one), after DreamPi's own."""
    import runpy
    builtins.__import__ = _hooked(mark, patcher)
    sys.argv = [DREAMPI] + list(argv)
    if here:
        sys.path.insert(1, here)
    sys.path[0] = os.path.dirname(os.path.realpath(DREAMPI))     # dreampi's own modules, never this folder's
    runpy.run_path(DREAMPI, run_name="__main__")


def main(argv):
    run(argv, "_sb_answer", _answer_patch)


if __name__ == "__main__":
    main(sys.argv[1:])
