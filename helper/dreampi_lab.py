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
import re
import sys
import time

import dreampi_answer

log = logging.getLogger("dreampi")
CTL = os.environ.get("SB_LAB_CTL", "/run/sb-lab/ctl.json")
OUT = os.environ.get("SB_LAB_OUT", "/run/sb-lab/out.jsonl")
CTL_UID = os.environ.get("SB_LAB_UID")      # besides root, the only owner a control file may have (dreampi_lab.sh sets it)


def trusted(path, uid=None):
    """True if only root (or uid) can have written path: owned by one of them, and no group or other write bit."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    if not hasattr(os, "getuid"):               # no owners to check (the Windows test host)
        return True
    owners = (0, int(uid)) if uid not in (None, "") else (0,)
    return st.st_uid in owners and not (st.st_mode & 0o022)


_PEEK = re.compile(r"%![0-9a-f]{2}(?![0-9a-f])")


def refused(cmd):
    """Never anything that changes a modem for good (#20): &W (store a profile), &Y (power-up profile), &Z (stored
    numbers), ** (load code) or a %! write (%!aammvv; only the %!aa peek is allowed). Any case, anywhere in the
    line; a control file that asks for one is refused whole."""
    c = "".join(cmd.split()).lower()            # modems ignore spaces in a command line (V.250): AT& W is AT&W
    if "&w" in c or "&y" in c or "&z" in c or "**" in c:
        return True
    i = c.find("%!")
    while i >= 0:
        if not _PEEK.match(c, i):
            return True
        i = c.find("%!", i + 2)
    return False


def read_control(path, now, uid=None):
    """The control file as a dict, or None if it is absent, unreadable, past its deadline, writable by anyone but
    root (or uid), or asks for AT&W."""
    if not trusted(path, CTL_UID if uid is None else uid):
        return None
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            c = json.load(f)
        if not isinstance(c, dict) or float(c.get("deadline", 0)) <= now:
            return None
        c = dict(setup=str(c.get("setup", "")), answer_at=[str(x) for x in c.get("answer_at", [])],
                 stats_at=[str(x) for x in c.get("stats_at", [])], deadline=float(c["deadline"]))
    except (IOError, OSError, ValueError, TypeError):
        return None
    if any(refused(x) for x in c["answer_at"] + c["stats_at"]):
        log.warning("lab: %s asks for a command that changes the modem for good; the whole file is refused", path)
        return None
    return c


def record(path, event, now):
    """One JSON line, with its time t."""
    event = dict(event, t=now)
    with io.open(path, "a", encoding="utf-8") as f:
        f.write(u"%s\n" % json.dumps(event, sort_keys=True))


def _note(path, event, now):
    """record, never fatal: the answer goes on whatever the log does."""
    try:
        record(path, event, now)
    except Exception:
        log.exception("lab: could not log %s", event.get("ev"))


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


def patch_lab(mod, ctl_path=CTL, out_path=OUT, clock=time.time, sleep=time.sleep, uid=None):
    """The lab wraps, on top of dreampi_answer's. False if netlink lacks what we wrap."""
    cls = getattr(mod, "Netlink", None)
    orig_answer = getattr(cls, "modem_answer", None)
    orig_reset = getattr(cls, "reset", None)
    if orig_answer is None or orig_reset is None:
        return False

    def modem_answer(self):
        c = read_control(ctl_path, clock(), uid) if getattr(self, "dial_string", None) in dreampi_answer.CODES else None
        self._sb_lab_setup = c is not None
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
        if c is None:
            return orig_answer(self)
        _note(out_path, dict(ev="answer", setup=c["setup"]), clock())       # #20 step 2: ATA to CONNECT, timed
        ok = orig_answer(self)
        _note(out_path, dict(ev="answered", setup=c["setup"], connect=bool(ok), lines=list(dreampi_answer.LAST)),
              clock())
        return ok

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


def _patch(m):
    why = check(m)
    if why:
        sys.stderr.write("lab: %s; the lab does not run (DreamPi is unchanged)\n" % why)
        sys.stderr.flush()
        os._exit(3)
    m._sb_answer = dreampi_answer.patch(m)
    return patch_lab(m)


def main(argv):
    dreampi_answer.run(argv, "_sb_lab", _patch, here=os.path.dirname(os.path.abspath(__file__)))


if __name__ == "__main__":
    main(sys.argv[1:])
