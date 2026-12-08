"""The session's measurements in one place (#20 step 2): summary.json's "measure", the compact copy each helper sends
its lab peer, and the summary screen's lines that END carries to both Saturns (and so to each SD record).

From what the steps and the clocks already gave, nothing measured here:
  legs      the round trip of each leg, apart: this console's modem leg (lab_stamps: every PONG between steps and
            every LINE echo; LINE's per-direction variation), the lab peer's (its compact copy), and the
            helper-to-helper internet leg (H1, 60 Hz all session): min, median, p95, p99, jitter, the distribution
            over time
  line      each LINE: the disc's round trip, loss (lost / up packets) and throughput up and down (bytes / its fields)
  connect   each DIAL: the CONNECT line and rate, ATD -> CONNECT on the disc, and the DreamPi's ATA -> CONNECT when the
            lab answer wrapper logged it
  hold      the long pause (S4 HOLD): per rate step what the helper sent before and in the pause, what the disc read
            after it (the path's backlog: the helper is silent then), intact up to the first gap or overrun, and
            fifohold's verdict (R11, claude/fifo-hold-test): DROP on an overrun or a gap; HOLD with neither and more
            than the UART's 16 bytes read after the pause; else UNDECIDED. "Path held up to" is the most a HOLD step
            read after its pause: the WHOLE path's backlog (the NetLink's ring, the DreamPi, the sockets and the
            helper), never the NetLink's own capacity (R11's step 2 review, 6); "drops after" the fewest intact bytes
            of a DROP step
  stress    the input stress step's report (lab_seats.stress_report)
  stalls    each S5 window's stall fields over its runs, by delay mode
"""

import re

import labwire as lw

FIELD_S = 1001 / 60000.0        # NTSC
FIFO = 16
FPS_FLOOR = 55.0                # a console under this many fields a second in a window is flagged (NTSC: 59.94)


def _ms256(v):
    return None if v is None else round(v / 256.0 * FIELD_S * 1000, 1)


def _runs(lab, cond):
    s = lab.session
    return [r for r in (s.history if s is not None else []) if cond(r)]


def _fields(run):
    """The fields the step ran on the disc (its common block), or None: never the planned count."""
    com = (run.whole or {}).get("common") or {}
    try:
        n = com["end"][0] - com["start"][0]
    except (KeyError, TypeError, IndexError):
        return None
    return n if n > 0 else None


def _rate(n, fields):
    return None if n is None or not fields else int(n / (fields * FIELD_S))


def line_rows(lab):
    out = []
    for r in _runs(lab, lambda r: r.step.probe == lw.P_LINE and r.result):
        res, fields = r.result, _fields(r)
        q = res.get("rtt256") or {}
        up = res.get("up_packets")
        out.append(dict(step=r.step.name, outcome=r.outcome, rtt_ms={k: _ms256(q.get(k)) for k in q},
                        loss=round(res.get("lost", 0) / float(up), 4) if up else None,
                        up_Bps=_rate(res.get("up_bytes"), fields), down_Bps=_rate(res.get("down_bytes"), fields)))
    return out


def connect_rows(lab):
    out = []
    for r in _runs(lab, lambda r: r.step.probe == lw.P_DIAL and r.result):
        res = r.result
        m = re.search(r"CONNECT\s+(\d+)", res.get("connect") or "")
        ans = [e for e in (r.helper.get("wrapper") or []) if e.get("ev") in ("answer", "answered")]
        a = next((e["t"] for e in ans if e["ev"] == "answer"), None)
        b = next((e["t"] for e in ans if e["ev"] == "answered" and e.get("connect")), None)
        out.append(dict(step=r.step.name, setup=r.step.meta.get("setup"), connect=res.get("connect"),
                        rate=int(m.group(1)) if m else None,
                        atd_s=None if res.get("atd_fields") is None else round(res["atd_fields"] * FIELD_S, 2),
                        answer_s=round(b - a, 2) if a is not None and b is not None else None,
                        fallback=res.get("fallback")))
    return out


