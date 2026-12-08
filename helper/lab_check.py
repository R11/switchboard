"""The per-step completeness check (#20 data plan item 6, data list R1): after every step, every record and field it
should have made is there and in range. A step that fails it repeats once at once and once more at the end (the
scheduler does that); every check, passed or not, goes to check.jsonl, and so does every attempt the checker never
saw (no RESULT, a bad status, unsent, skipped; an EXIT, which its game judges: checked false, ok its outcome done),
so check.jsonl has one entry per attempt and its ok entries are the attempts done (rehearsal 2, O4).

What each probe must give (the disc's result, section 9's layouts as labwire decodes them, and the helper's own):
  every step  the common block: end after start, ticks per field x16 in a video range (0 only with irq 0, or END,
              which has no field in it), fields missed 0 (a DIAL: no more than its own modem I/O kept from the
              polled count), the parts' common blocks all the same
  IDENT       version, commit, LT_GO v2, lab ver 1 (the gate judges the rest)
  LINE        packets both ways; round trips (n > 0, min <= median <= p90 <= p99 <= max); stamped: B5s came, and
              each was echoed (and forwarded, with a lab peer)
  DIAL        a CONNECT line, the ATD -> CONNECT time, one answer per command; the call back (L8) timed
  FIFO        every step's numbers, and bytes taken at the first step; with a pause (S4 HOLD) each step's hold counts
  DECODE      frames, and the disc's CRC32 the helper's
  XOR         every group repaired correctly
  SEAT        runs applied and close to the fields asked; hashes every period, the last ones the helper's; the
              helper's release log; the stalls joined by leg (W7); W4 exactly 0; with a lab peer, the rows the
              same as its helper's on the runs both released (at least XCHECK_SHARE of the fields), its seat never
              virtual, and no delay change after its first row went out; the input stress: the disc's counts for
              both real seats, and the helper's report on them
  END         the totals
"""

END_BODY = 18                       # END's body (section 9): steps, ok, unacked u16, written u32, windows, errors u16,
                                    # waiting u32; the END record is its 7 bytes of framing and this
WINDOW_MOST = 8 * 2048              # a window writes at most 8 commands of 2 KB
TPF16_RANGE = (50000, 80000)        # ticks per field x16: NTSC ~59,660, PAL ~71,590 at phi/128
SEAT_RUN_SHARE = 0.5                # a SEAT window applies at least this share of its fields as runs


