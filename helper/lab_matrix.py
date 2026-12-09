"""The session's plan (#20 data list, 14:13Z): S0-S8 as lab_session Steps, the S2 modem matrix with shuffled repeats,
the A/A controls, and the answer wrapper's control file.

SB_LAB_CTL (read by helper/dreampi_lab.py on branch aether-lab-answer; default /run/sb-lab/ctl.json): one JSON
object, mode 0644, written before each DIAL step (and again once the wrapper is started) so it is live when the
DreamPi answers the redial, and replaced as a whole:
  {"setup": "<this step's label>", "answer_at": ["AT\\N0", ...], "stats_at": ["AT&V", "AT&V1", "AT%L", "AT%Q"],
   "deadline": <epoch seconds (time.time()): the wrapper ignores the file after it>}
answer_at goes to the answering modem one command at a time before ATA; stats_at after the call, before its ATZ.
A step that must run on the untouched dreampi.service (S1, S8) removes the file instead.

M1 setups (each on both ends unless S0 recorded that a modem refused it):
  default        the Saturn's own dial; the answering modem as DreamPi sets it
  ec_off         \\N0 both ends                 comp_off     %C0 both ends
  ec_comp_off    \\N0 + %C0 both ends           (v14, \\N1 direct mode: dropped, S92161FE)
  v32b           +MS=V32B (14400) both ends     default_raw  the default dial, LINE unstamped (B5's own A/B)
"""

import json
import os
import threading
import time

import labwire as lw
import lab_seats
import lab_session as ls

SETUPS = {
    # name: (Saturn knobs ec, comp, mod, rep; Saturn extra commands; answering modem commands)
    "default": ((0, 0, 0, 0), [], []),
    "ec_off": ((1, 0, 0, 0), [], ["AT\\N0"]),
    "comp_off": ((0, 1, 0, 0), [], ["AT%C0"]),
    "ec_comp_off": ((1, 1, 0, 0), [], ["AT\\N0", "AT%C0"]),
    "v32b": ((0, 0, 3, 0), [], ["AT+MS=V32B"]),
    # the 14400 question (every call in 0FF11EF trained V.32bis 14400): +MR=2 makes the answering modem name the
    # modulation it trained (+MCR:/+MRR: before CONNECT); v34_only takes V.34 or nothing (automode off)
    "report": ((0, 0, 0, 0), [], ["AT+MR=2"]),
    "v34": ((0, 0, 4, 0), [], ["AT+MR=2", "AT+MS=V34"]),
    "v34_ecoff": ((1, 0, 4, 0), [], ["AT+MR=2", "AT+MS=V34", "AT\\N0"]),
    "v34_only": ((0, 0, 4, 0), [], ["AT+MR=2", "AT+MS=V34,0"]),
}
MATRIX = ("default", "ec_off", "comp_off", "ec_comp_off", "v32b")
STATS_AT = ["AT&V", "AT&V1", "AT%L", "AT%Q"]       # L7: settings, line level, EQM
ANSWER_STATS_AT = STATS_AT + ["AT+MS?", "AT#UD"]   # the answering modem only: its +MS as set, its call diagnostics
# what the NetLink says it is (the modem plan's first DIAL, asked before it dials; never ATI2, its ROM test)
NETLINK_IDENT_AT = ["ATI0", "ATI3", "ATI4", "ATI5", "ATI6", "AT+MS?", "ATS37?", "AT&V"]
MODEM_PLAN = ("report", "v34", "v34_only", "v34_ecoff", "report")
PROBE_CMDS = ["AT\\N0", "AT\\N1", "AT\\N2", "AT\\N3", "AT%C0", "AT%C1", "AT+MS=V32B", "AT+MS=V22B", "AT\\V1",
              "AT&V", "AT&V1", "AT%L", "AT%Q"]
REPEATS = 2
DIAL_APPLY, DIAL_QUERY = 0x01, 0x02     # a DIAL command's flags (00: probe only)
PROFILES = ("good", "typical", "bad")
# S5 (#20, 19:03Z and 22:58Z): each seat config with the delay adaptive, then fixed 12, then fixed 15, all six on the
# same lines (one virtual-seat profile, the same traces); a plan file can set any S5 step's own (lab-interface.md)
S5_PROFILE = "typical"
S5_RUNS = tuple((seats, mode, delay) for seats in lab_seats.SEAT_CONFIGS
                for mode, delay in [("adaptive", None)] + [("fixed", d) for d in lab_seats.FIXED_DELAYS])
S5_KEYS = ("seats", "mode", "delay", "profile")

