#!/usr/bin/env python3
"""Tonight's results sheet: one line per lockstep session on the DreamPi's helper, with the answering modem's setting
(play_modem.sh's journal lines, checked against what the wrapper recorded at the answer), the lag probe's R-F runs,
pauses/min and presses, and the keep-line outcomes. A Mac sbemu helper log adds the peer console's view (same sid).

  /usr/bin/python3 rig/tonight_sheet.py [--since "2026-12-09 19:00"] [--pi pi@10.0.0.70] [--mac-log FILE]
  /usr/bin/python3 rig/tonight_sheet.py --helper-log F [--switch-log F] [--wrapper-out F] [--mac-log F]   (offline)

The DreamPi's logs are read as `journalctl -o short-unix` (epoch first); a plain sbhelper log line has no epoch and is
matched only by session id."""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

SWB = Path(__file__).resolve().parent.parent
OUT_JSONL = "/run/sb-lab/out.jsonl"

R_EPOCH = re.compile(r"^(\d{9,}\.\d+)\s")
R_CALL = re.compile(r"\bcall (\d+) open from ")
R_BEGIN = re.compile(r"\blockstep ([0-9A-F]{8}): (seat \d+|watching) of (\d+), delay (\d+), game ([0-9A-F]{8})")
R_SID = re.compile(r"\blockstep ([0-9A-F]{8})\b")
R_SHIFT = re.compile(r"\blockstep ([0-9A-F]{8}): input delay \d+ -> (\d+) frames")
R_END = re.compile(r"\blockstep ([0-9A-F]{8}) ended \(([^)]*)\): .*?delay (\d+)")
R_RTT = re.compile(r"round trip (\d+) ms")
R_SUMMARY = re.compile(r"\blag probe summary (\{.*\})\s*$")
R_NOPROBE = re.compile(r"\blag probe: our Saturn's hook sends no probe")
R_KEEP = re.compile(r"\bkeep-line: (return: )?(?:(reattached) after ([\d.]+) s|no reattach after ([\d.]+) s: (hanging up)|"
                    r"the call ended ([\d.]+) s after)")
R_LOADING = re.compile(r"\bLOADING ([0-9A-F]{8}) (.+)$")
R_SWITCH = re.compile(r"\bmodem setting (\S+)")


def epoch(line):
    m = R_EPOCH.match(line)
    return float(m.group(1)) if m else None


def games():
    """match_id (hex) -> disc name, from games.json."""
    try:
        return {d["match_id"].upper(): d["disc"] for d in json.loads((SWB / "games.json").read_text())["discs"]
                if d.get("match_id")}
    except (OSError, ValueError, KeyError):
        return {}


def _run(t, call_t, name, launch, sid=None, game=None, delay=None, seats=None):
    return dict(sid=sid, t=t, call_t=call_t, seats=seats, delay=delay, game=game, name=name, end=None, rtt=None,
                probe=None, noprobe=False, launch=launch, ret=None)


def sessions(lines):
    """The helper's lockstep sessions in order, and each launch that hung up before one began (sid None): dicts with
    sid, t, call_t, seats, delay, game, name, end, rtt, probe, noprobe, launch and ret (keep-line: (what, seconds))."""
    runs, by_sid, call_t, launch, name, last_t = [], {}, None, None, None, None
    for line in lines:
        t = epoch(line)
        last_t = t if t is not None else last_t
        m = R_CALL.search(line)
        if m:
            call_t, launch, name = last_t, None, None
            continue
        m = R_LOADING.search(line)
        if m:
            name = (m.group(1), m.group(2).strip())
            continue
        m = R_BEGIN.search(line)
        if m:
            nm = name[1] if name and name[0] == m.group(5) else None
            r = _run(last_t, call_t, nm, launch, m.group(1), m.group(5), int(m.group(4)), int(m.group(3)))
            runs.append(r)
            by_sid[r["sid"]] = r
            launch = None
            continue
        m = R_KEEP.search(line)
        if m:
            ret = bool(m.group(1))
            what = ("reattached", m.group(3)) if m.group(2) else ("hung up", m.group(4)) if m.group(5) else \
                ("call ended", m.group(6))
            what = (what[0], float(what[1]))
            if ret and runs and runs[-1]["end"] is not None:
                runs[-1]["ret"] = what
            elif not ret and what[0] == "reattached":
                launch = what
            elif not ret:
                runs.append(_run(last_t, call_t, name[1] if name else None, what, game=name[0] if name else None))
            continue
        m = R_SUMMARY.search(line)
        if m and runs and runs[-1]["sid"]:
            try:
                runs[-1]["probe"] = json.loads(m.group(1))
            except ValueError:
                pass
            continue
        if R_NOPROBE.search(line) and runs and runs[-1]["sid"]:
            runs[-1]["noprobe"] = True
            continue
        m = R_SHIFT.search(line)
        if m and m.group(1) in by_sid:
            by_sid[m.group(1)]["delay"] = int(m.group(2))
            continue
        m = R_END.search(line)
        if m and m.group(1) in by_sid:
            r = by_sid[m.group(1)]
            r["end"], r["delay"] = m.group(2), int(m.group(3))
            rt = R_RTT.search(line)
            r["rtt"] = int(rt.group(1)) if rt else None
    return runs