class Checker:
    def __init__(self, lab):
        self.lab = lab

    def check(self, run):
        problems = []
        try:
            problems = self._check(run)
        except (KeyError, TypeError, ValueError, IndexError) as e:
            problems = ["the checker could not read the result: %r" % e]
        run.checked = True
        self.lab.log.write("check", step=run.step.name, seq=run.seq, attempt=run.attempt, ok=not problems,
                           problems=problems, checked=True)
        return problems

    def unchecked(self, run):
        """An attempt over without the checker (no RESULT, a bad status, unsent, skipped; an EXIT, judged by its
        game): its entry too, so check.jsonl has one per attempt and its ok ones are the outcomes done (rehearsal 2,
        O4)."""
        if getattr(run, "checked", False):
            return
        done = run.outcome == "done"
        self.lab.log.write("check", step=run.step.name, seq=run.seq, attempt=run.attempt, ok=done,
                           problems=[] if done else [run.why or run.outcome], checked=False, outcome=run.outcome)

    @staticmethod
    def _end_window(run, r):
        """Rehearsal 2, O3: END's "bytes still waiting" is what was buffered when END's body was made (the last
        window's SDW record, END's own STEP record, a stale RESULT); END's own window writes it, with the END record
        and END's RESULT records. Its SDDONE must say exactly that many bytes, or some never reached the card."""
        sd = [x for x in run.helper.get("sddone", []) if not x.get("inside")]
        if not sd or "pending" not in r:
            return []                       # no Satiator, or no window: nothing written to hold it to
        want = r["pending"] + 7 + END_BODY + sum(8 + len(p) for p in (run.whole or {}).get("raw_parts", []))
        got = sd[-1].get("bytes")
        if want > WINDOW_MOST or got == want:
            return []                       # more than one window's worth: later windows (its SDREQs) write the rest
        return ["END's window wrote %s B, not the %d B it had to: %d B waiting at END, the END record (%d B) and its "
                "RESULT" % (got, want, r["pending"], 7 + END_BODY)]

    def _check(self, run):
        import labwire as lw
        p = []
        w = run.whole or {}
        com = w.get("common") or {}
        probe = run.step.probe
        r = run.result or {}
        if probe != lw.P_EXIT:
            if not com:
                return ["no common block"]
            if com["end"][0] < com["start"][0]:
                p.append("the common block ends before it starts")
            irq_off = run.params.get("irq", 1) == 0           # R16: no interrupt, so no ticks per field
            no_field = probe == lw.P_END                        # END runs inside one field: nothing to measure
            if not ((irq_off or no_field) and com["tpf16"] == 0) and                     not TPF16_RANGE[0] <= com["tpf16"] <= TPF16_RANGE[1]:
                p.append("ticks per field x16 %d out of range" % com["tpf16"])
            sd = [x for x in run.helper.get("sddone", []) if x.get("inside")]     # windows within the block only
            # a DIAL's blocking modem I/O (saturn-io waits on the UART) keeps the polled count still while the
            # interrupt counts on: the disc reports that span, and only a miss beyond it is a wrong readout
            dial = (r.get("dial_missed") or 0) if probe == lw.P_DIAL else 0
            if com["missed"] != dial and not sd:                # R13: signed, either way is a wrong readout
                at = (r.get("missed_at") or [])[:4]
                where = "; at " + ", ".join("field %d run %d %s x%d" % (m["field"], m["run"], m["where"], m["n"])
                                            for m in at) if at else ""
                p.append("%d fields missed outside an SD window: the readout is wrong%s" % (com["missed"] - dial, where))
            if not run.helper.get("commons_agree", True):
                p.append("the parts' common blocks differ")
        if probe == lw.P_IDENT:
            if not r.get("version") or not r.get("commit"):
                p.append("no linktest build in IDENT")
            if r.get("go_ver") != lw.GO_VER or r.get("lab_ver") != lw.LAB_VER:
                p.append("IDENT: LT_GO v%s, lab ver %s" % (r.get("go_ver"), r.get("lab_ver")))
        elif probe == lw.P_LINE:
            if not r.get("up_packets") or not r.get("down_packets"):
                p.append("no packets one way (up %s, down %s)" % (r.get("up_packets"), r.get("down_packets")))
            q = r.get("rtt256") or {}
            vals = [q.get(k) for k in ("min", "median", "p90", "p99", "max")]
            if not r.get("rtt_n") or any(v is None for v in vals):
                p.append("no round trips")
            elif vals != sorted(vals):
                p.append("round trip order statistics out of order: %s" % vals)
            ln = run.helper.get("line") or {}
            if run.params.get("stamped"):
                if not ln.get("ups"):
                    p.append("stamped, but no B5 reached the helper")
                elif ln.get("echoes", 0) < ln["ups"] * 0.9:
                    p.append("only %d of %d B5s echoed" % (ln.get("echoes", 0), ln["ups"]))
                if self.lab.peer() is not None and ln.get("ups") and ln.get("fwd", 0) < ln["ups"] * 0.9:
                    p.append("only %d of %d B5s forwarded to the lab peer" % (ln.get("fwd", 0), ln["ups"]))
                if self.lab.peer() is not None and run.step.meta.get("sync") and \
                        not self.lab.paired(run.step.name, run.attempt):
                    # its B5s, if any came, were from another of the peer's steps (S92161FE: A's S3 "done" on B's S2)
                    p.append("ran without the lab peer: it was not in this step (its barrier ran out)")
                elif self.lab.peer() is not None:       # hops 4-6: the lab peer's stamped packets, here
                    if not ln.get("peer_in"):
                        p.append("no B5 from the lab peer's Saturn reached this helper while the LINE ran (hops "
                                 "4-5)")
                    elif ln.get("peer_out", 0) < ln["peer_in"] * 0.9:
                        p.append("only %d of the lab peer's %d B5s reached our Saturn as B7 (hop 5)" % (
                            ln.get("peer_out", 0), ln["peer_in"]))
                    if not ln.get("rx"):
                        p.append("no B5 says what our Saturn read (hop 6)")
        elif probe == lw.P_DIAL:
            if not r.get("connect"):
                p.append("no CONNECT line")
            if r.get("atd_fields") is None:                    # 0 is a time (FFFF on the wire: not measured)
                p.append("no ATD -> CONNECT time")
            if len(r.get("commands", [])) != len(run.params.get("cmds", [])):
                p.append("%d command answers for %d commands" % (len(r.get("commands", [])),
                                                                 len(run.params.get("cmds", []))))
            if "recovery" not in run.helper:
                p.append("no recovery timing (L8)")
            if r.get("fallback") and run.step.meta.get("knob", "default") != "default":
                p.append("the dial fell back to the modem's defaults: its call is not setup %s" %
                         run.step.meta.get("setup"))
        elif probe == lw.P_FIFO:
            steps = r.get("steps", [])
            if len(steps) != run.params.get("steps"):
                p.append("%d FIFO steps of %s" % (len(steps), run.params.get("steps")))
            elif not steps[0]["taken"]:
                p.append("the first FIFO step took nothing")
            if not any(run.helper.get("fifo_sent") or [0]):
                p.append("the helper sent no pattern")
            if run.params.get("pause") and any("hold" not in s for s in steps):
                p.append("a pause in the params, but no hold counts from the disc")
        elif probe == lw.P_DECODE:
            if not r.get("frames"):
                p.append("DECODE decoded no frames")
            want = run.helper.get("expect_crc")
            if want is not None and r.get("crc") != want:
                p.append("DECODE's CRC32 %08X is not the helper's %08X" % (r.get("crc", 0), want))
        elif probe == lw.P_XOR:
            if r.get("correct") != r.get("groups") or r.get("groups") != run.params.get("groups"):
                p.append("XOR repaired %s of %s groups (asked %s)" % (r.get("correct"), r.get("groups"),
                                                                     run.params.get("groups")))
        elif probe == lw.P_SEAT:
            h = run.helper.get("seats") or {}
            fields = run.params.get("fields", 0)
            if r.get("runs", 0) < fields * SEAT_RUN_SHARE:
                p.append("SEAT applied %s runs of %d fields" % (r.get("runs"), fields))
            if not sum(r.get("hist") or []):
                p.append("no bytes-per-field histogram")
            if "released" not in h:
                p.append("no helper release log")
            if h.get("watcher_waits", 0) != 0:
                p.append("a player waited for the watcher (W4 must be 0)")
            mine = h.get("crcs") or []
            theirs = r.get("last_hashes") or []
            nh = r.get("hashes", 0)
            if nh > len(mine):
                p.append("%d hashes on the disc, the helper released runs for %d" % (nh, len(mine)))
            elif theirs and mine[nh - len(theirs):nh] != theirs:
                p.append("the disc's hashes are not the helper's (W6)")
            elif not nh and fields >= 2 * run.params.get("period", 600):
                p.append("no hashes from the disc")
            # a paired window (the lab peer's seat real at its start) is done only on the cross-check's pass: not on
            # a peer that ran it alone (ok None), nor with too few rows compared, nor with a seat that went virtual
            xc = h.get("xcheck")
            if h.get("has_peer") and (xc is None or xc.get("ok") is not True):
                p.append("S5's rows differ from the lab peer's or were not compared: %s" % (
                    (xc or {}).get("why") or "no cross-check verdict"))
            pv = h.get("peer_virtual")
            if pv and h.get("stress_tail") is not None and pv["run"] >= h["stress_tail"]:
                pv = None                           # the stress window's idle tail (lab_seats.stress_tail_run)
            if pv:
                p.append("the lab peer's seat %d played as a virtual seat from run %d (run %d waited %.1f s on the lab "
                         "peer's %s): this console played the window without it" % (
                             pv["seat"], pv["run"], pv["run"], pv.get("waited_ms", pv.get("quiet_ms", 0)) / 1000.0,
                             "pad" if pv.get("held", "pad") == "pad" else "schedule"))
            if h.get("delay_late"):
                x = h["delay_late_first"][0]
                p.append("the lab host's delay change from sample %d moved row %d, which this console had released "
                         "(%d): its rows are not the lab host's" % (x["entry"][0], x["first_row"], x["released"]))
            if h.get("sched_lost"):
                x = h["sched_lost"]
                p.append("%s: this console's rows from run %d are not the lab host's" % (x["why"], x["run"]))
            if "stall_legs" not in h:
                p.append("stalls not joined by leg (W7)")
            if run.params.get("stress"):            # the input stress: the disc's tail, both real seats timed
                st = r.get("stress") or {}
                if len(st.get("seats") or []) != 2:
                    p.append("an input stress window without the disc's stress counts")
                elif not h.get("stress"):
                    p.append("no input stress report")
        elif probe == lw.P_END:
            if not r:
                p.append("END carried no totals")
            p += self._end_window(run, r)
        return p