# budgets in seconds and lengths in fields, from the session table (scaled by Options.scale in tests)
DIAL_BUDGET = 90
AA_FIELDS, MATRIX_FIELDS = 180 * 60, 60 * 60
SEAT_FIELDS = 300 * 60
FIFO = dict(start_bps=480, step_bps=120, steps=8, fields_per_step=120, most=48)
# the long pause (#20 step 2): 16 to 60 B a field offered in six steps; each reads 1 s, stops reading for 3 s, then
# drains 8 s with the helper silent, so what it reads after the pause is what the path held
HOLD = dict(start_bps=960, step_bps=528, steps=6, fields_per_step=720, most=48, pause_at=60, pause=180)
# S6/S7 (lab_game.py, agreed on #20 at 19:03Z): the disc, its recording (<id>.lsrec in --lab-recordings) and the frame
# every console stops at (None: the recording's end). S6 stops 1800 frames (30 s) past 7DCCCA07's split at 4160. The
# budget covers the front's return, two disc loads, the game and linktest's return.
EXIT_BUDGET = {6: 480, 7: 360}
LISTEN_MAX_S = 180.0        # after a service switch, DreamPi's `<LISTENING>` is waited for this long at most ...
LISTEN_UNKNOWN_S = 60.0     # ... or this long when its journal cannot be read
GAMES = {6: "SBWH4", 7: "SBBOMB"}
RECORDINGS = {6: "SBWH4", 7: "SBBOMB"}
STOP_FRAME = {6: 4160 + 1800, 7: None}


def _line(name, sstep, fields, stamped=1, meta=None, lead=None):
    """A LINE on the call its DIAL (lead) set up: it runs only right after that DIAL was done, and its retries dial
    again first (the DIAL does not repeat alone). Both consoles start it together (sync), so each one's B7s (hops
    5-6) come while the other's LINE runs."""
    if lead is not None:
        lead.retry = False
    return ls.Step(name, sstep, lw.P_LINE, dict(size=16, rate=0, dir=2, mode=0, fields=fields, stamped=stamped),
                   budget=int(fields / 60.0) + 20, meta=dict(meta or {}, sync=True), lead=lead)


def _dial(name, sstep, setup, label, service, probe_only=False, meta=None):
    knobs, sat_cmds, ans_cmds = SETUPS[setup]
    if probe_only:
        cmds = [(0, c) for c in PROBE_CMDS]
    else:
        cmds = [(DIAL_APPLY, c) for c in sat_cmds] + [(DIAL_QUERY, c) for c in STATS_AT]
    m = dict(setup=label, knob=setup, service=service, answer_at=[] if probe_only else ans_cmds,
             stats_at=list(PROBE_CMDS) if probe_only else list(ANSWER_STATS_AT))
    m.update(meta or {})
    return ls.Step(name, sstep, lw.P_DIAL, dict(setup=MATRIX.index(setup) if setup in MATRIX else 0, ec=knobs[0],
                                                 comp=knobs[1], mod=knobs[2], rep=knobs[3], cmds=cmds),
                   budget=DIAL_BUDGET, expect_drop=True, meta=m)