def switches(lines):
    """[(t, setting)] from play_modem.sh's journal lines."""
    out = []
    for line in lines:
        t, m = epoch(line), R_SWITCH.search(line)
        if t is not None and m:
            out.append((t, m.group(1)))
    return out


def wrapper_events(lines):
    out = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and "t" in e:
            out.append(e)
    return out


def v1_fields(lines):
    """AT&V1's report ("PROTOCOL.......... LAPM") as a dict."""
    kv = {}
    for x in lines:
        k, _, v = x.partition("..")
        kv[k.strip()] = v.strip(". ")
    return kv


def trained(a):
    """The modulation the answering modem reported in its answer (+MCR:/+MRR:, with +MR=2 set), or None."""
    mcr = [x.split(":", 1)[1].strip() for x in a.get("lines", []) if x.startswith("+MCR:")]
    mrr = [x.split(":", 1)[1].strip() for x in a.get("lines", []) if x.startswith("+MRR:")]
    return " ".join(mcr[-1:] + mrr[-1:]) or None


def after(events, a):
    """The stats the wrapper read after answer a (up to the next answer): {cmd: lines}."""
    out = {}
    for e in events:
        if e["t"] <= a["t"]:
            continue
        if e.get("ev") == "answered":
            break
        if e.get("ev") == "stats":
            out.setdefault(e.get("cmd"), e.get("lines", []))
    return out


def line_of(events, t):
    """The wrapper's answer for the call that carries a session (the last `answered` up to 15 s before the call
    opened on the helper) and the AT&V1 after it: (setup, connect, "PROTOCOL rate [modulation]") or None."""
    if t is None:
        return None
    ans = [e for e in events if e.get("ev") == "answered" and t - 15 <= e["t"] <= t + 5]
    if not ans:
        return None
    a = ans[-1]
    link, v1 = None, after(events, a).get("AT&V1")
    if v1 is not None:
        kv = v1_fields(v1)
        link = "%s %s/%s" % (kv.get("PROTOCOL", "?"), kv.get("LAST TX rate", "?").split()[0],
                             kv.get("LAST RX rate", "?").split()[0])
    mod = trained(a)
    if mod:
        link = "%s %s" % (link, mod) if link else mod
    return a.get("setup"), a.get("connect"), link


def calls(events):
    """One line per call the wrapper answered: the setting, what the answer said (+MCR:/+MRR:, CONNECT), and after
    it AT&V1's protocol, compression and highest rates and the modem's +MS as it was set."""
    out = []
    for a in (e for e in events if e.get("ev") == "answered"):
        st = after(events, a)
        kv = v1_fields(st.get("AT&V1", []))
        ms = [x for x in st.get("AT+MS?", []) if x.startswith("+MS")]
        connect = [x for x in a.get("lines", []) if "CONNECT" in x]

        def rate(k):
            return kv[k].split()[0] if kv.get(k) else "?"
        out.append("%s %-14s %-15s %-14s %s/%s %s/%s %s" % (
            time.strftime("%H:%M:%S", time.localtime(a["t"])), a.get("setup") or "?",
            connect[-1] if connect else ("CONNECT" if a.get("connect") else "no CONNECT"),
            trained(a) or "(no +MCR)", kv.get("PROTOCOL", "?"), kv.get("COMPRESSION", "?"),
            rate("HIGHEST TX rate"), rate("HIGHEST RX rate"), ms[-1] if ms else ""))
    return out


def setting_of(sw, t):
    s = [name for at, name in sw if t is not None and at <= t]
    return s[-1] if s else None


