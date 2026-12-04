#!/usr/bin/env python
"""The lab answer wrapper for the #20 measurement session. DreamPi's own dreampi.py runs unchanged (as
dreampi_answer.py does). For a switchboard dial code, while the lab helper's control file is live, the setup's commands
go to the answering modem one at a time before ATA. After the call, the modem's stats are read and ATZ restores its
defaults before DreamPi's own reset. Every command and reply goes to the results file. Never AT&W.
  SB_LAB_CTL (control, JSON), SB_LAB_OUT (results, JSON lines); helper/lab/dreampi_lab.sh runs it.
Python 2.7 (DreamPi's python) and 3."""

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


def patch_lab(mod, ctl_path=CTL, out_path=OUT, clock=time.time, sleep=time.sleep):
    """The lab wraps, on top of dreampi_answer's. False if netlink lacks what we wrap."""
    cls = getattr(mod, "Netlink", None)
    orig_answer = getattr(cls, "modem_answer", None)
    if orig_answer is None:
        return False

    def modem_answer(self):
        c = read_control(ctl_path, clock()) if getattr(self, "dial_string", None) in dreampi_answer.CODES else None
        if c is not None:
            ser = self.modem._serial
            for cmd in c["answer_at"]:
                result, lines = send_alone(ser, cmd, clock, sleep)
                record(out_path, dict(ev="answer_at", setup=c["setup"], cmd=cmd, result=result, lines=lines), clock())
            self._sb_lab = c
        return orig_answer(self)

    cls.modem_answer = modem_answer
    return True