def plan(lab, which, session):
    """The Steps for this session. which: "full" (the agreed S0-S8), "short" (one of each, small, for rehearsals
    and tests), or a JSON plan file (load_plan): the full plan's steps it names, in the full plan's order, with any
    S5 step's settings it gives."""
    if isinstance(which, (list, tuple)) and all(isinstance(s, ls.Step) for s in which):
        return list(which)              # tests and rehearsals: the Steps themselves
    scale = getattr(lab.opts, "scale", 1.0) if lab is not None else 1.0
    if which == "modem":
        return modem_plan(lambda fields: max(60, int(fields * scale)))
    short = which == "short"

    def f(fields):
        return max(60, int(fields * scale)) if not short else 120

    steps = [ls.Step("S0 IDENT", 0, lw.P_IDENT, budget=300),
             _dial("S0 modem probe", 0, "default", "S0-probe", "wrapper", probe_only=True)]
    # S1: the A/A control on the untouched dreampi.service
    d = _dial("S1 dial default", 1, "default", "S1-default", "dreampi")
    steps += [d, _line("S1 A/A line", 1, f(AA_FIELDS), meta=dict(aa="S1"), lead=d)]
    # S2: the modem matrix, each setup twice, shuffled by the session id (both helpers get the same order)
    units = [(s, k) for s in (MATRIX if not short else ("default", "ec_off")) for k in range(1, REPEATS + 1)]
    units.append(("default_raw", 1))
    for setup, k in ls.shuffled(units, session):
        knob = "default" if setup == "default_raw" else setup
        label = "S2-%s-%d" % (setup, k)
        d = _dial("S2 dial %s #%d" % (setup, k), 2, knob, label, "wrapper")
        steps += [d, _line("S2 line %s #%d" % (setup, k), 2, f(MATRIX_FIELDS),
                           stamped=0 if setup == "default_raw" else 1, meta=dict(setup=label, knob=setup), lead=d)]
    # S3: the A/A control through the wrapper at defaults
    d = _dial("S3 dial default", 3, "default", "S3-default", "wrapper")
    steps += [d, _line("S3 A/A line", 3, f(AA_FIELDS), meta=dict(aa="S3"), lead=d)]
    # S4: Saturn limits
    for reads in (1, 2):
        p = dict(FIFO, reads=reads, second_at=1864 if reads == 2 else 0)
        if short:
            p.update(steps=2, fields_per_step=60)
        total = p["steps"] * p["fields_per_step"]
        steps.append(ls.Step("S4 FIFO x%d" % reads, 4, lw.P_FIFO, p, budget=int(total / 60.0) + 20,
                             raw_s=total / 60.0))
    for reads in (1, 2) if not short else (1,):
        p = dict(HOLD, reads=reads, second_at=1864 if reads == 2 else 0)
        if short:
            p.update(steps=2, fields_per_step=240, pause_at=30, pause=60)
        total = p["steps"] * p["fields_per_step"]
        steps.append(ls.Step("S4 HOLD x%d" % reads, 4, lw.P_FIFO, p, budget=int(total / 60.0) + 20,
                             raw_s=total / 60.0, meta=dict(hold=True)))
    steps.append(lab_seats.decode_step(session))
    steps.append(ls.Step("S4 XOR", 4, lw.P_XOR, dict(k=4, bytes_per_frame=8, groups=1000), budget=60))
    # the same three with the VBlank-IN interrupt off for the step (R16): C4 with it on and off
    fifo1 = next(s for s in steps if s.name == "S4 FIFO x1")
    for s in (fifo1, steps[-2], steps[-1]):
        off = ls.Step(s.name + " irq off", 4, s.probe, dict(s.params, irq=0), budget=s.budget, raw_s=s.raw_s,
                      blobs=s.blobs, meta=dict(s.meta, irq=0))
        steps.append(off)
    # S5: the #20 wire, 10 seats then 4, each with the delay adaptive, fixed 12 and fixed 15 (short: 10 adaptive)
    for seats, mode, delay in (S5_RUNS if not short else S5_RUNS[:1]):
        steps.append(lab_seats.seat_step(lab, session, S5_PROFILE, f(SEAT_FIELDS), seats=seats, mode=mode,
                                         delay=delay or lab_seats.DELAY, name=lab_seats.seat_name(seats, mode, delay)))
    # the input stress (#20 step 2): both real consoles, a 2-seat window at a fixed delay; never scaled (its script
    # is 49 s), and short: its first levels only
    steps.append(lab_seats.stress_step(lab, session, lab_seats.STRESS_FIELDS if not short else 900))
    # S6, S7: real games (EXIT; the game; the disc again, then IDENT)
    if not short:
        for sstep in (6, 7):
            steps.append(ls.Step("S%d EXIT to %s" % (sstep, GAMES[sstep]), sstep, lw.P_EXIT, dict(why=sstep),
                                 budget=EXIT_BUDGET[sstep], expect_drop=True, retry="end",
                                 meta=dict(sync=True, game=GAMES[sstep], rec=RECORDINGS[sstep],
                                           stop=STOP_FRAME[sstep], auto_budget=True)))
    # S8: the A/A control again on the untouched service, then END
    d = _dial("S8 dial default", 8, "default", "S8-default", "dreampi")
    steps += [d, _line("S8 A/A line", 8, f(AA_FIELDS), meta=dict(aa="S8"), lead=d),
              ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False)]
    if which not in ("full", "short"):
        steps = load_plan(lab, which, steps, session, f(SEAT_FIELDS))
    return steps