def stat(x):
    return "%d/%d/%d" % (x["median"], x["p90"], x["p99"]) if x else "-"


def probe_text(p, noprobe):
    if p is None:
        return "probe: none (no PROBE=1 hook)" if noprobe else "probe: no summary"
    return "own %s peer %s p/min %s presses %d/%d noreact %d" % (
        stat(p.get("own")), stat(p.get("peer")), p.get("pauses_per_min", "?"), p.get("resolved", 0),
        p.get("presses", 0), p.get("unmoved", 0))


def keep_text(k):
    return "%s %.1fs" % k if k else "-"


def setting_text(sw, ev, t):
    """The wrapper's own record of the answer, checked against the switch's journal; [the line as AT&V1 saw it]."""
    said, got = setting_of(sw, t), line_of(ev, t)
    if not got:
        return (said or "unknown") + " [no wrapper answer]"
    return got[0] + ("" if said in (None, got[0]) else "(journal %s!)" % said) + \
        " [%s]" % (got[2] or ("no stats" if got[1] else "no CONNECT"))


def sheet(helper, switch=(), wrapper=(), mac=(), names=None):
    names = games() if names is None else names
    sw, ev = switches(switch), wrapper_events(wrapper)
    macs = {r["sid"]: r for r in sessions(mac) if r["sid"]}
    out = ["time     setting [line]               game        d  rtt    R-F runs med/p90/p99 (lag probe)   "
           "launch / return   (time: this Mac's clock)"]
    for r in sessions(helper):
        when = time.strftime("%H:%M:%S", time.localtime(r["t"])) if r["t"] else "--:--:--"
        setting = setting_text(sw, ev, r["call_t"] if r["call_t"] is not None else r["t"])
        game = r["name"] or names.get(r["game"], r["game"] or "?")
        if not r["sid"]:
            out.append("%s %-28s %-11s launch %s, no session" % (when, setting, game, keep_text(r["launch"])))
            continue
        if r["probe"]:
            game = "%s(%s)" % (game, r["probe"].get("game"))
        out.append("%s %-28s %-11s %d %5s  %s  launch %s / return %s%s" % (
            when, setting, game, r["delay"], "%dms" % r["rtt"] if r["rtt"] else "?", probe_text(r["probe"], r["noprobe"]),
            keep_text(r["launch"]), keep_text(r["ret"]), "" if r["end"] else "  (still running)"))
        m = macs.get(r["sid"])
        if m:
            out.append("  mac %s: delay %d, %s" % (r["sid"], m["delay"], probe_text(m["probe"], m["noprobe"])))
    if len(out) == 1:
        out.append("(no lockstep sessions in the helper log)")
    c = calls(ev)
    if c:
        out += ["", "calls    setting        answer          trained        protocol/comp highest tx/rx  "
                "+MS as set"] + c
    return "\n".join(out)


def ssh(host, cmd):
    p = subprocess.run(["ssh", "-o", "ConnectTimeout=8", host, cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=60)
    if p.returncode:
        sys.stderr.write("tonight_sheet: %s: %s" % (cmd, p.stderr))
    return p.stdout.splitlines()


def read(path):
    return Path(path).read_text(errors="replace").splitlines() if path else []


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pi", default="pi@10.0.0.70")
    ap.add_argument("--since", default="today", help="journalctl --since (the DreamPi's clock is UTC)")
    ap.add_argument("--helper-log", help="offline: the helper journal (-o short-unix)")
    ap.add_argument("--switch-log", help="offline: play_modem.sh's journal (-o short-unix)")
    ap.add_argument("--wrapper-out", help="offline: the wrapper's out.jsonl")
    ap.add_argument("--mac-log", help="the Mac sbemu helper's log (matched by session id)")
    a = ap.parse_args(argv)
    if a.helper_log:
        helper, switch, wrapper = read(a.helper_log), read(a.switch_log), read(a.wrapper_out)
    else:
        since = "'%s'" % a.since.replace("'", "")
        helper = ssh(a.pi, "journalctl -q --no-pager -o short-unix -u sbhelper --since %s" % since)
        switch = ssh(a.pi, "journalctl -q --no-pager -o short-unix -t sb-play-modem --since %s" % since)
        wrapper = ssh(a.pi, "cat %s 2>/dev/null || true" % OUT_JSONL)
    print(sheet(helper, switch, wrapper, read(a.mac_log)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
