#!/usr/bin/env python
"""The lab answer wrapper for the #20 measurement session. DreamPi's own dreampi.py runs unchanged (as
dreampi_answer.py does). For a switchboard dial code, while the lab helper's control file is live, the setup's commands
go to the answering modem one at a time before ATA. After the call, the modem's stats are read and ATZ restores its
defaults before DreamPi's own reset. Every command and reply goes to the results file. Never AT&W.
  SB_LAB_CTL (control, JSON), SB_LAB_OUT (results, JSON lines); helper/lab/dreampi_lab.sh runs it.
Python 2.7 (DreamPi's python) and 3."""

import inspect
import io
import json
import logging
import os
import sys
import time

import dreampi_answer

log = logging.getLogger("dreampi")
CTL = os.environ.get("SB_LAB_CTL", "/tmp/sb_lab_ctl.json")
OUT = os.environ.get("SB_LAB_OUT", "/tmp/sb_lab_out.jsonl")


def read_control(path, now):
    """The control file as a dict, or None if it is absent, unreadable or past its deadline."""
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            c = json.load(f)
        if not isinstance(c, dict) or float(c.get("deadline", 0)) <= now:
            return None
        return dict(setup=str(c.get("setup", "")), answer_at=[str(x) for x in c.get("answer_at", [])],
                    stats_at=[str(x) for x in c.get("stats_at", [])], deadline=float(c["deadline"]))
    except (IOError, OSError, ValueError, TypeError):
        return None


def record(path, event, now):
    """One JSON line, with its time t."""
    event = dict(event, t=now)
    with io.open(path, "a", encoding="utf-8") as f:
        f.write(u"%s\n" % json.dumps(event, sort_keys=True))


def send_alone(ser, cmd, clock, sleep, limit=3.0):
    """One command, its reply lines until OK or ERROR (or limit s): ("OK" | "ERROR" | "TIMEOUT", lines)."""
    ser.write(cmd.encode("ascii") + b"\r\n")
    start, line, lines = clock(), b"", []
    while clock() - start < limit:
        c = ser.read(1)
        if not c:
            sleep(0.01)
            continue
        if c != b"\n":
            line += c
            continue
        text, line = line.strip().decode("ascii", "replace"), b""
        if not text or text == cmd:
            continue
        if text in ("OK", "ERROR"):
            return text, lines
        lines.append(text)
    return "TIMEOUT", lines


def check(mod):
    """None if netlink has what the lab wraps, as wrapped; else why not (the lab then refuses to start)."""
    cls = getattr(mod, "Netlink", None)
    if cls is None:
        return "netlink has no Netlink"
    for name in ("modem_answer", "reset"):
        fn = getattr(cls, name, None)
        if fn is None:
            return "netlink.Netlink has no %s" % name
        fn = getattr(fn, "__func__", fn)
        try:
            spec = inspect.getfullargspec(fn) if hasattr(inspect, "getfullargspec") else inspect.getargspec(fn)
        except TypeError:
            return "netlink.Netlink.%s is not a plain method" % name
        if spec.args != ["self"] or spec.varargs or getattr(spec, "varkw", getattr(spec, "keywords", None)):
            return "netlink.Netlink.%s takes (%s), not (self)" % (name, ", ".join(spec.args))
    return None


def patch_lab(mod, ctl_path=CTL, out_path=OUT, clock=time.time, sleep=time.sleep):
    """The lab wraps, on top of dreampi_answer's. False if netlink lacks what we wrap."""
    cls = getattr(mod, "Netlink", None)
    orig_answer = getattr(cls, "modem_answer", None)
    orig_reset = getattr(cls, "reset", None)
    if orig_answer is None or orig_reset is None:
        return False

    def modem_answer(self):
        c = read_control(ctl_path, clock()) if getattr(self, "dial_string", None) in dreampi_answer.CODES else None
        if c is not None:
            self._sb_lab = c                        # set first: whatever part of the setup went through, reset undoes
            try:
                ser = self.modem._serial
                for cmd in c["answer_at"]:
                    result, lines = send_alone(ser, cmd, clock, sleep)
                    record(out_path, dict(ev="answer_at", setup=c["setup"], cmd=cmd, result=result, lines=lines),
                           clock())
            except Exception:
                log.exception("lab: sending the setup %s failed; answering anyway", c["setup"])
        return orig_answer(self)

    cls.modem_answer = modem_answer

    def reset(self):
        c = getattr(self, "_sb_lab", None)
        try:
            if c is not None:
                self._sb_lab = None
                ser = self.modem._serial
                for cmd in c["stats_at"]:
                    result, lines = send_alone(ser, cmd, clock, sleep, limit=5.0)
                    record(out_path, dict(ev="stats", setup=c["setup"], cmd=cmd, result=result, lines=lines), clock())
                result, lines = send_alone(ser, "ATZ", clock, sleep)
                record(out_path, dict(ev="restore", setup=c["setup"], cmd="ATZ", result=result, lines=lines), clock())
        except Exception:
            log.exception("lab: reading stats or restoring the modem failed")
        return orig_reset(self)                     # DreamPi's own reset runs whatever happened above

    cls.reset = reset
    return True


try:
    import __builtin__ as builtins
except ImportError:
    import builtins

_import = builtins.__import__


def _hook(name, *args, **kwargs):
    m = _import(name, *args, **kwargs)
    if name == "netlink" and getattr(m, "_sb_lab", None) is None:
        why = check(m)
        if why:
            sys.stderr.write("lab: %s; the lab does not run (DreamPi is unchanged)\n" % why)
            sys.stderr.flush()
            os._exit(3)
        m._sb_answer = dreampi_answer.patch(m)
        m._sb_lab = patch_lab(m)
    return m


def main(argv):
    import runpy
    builtins.__import__ = _hook
    sys.argv = [dreampi_answer.DREAMPI] + list(argv)
    sys.path.insert(1, os.path.dirname(os.path.abspath(__file__)))        # dreampi_answer stays importable ...
    sys.path[0] = os.path.dirname(os.path.realpath(dreampi_answer.DREAMPI))   # ... and DreamPi's own modules come first
    runpy.run_path(dreampi_answer.DREAMPI, run_name="__main__")


if __name__ == "__main__":
    main(sys.argv[1:])