def modem_plan(f):
    """--lab-plan modem: the 14400 question on one console. IDENT; a DIAL whose queries ask the NetLink what it is
    (before it dials, on the call IDENT came in on); then each MODEM_PLAN setup's dial and a 60 s LINE (its round
    trips: the lag at that rate), the default with reporting first and last as the A/A pair; END."""
    steps = [ls.Step("S0 IDENT", 0, lw.P_IDENT, budget=300)]
    d = _dial("M netlink ident", 2, "report", "M-ident", "wrapper")
    d.params["cmds"] = [(DIAL_QUERY, c) for c in NETLINK_IDENT_AT]
    steps.append(d)
    for k, setup in enumerate(MODEM_PLAN, 1):
        label = "M-%s-%d" % (setup, k)
        d = _dial("M dial %s #%d" % (setup, k), 2, setup, label, "wrapper")
        steps += [d, _line("M line %s #%d" % (setup, k), 2, f(MATRIX_FIELDS), meta=dict(setup=label, knob=setup),
                           lead=d)]
    steps.append(ls.Step("S8 END", 8, lw.P_END, budget=60, retry=False))
    return steps


def load_plan(lab, path, full, session, fields):
    """A plan file (or its entries, as A's HELLO carries them to B): a JSON list, each entry a step name from the full plan (kept, in the full plan's order), or for
    S5 an object {"step": name, "seats": 10|4, "mode": "adaptive"|"fixed", "delay": N, "profile": name}: the step's
    own settings (any left out stay the full plan's). An S5 object whose name is not in the full plan is a new S5 step,
    run after the full plan's S5 steps in the file's order. Anything else is an error that names the entry."""
    if isinstance(path, (list, tuple)):
        entries, path = list(path), "the lab peer's plan"
    else:
        with open(path, encoding="utf-8") as fh:
            entries = json.load(fh)
    if not isinstance(entries, list):
        raise ValueError("%s: a plan file is a JSON list" % path)
    by_name = {s.name: s for s in full}
    keep, over, new = set(), {}, []
    for e in entries:
        if isinstance(e, str):
            name, cfg = e, None
        elif isinstance(e, dict) and isinstance(e.get("step"), str) and set(e) <= {"step"} | set(S5_KEYS):
            name, cfg = e["step"], {k: e[k] for k in S5_KEYS if k in e}
        else:
            raise ValueError("%s: %r is not a step name or an S5 object (step, %s)" % (path, e, ", ".join(S5_KEYS)))
        old = by_name.get(name)
        if cfg is None:
            if old is None:
                raise ValueError("%s: no step %r in the full plan" % (path, name))
            keep.add(name)
            continue
        if old is not None and old.probe != lw.P_SEAT:
            raise ValueError("%s: %r is not an S5 step; only S5 steps take settings" % (path, name))
        base = dict(old.meta) if old is not None else dict(seats=lab_seats.SEATS, mode="fixed",
                                                           delay=lab_seats.DELAY, profile=S5_PROFILE)
        base.update(cfg)
        mode = base.get("mode", "fixed")
        if old is not None and old.meta.get("stress"):     # the input stress: only its fixed delay is settable
            step = lab_seats.stress_step(lab, session, old.params["fields"],
                                         delay=int(base.get("delay") or lab_seats.STRESS_DELAY), name=name)
        else:
            step = lab_seats.seat_step(lab, session, base.get("profile") or S5_PROFILE,
                                       old.params["fields"] if old is not None else fields,
                                       seats=int(base.get("seats") or lab_seats.SEATS), mode=mode,
                                       delay=int(base.get("delay") or lab_seats.DELAY), name=name)
        if old is not None:
            keep.add(name)
            over[name] = step
        else:
            new.append(step)
    out = [over.get(s.name, s) for s in full if s.name in keep]
    s5 = [i + 1 for i, s in enumerate(out) if s.probe == lw.P_SEAT]
    later = [i for i, s in enumerate(out) if s.sstep > 5]
    at = max(s5) if s5 else min(later) if later else len(out)
    return out[:at] + new + out[at:]


def write_ctl(lab, run, now=None):
    """SB_LAB_CTL for a DIAL step (removed for the untouched service); the service switch is noted and done at the
    hang-up (Lab.call_closed -> service_switch)."""
    m = run.step.meta
    path = lab.opts.ctl
    run.helper["ctl"] = None
    if not path:
        return None
    if m.get("service") == "dreampi":
        try:
            os.remove(path)
        except OSError:
            pass
        lab.pending_ctl = None
    else:
        ctl = dict(setup=m.get("setup"), answer_at=list(m.get("answer_at", [])), stats_at=list(m.get("stats_at", [])),
                   deadline=(now if now is not None else time.time()) + run.step.budget + 30)
        run.helper["ctl"] = ctl
        lab.pending_ctl = (path, ctl)
        put_ctl(lab, path, ctl)
    want = m.get("service")
    if want and want != getattr(lab, "service_mode", None):
        lab.service_pending = want
    return run.helper["ctl"]