def hold_rows(lab):
    """Each S4 HOLD step's rate steps with fifohold's verdict."""
    out = []
    for r in _runs(lab, lambda r: r.step.probe == lw.P_FIFO and r.step.meta.get("hold") and r.result):
        p, h = r.params, r.helper.get("fifo_hold") or {}
        rows = []
        for k, s in enumerate(r.result.get("steps", [])):
            d = s.get("hold") or {}

            def g(key):
                v = h.get(key) or []
                return v[k] if k < len(v) else None
            if s["overruns"] or s["lost"]:
                verdict = "DROP"
            elif d.get("after", 0) > FIFO:
                verdict = "HOLD"
            else:
                verdict = "UNDECIDED"
            rows.append(dict(offered_per_field=round((p["start_bps"] + k * p["step_bps"]) / 60.0, 1),
                             sent_before=g("sent_before"), sent_pause=g("sent_pause"), read_before=d.get("before"),
                             held=d.get("after"), intact=d.get("intact"), first_read=d.get("first"),
                             drain_fields=d.get("drain"), overruns=s["overruns"], lost=s["lost"], most=s["most"],
                             slow_ms=g("slow_ms"), slowed_at=g("slowed_at"), shed=g("shed"), verdict=verdict))
        held = [x["held"] for x in rows if x["verdict"] == "HOLD"]
        drop = [x["intact"] for x in rows if x["verdict"] == "DROP"]
        out.append(dict(step=r.step.name, reads=p.get("reads"), outcome=r.outcome, steps=rows,
                        path_held_up_to=max(held) if held else None, drops_after=min(drop) if drop else None,
                        what="the whole path's backlog: ring + DreamPi + socket + helper",
                        slowed=any(x["slowed_at"] is not None for x in rows),
                        verdicts=sorted({x["verdict"] for x in rows})))
    return out


def stall_rows(lab):
    out = []
    for r in _runs(lab, lambda r: r.step.probe == lw.P_SEAT and r.result):
        h, res = r.helper.get("seats") or {}, r.result
        out.append(dict(step=r.step.name, mode=h.get("delay_mode"), delay=h.get("delay"), runs=res.get("runs"),
                        seats=h.get("seats"),
                        stall_fields=res.get("stall_fields"), stalls=res.get("stalls"),
                        stall_rate=round(res["stall_fields"] / float(res["runs"]), 4)
                        if res.get("runs") and res.get("stall_fields") is not None else None,
                        stress=bool(r.step.meta.get("stress")), console_fps=h.get("console_fps"),
                        stalls_net=h.get("stalls_net"), stalls_pace=h.get("stalls_pace")))
    return out


def stall_split_of(rows):
    """[network-late, pace] stalled runs over the windows (lab_seats.stall_split), or None when none has them."""
    got = [x for x in rows if x.get("stalls_net") is not None and x.get("stalls_pace") is not None]
    return [sum(x["stalls_net"] for x in got), sum(x["stalls_pace"] for x in got)] if got else None


def fps_flags(lab):
    """A flag for each window a console ran under FPS_FLOOR (R11's step 2 review, 8): never a fail, but its numbers are
    not a real Saturn's."""
    return ["console %s ran %s at %.1f fields/s, under %.0f" % (lab.label, x["step"], x["console_fps"], FPS_FLOOR)
            for x in stall_rows(lab) if x["console_fps"] is not None and x["console_fps"] < FPS_FLOOR]


def stress_of(lab):
    rs = _runs(lab, lambda r: r.step.meta.get("stress") and (r.helper.get("seats") or {}).get("stress"))
    return rs[-1].helper["seats"]["stress"] if rs else None