def put_ctl(lab, path, ctl):
    """Write the control file whole, mode 0644: the wrapper trusts it only from root or the lab user, and never
    group- or world-writable. Its folder (/run/sb-lab) is the wrapper's own: before the wrapper starts there may be
    none, and the file is written again once the switch to the wrapper is made."""
    try:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(ctl, f)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
        lab.log.write("events", ev="ctl", path=path, **ctl)
        return True
    except OSError as e:
        lab.log.write("events", ev="ctl_not_written", path=path, error=str(e), setup=ctl.get("setup"))
        return False


def service_switch(lab):
    """At a DIAL step's hang-up: start or stop the wrapper's lab unit if this step wants the other service. Without
    a command (--lab-service-cmd), the operator's setup is taken as right and the assumption is logged. The command
    runs on its own thread (S92161FE: `sudo sh dreampi_lab.sh stop` held B's helper loop 7 s); service_poll, from the
    loop, notes it once it is done."""
    want = getattr(lab, "service_pending", None)
    if not want:
        return
    lab.service_pending = None
    cmd = lab.opts.service_cmd
    if cmd is None:
        lab.log.write("events", ev="service", mode=want, done=False, note="no --lab-service-cmd: assumed in place")
        _service_done(lab, want)
        return
    box = {}
    listening = getattr(lab.opts, "listening", None)
    poll = getattr(lab.opts, "listen_poll_s", 1.0)

    def run():
        since = time.time()
        try:
            cmd(want)
            box["ok"] = True
        except Exception as e:      # noqa: BLE001
            box["error"] = str(e)
        if listening is None:
            return
        t0 = time.monotonic()
        while True:                 # DreamPi's startup to `<LISTENING>`: 35-57 s on our Pis (#20, 0FF11EF)
            try:
                heard = listening(want, since - 1)
            except Exception:       # noqa: BLE001
                heard = None
            waited = time.monotonic() - t0
            if heard:
                box["listening"] = round(waited, 1)
                return
            if heard is None and waited >= LISTEN_UNKNOWN_S or waited >= LISTEN_MAX_S:
                box["listening"] = None
                box["listen_why"] = "no journal: waited %.0f s" % waited if heard is None else \
                    "no <LISTENING> in %.0f s" % waited
                return
            time.sleep(poll)
    th = threading.Thread(target=run, name="lab-service", daemon=True)
    lab.service_job = (want, th, box)
    th.start()


def service_poll(lab):
    """The loop's look at a service switch running on its thread: noted, and the wrapper's control file written
    after a switch to it, once it is done."""
    job = getattr(lab, "service_job", None)
    if job is None or job[1].is_alive():
        return
    lab.service_job = None
    want, _, box = job
    heard = dict(listening_s=box.get("listening"), listen_why=box.get("listen_why"))
    if box.get("ok"):
        lab.log.write("events", ev="service", mode=want, done=True, **heard)
    else:
        lab.log.write("events", ev="service", mode=want, done=False, error=box.get("error"), **heard)
    _service_done(lab, want)


def _service_done(lab, want):
    lab.service_mode = want
    pend = getattr(lab, "pending_ctl", None)
    if want == "wrapper" and pend:
        put_ctl(lab, *pend)


def aa_compare(results):
    """The A/A controls (S1, S3, S8) against each other and the default setup's noise: {ok, why, rows}. results: the
    LINE results (labwire.decode_result dicts) by label; medians in 1/256 field."""
    rows = {k: v for k, v in results.items() if v}
    if len(rows) < 2:
        return dict(ok=None, why="fewer than 2 A/A controls", rows=rows)
    med = {k: (v.get("rtt256") or {}).get("median") for k, v in rows.items()}
    loss = {k: (v.get("lost", 0) / max(1, v.get("up_packets", 0))) for k, v in rows.items()}
    base = sorted(m for m in med.values() if m is not None)
    if not base:
        return dict(ok=False, why="no round trips", rows=rows)
    ref = base[len(base) // 2]
    bad = [k for k, m in med.items() if m is None or abs(m - ref) > 0.10 * ref]
    lref = sorted(loss.values())[len(loss) // 2]
    bad += [k for k, l in loss.items() if abs(l - lref) > 0.01 and k not in bad]
    return dict(ok=not bad, why="outside 10%% median / 1 pt loss: %s" % ", ".join(bad) if bad else "",
                rows={k: dict(rtt_med=med[k], loss=round(loss[k], 4)) for k in rows})