def _q(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def stress_compact(st):
    """The input stress for the screen: max changes/s, intact, our press to effect (median, p95) and our changes that
    came late; with no own seat in the report its timing and lateness are unknown (None), not 0 (R11's step 4
    approval, F3)."""
    if st is None:
        return None
    own = next((s for s in st.get("seats", []) if s["own"]), None)
    return dict(max=st["max_changes_per_s"], intact=st["intact"],
                own=[_q(own, "delay_fields", "median"), _q(own, "delay_fields", "p95")],
                stalls=None if own is None else sum(lv.get("late", 0) for lv in own.get("levels", [])))


def mine(lab):
    """This console's compact numbers for the lab peer's screen (a datagram: well under 2 KB)."""
    leg = lab.stamps.modem_summary()
    pong, line = leg.get("pong") or {}, leg.get("line") or {}
    lines = [x for x in line_rows(lab)]
    holds = hold_rows(lab)
    st = stress_of(lab)
    stalls = [x for x in stall_rows(lab) if not x["stress"]]
    fps = [x["console_fps"] for x in stall_rows(lab) if x["console_fps"]]
    return dict(
        label=lab.label,
        modem=dict(line=[_q(line, "rtt_ms", "p50"), _q(line, "rtt_ms", "p95")],
                   ping=[_q(pong, "rtt_ms", "p50"), _q(pong, "rtt_ms", "p95")], jitter=line.get("jitter_ms"),
                   n=[line.get("samples", 0), pong.get("samples", 0)]),
        loss=max((x["loss"] for x in lines if x["loss"] is not None), default=None),
        up=max((x["up_Bps"] for x in lines if x["up_Bps"] is not None), default=None),
        down=max((x["down_Bps"] for x in lines if x["down_Bps"] is not None), default=None),
        connect=[[c["rate"], c["atd_s"], c["answer_s"]] for c in connect_rows(lab)][-8:],
        hold={"x%s" % h["reads"]: [h["path_held_up_to"], h["drops_after"], h["slowed"]] for h in holds},
        stress=stress_compact(st),
        stalls=[[x["mode"], x["delay"], x["stall_rate"], x.get("seats")] for x in stalls],
        split=stall_split_of(stall_rows(lab)),
        fps=round(sum(fps) / len(fps), 1) if fps else None)


def measure(lab):
    """summary.json's "measure": every number above in full, the lab peer's compact copy and the screen's lines."""
    h1 = lab.stamps.h1_summary()
    me = mine(lab)
    peer = (lab.peer_state or {}).get("mine")
    out = dict(console=lab.label,
               legs=dict(modem={lab.label: lab.stamps.modem_summary()}, internet=h1,
                         peer_modem={peer["label"]: peer["modem"]} if peer else {}),
               line=line_rows(lab), connect=connect_rows(lab), hold=hold_rows(lab), stress=stress_of(lab),
               stalls=stall_rows(lab), mine=me, peer=peer)
    out["screen"] = screen(lab, me, peer, h1)
    return out


def _n(v, fmt="%d"):
    return "--" if v is None else fmt % v


def screen(lab, me=None, peer=None, h1=None):
    """The summary screen's lines (38 characters at most, 18 at most): both consoles' numbers, ours first."""
    me = me if me is not None else mine(lab)
    peer = peer if peer is not None else (lab.peer_state or {}).get("mine")
    h1 = h1 if h1 is not None else lab.stamps.h1_summary()
    both = [me] + ([peer] if peer else [])
    out = ["MEASURED %s  console %s" % ("S%07X" % lab.sid if lab.sid is not None else "", lab.label),
           "RTT ms med/p95 L=line P=ping j=jitter"]
    for x in both:
        m = x["modem"]
        ln, pg = m.get("line") or [None, None], m.get("ping") or [None, None]
        out.append(" modem %s L %s/%s P %s/%s j%s" % (x["label"], _n(ln[0]), _n(ln[1]), _n(pg[0]), _n(pg[1]),
                                                     _n(m.get("jitter"), "%.1f")))
    r = h1.get("rtt_ms") or {}
    out.append(" internet %s/%s p99 %s j%s" % (_n(r.get("p50")), _n(r.get("p95")), _n(r.get("p99")),
                                              _n(h1.get("jitter_ms"), "%.1f")))
    out.append("LOSS " + "  ".join("%s %s%%" % (x["label"], _n(None if x["loss"] is None else x["loss"] * 100, "%.1f"))
                                   for x in both))
    for x in both:
        out.append("THRU %s up %s down %s B/s" % (x["label"], _n(x["up"]), _n(x["down"])))
    con = []
    for x in both:
        c = x["connect"][-1] if x["connect"] else [None, None, None]
        con.append("%s %s %ss" % (x["label"], _n(c[0]), _n(c[1], "%.1f")))
    out.append("CONNECT " + "  ".join(con))
    out.append("PATH HELD (ring+DreamPi+socket+helper)")
    for x in both:
        hs = x.get("hold") or {}
        parts = []
        for k in sorted(hs):
            up, drop, _ = hs[k]
            parts.append("%s %s" % (k, ("%dB" % up) if up is not None else ("drop@%sB" % _n(drop))))
        out.append(" %s %s" % (x["label"], " ".join(parts) or "--"))
    for x in both:
        s = x.get("stress")
        if s is None:
            out.append("INPUT %s --" % x["label"])
            continue
        out.append("INPUT %s press->play %s/%s f, %s late" % (x["label"], _n(s["own"][0]), _n(s["own"][1]),
                                                             _n(s.get("stalls"))))
        mx = s["max"]
        out.append("  %s, intact %s" % ("no level clean" if mx == 0 else "max %s changes/s" % _n(mx),
                                        "YES" if s["intact"] else "NO"))
    st = me.get("stalls") or []
    by_seats = {}
    for x in st:                                        # the fixed delays' stall rates, a line per seat config
        if x[0] == "fixed":
            by_seats.setdefault(x[3] if len(x) > 3 else None, []).append(x)
    for seats in sorted(by_seats, key=lambda v: -(v or 0)):
        out.append("STALL %s d" % ("%s seats" % seats if seats else "") + " d".join(
            "%s %s%%" % (x[1], _n(None if x[2] is None else x[2] * 100, "%.1f")) for x in by_seats[seats][:3]))
    sp = []
    for x in both:                                      # stalled runs: network-late / pace (lab_seats.stall_split)
        n, p = x.get("split") or [0, 0]
        sp.append("%s %d/%d%%" % (x["label"], round(100.0 * n / (n + p)), 100 - round(100.0 * n / (n + p)))
                  if n + p else "%s --" % x["label"])
    out.append("STALL net/pace " + " ".join(sp))
    drift = h1.get("drift_ppm")
    out.append("FPS " + "  ".join("%s %s" % (x["label"], _n(x.get("fps"), "%.1f")) for x in both) +
               ("  drift %.1fppm" % drift if drift is not None else ""))
    return [l[:38] for l in out][:20]

