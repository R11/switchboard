"""S6 and S7, the game steps (#25, agreed on #20 at 19:03Z): a real game from recorded inputs between two link tests.

The flow, on each helper:
1. The EXIT step: the disc says BYE and its helper ends the call. The console goes back to its front.
2. The front calls back by itself (Aether's ONLINE.INI ret=1 path). A console with no front of ours (a MiSTer on
   switchboard's own) has its core reloaded with the disc here instead, once linktest's call is down after EXIT, as
   switchboard's room starts do; the game's end and the way back to SBLINK are the same core reload (the stop names
   SBLINK, and a helper that loads discs itself sends no LS_RESET).
3. The lab host (role A) sends the other helper the step's game: disc, recording, stop frame, session, seats, pad
   width and delay. Each helper answers its front's HELLO with T_LOAD of that disc (LOAD_OWN with a pick, as a PICK
   does), and points its lockstep at a session file of its own under the session's folder.
4. The session file is the replay player's (notes/design.md, *Recorded inputs*): the host's names the recording
   ("replay"), so every seat's pads are the recorded bundles through the normal lockstep path; both log their
   console's state hashes ("hashes"); ".hold" beside it is the stop frame (the recording's end when it is shorter).
5. When the host's relay reaches that frame it stops every console there through the "host switches the game" end
   (stop_all, LS_RESET), naming the link test disc as the next game.
6. The console comes back (the game's switchboard after the reset, or the front): T_LOAD of SBLINK. linktest boots,
   dials, says LT_GO and is identified again with the same session; the EXIT step is judged then, from the game's
   record (started, the frame it stopped at against the plan).

A front that does not come back within the step's budget fails the step (it goes again at the end of the session);
the helper then still answers a late front with SBLINK, so the session goes on when it does come back.

The replay check (#20, agreed 23:22Z): the host's relay judges every console's check at every run as main does
(LsRelay: with the hooks checking in parts, part (run >> 2) & 3: state, fpf and fields must agree, cd is LS_HINTS,
a hint count, never a desync), and each helper digests every bundle its console played (LsFeed's digests). At the
game's end each helper sends the lab peer its digests (and the host its relay's counts); the EXIT step is judged
once the peer's are in (REPLAY_WAIT_S at most): a desync or a digest that differs fails it, hints are reported.
The session file is published only at the game disc's MY_GAME (R11: one there at HELLO sends the disc back to its
menu; step 4's Beetles: one published at the first of its two HELLOs did too).

Recordings are lsrec files named <id>.lsrec in --lab-recordings. Only the host reads one.
"""

import logging
import math
import os

import labwire as lw

FRONT, GAME, LINK = "front", "game", "link"    # the phases: load the game, the game, load the link test disc
INFO_EVERY_S = 1.0
GAME_FPS = 30.0             # the lockstep rate a game step is planned for (below SBBOMB's ~33 on two Saturns)
GAME_OVERHEAD_S = 120.0     # the front's return and the two disc loads (~60 s), linktest's return and redial (~48 s)
EXIT_BUDGET_MAX = 900       # a recording that needs longer is refused: record a short one
REPLAY_WAIT_S = 60.0        # an EXIT step waits this long, once linktest is back, for the lab peer's replay check
REPLAY_RESEND_S = 1.0


def exit_budget(hold):
    """A game step's budget in seconds for `hold` frames of play."""
    return int(math.ceil(hold / GAME_FPS + GAME_OVERHEAD_S))


def rec_path(lab, rec):
    root = getattr(lab.opts, "recordings", None)
    if not root or not rec:
        return None
    return os.path.join(root, "%s.lsrec" % rec)


def rec_head(sb, path):
    """(seats, width, frames, delay or None, seed or None) of an lsrec file; "# delay N" and "# seed XXXXXXXX" comment
    lines give the delay and the game seed it played with. Raises OSError / ValueError."""
    delay = seed = None
    with open(path) as f:
        for line in f:
            w = line.split()
            if len(w) == 3 and w[:2] == ["#", "delay"]:
                delay = int(w[2])
            if len(w) == 3 and w[:2] == ["#", "seed"]:
                seed = int(w[2], 16)
    seats, width, rows = sb.ls_rec_load(path)
    return seats, width, len(rows), delay, seed


class Games:
    """The game steps on one helper. lab: the Lab."""

    def __init__(self, lab):
        self.lab = lab
        self.plan = None            # the current game step's plan (the host's message, or ours on the host)
        self.phase = None
        self.loaded = False         # this phase's core load was set (a MiSTer): once per phase
        self.rec = None             # what happened: the record judged when linktest is back
        self.saved_path = None      # the lockstep's own session file, put back after the game
        self.sent_n = 0
        self.info_t = -1e9
        self.n = 0
        self.hash_log = None
        self.peer_replay = {}       # step -> the lab peer's replay record (its digests; the host's relay counts)
        self.replay_sent = {}       # step -> (our record, when last sent)
        self.cfg_pending = None     # (path, cfg): the session file, published at the game disc's MY_GAME

    # ---- facts ----

    def sb(self):
        return self.lab.sb

    def ls(self):
        L = self.lab.helper.links
        return L.ls if L is not None else None

    def match_id(self, disc):
        g = self.lab.gate.games() or {}
        for d in g.get("discs", []):
            if d.get("disc") == disc and d.get("match_id"):
                return int(str(d["match_id"]), 16)
        return self.sb().LT_MATCH if disc == "SBLINK" else None

    def log(self, ev, **kw):
        self.lab.log.write("game", ev=ev, step=(self.plan or {}).get("step"), **kw)

    # ---- the plan ----

    def host_plan(self, step):
        """The lab host's plan for a game step: from its recording and the plan's meta. skip: why it cannot run."""
        m = step.meta
        self.n += 1
        plan = dict(op="game", step=step.name, n=self.n, game=m["game"], rec=m.get("rec"), stop=m.get("stop"),
                    session="%07X" % self.lab.sid, delay=m.get("delay"))
        sb, peer = self.sb(), self.lab.peer()
        gid = self.match_id(m["game"])
        path = rec_path(self.lab, m.get("rec"))
        why = None
        if peer is None:
            why = "no lab peer: the game needs both consoles"
        elif gid is None:
            why = "%s is not in the pinned games.json" % m["game"]
        elif self.ls() is None:
            why = "this helper has no lockstep"
        elif not path or not os.path.exists(path):
            why = "no recording %s (%s)" % (m.get("rec"), path or "no --lab-recordings")
        else:
            try:
                seats, width, frames, delay, seed = rec_head(sb, path)
            except (OSError, ValueError, IndexError) as e:
                seats = width = frames = delay = seed = None
                why = "recording %s: %s" % (path, e)
            if why is None and seats != 2:
                why = "recording %s has %d seats; the lab has 2 consoles" % (path, seats)
            if why is None:
                stop = m.get("stop")
                hold = frames if stop is None else min(stop, frames)
                need = exit_budget(hold)
                cap = EXIT_BUDGET_MAX if m.get("auto_budget") else step.budget
                plan["budget"] = max(step.budget, need) if m.get("auto_budget") else step.budget
                if need > cap:
                    # rehearsal 3: full SBBOMB matches (34,506 and 50,213 frames) could only time out after the EXIT;
                    # say so before it, on both consoles
                    why = "recording %s plays %d frames: %d s at %d fps with the front and the loads, past the " \
                          "step's %d s budget: record a short one (notes/lab-runbook.md, Recordings)" % (
                              path, hold, need, GAME_FPS, cap)
                me = (self.lab.helper.links.local.get("name") or "").upper()
                plan.update(game_id="%08X" % gid, seats=[me, (peer.name or "").upper()], pad=width, frames=frames,
                            hold=hold, delay=int(m.get("delay") or delay or sb.LS_DELAY), path=path,
                            short=stop is not None and frames < stop,
                            seed="%08X" % seed if seed is not None else None)
                if not me or not peer.name:
                    why = "a player with no name (the lockstep seats are names)"
        if why:
            plan["skip"] = why
        return plan

    def begin(self, plan):
        """Both helpers: a game step starts (before EXIT goes to the disc). False: it cannot (plan["skip"])."""
        self.plan = dict(plan)
        self.phase = None
        self.rec = dict(step=plan["step"], planned=plan.get("hold"), stop=plan.get("stop"), frames=plan.get("frames"),
                        short=plan.get("short"), started=None, sid=None, ended=None, stopped_at=None, last_frame=None,
                        phases=[])
        if plan.get("skip"):
            self.log("skip", why=plan["skip"])
            return False
        if plan.get("short"):
            self.log("recording_short", frames=plan["frames"], stop=plan["stop"],
                     why="the recording ends at %d, before the stop frame %d: every console stops at its end" % (
                         plan["frames"], plan["stop"]))
        self._session_file()
        self._watch_digests()
        self._phase(FRONT)
        return True

    def _session_file(self):
        """The replay player's session file (and its .hold) under the session's folder; the lockstep reads it next."""
        import json
        p, ls = self.plan, self.ls()
        folder = self.lab.log.dir or self.lab.opts.dir or "."
        os.makedirs(folder, exist_ok=True)
        base = os.path.join(folder, "%s.session.json" % p["step"].split()[0])
        cfg = {"game": p["game_id"], "seats": p["seats"], "delay": p["delay"], "pad": p["pad"], "mode": "fixed",
               "hashes": base[:-len(".session.json")] + ".hashes.%08X"}
        if p.get("seed"):
            cfg["seed"] = p["seed"]     # both consoles' game seed is the recording's (rehearsal 3: WH's slRandom)
        if self.lab.label == "A":
            cfg["replay"] = p["path"]
        try:
            os.remove(base)                     # none there at the game disc's HELLO (R11): _publish writes it
        except OSError:
            pass
        with open(base + ".hold", "w") as f:
            f.write("%d\n" % p["hold"])
        if self.saved_path is None:
            self.saved_path = (ls.path,)
        ls.path, ls.mtime, ls.next_check = base, None, 0.0
        self.plan["file"] = base
        self.cfg_pending = (base, cfg)
        self.log("session_file", path=base, cfg=cfg, hold=p["hold"], published=False)

    def _publish(self):
        """The session file, once the game disc has said MY_GAME (the lockstep reads it within 2 s)."""
        import json
        if self.cfg_pending is None:
            return
        base, cfg = self.cfg_pending
        self.cfg_pending = None
        with open(base, "w") as f:
            json.dump(cfg, f)
        ls = self.ls()
        if ls is not None:
            ls.mtime, ls.next_check = None, 0.0
        self.log("session_file", path=base, published=True)

    def _restore(self):
        ls = self.ls()
        if ls is not None and self.saved_path is not None:
            ls.path, ls.mtime, ls.next_check = self.saved_path[0], None, 0.0
            ls.cfg = None
            ls.reload()
        self.saved_path = None

    def _phase(self, ph):
        if ph == self.phase:
            return
        self.phase = ph
        self.loaded = False
        self.rec["phases"].append((ph, round(self.lab.clock(), 3)))
        self.log("phase", phase=ph)
        if ph == LINK:
            self._restore()         # no start for this game is offered again (a reset game disc would take one)
        if ph == LINK or (ph == FRONT and not self._linktest_up()):
            self._load_here()           # FRONT with linktest still on the call: at its hang-up (call_closed)
            srv = self.lab.helper
            if srv.saturn_caps:     # a client on the call now (a game disc whose start lapsed): its next POLL
                self._arm(srv.saturn_caps, srv.game)

    def _target(self):
        if self.phase == FRONT:
            return int(self.plan["game_id"], 16), self.plan["game"]
        if self.phase == LINK:
            return self.sb().LT_MATCH, "SBLINK"
        return None, None

    def _linktest_up(self):
        s = self.lab.session
        return bool(s is not None and s.connected)

    def call_closed(self):
        """linktest's call is down (EXIT's BYE): a MiSTer's core is reloaded with the game now, not while the disc
        could still be answering EXIT. Once: the drop of a redial before that load (call_open) is not another."""
        if self.phase == FRONT and not self.loaded:
            self._load_here()

    def _load_here(self):
        """A MiSTer with the disc loads it now (its core reload); any other console is answered at its HELLO."""
        srv = self.lab.helper
        gid, disc = self._target()
        if gid is None or not (srv.launcher and srv.launcher.available()) or srv.client_games is not None:
            return
        g = srv.shelf.find(gid)
        if g and srv._load_here(g, gid, "lab %s" % self.plan["step"]):
            self.loaded = True
            self.log("load_core", game="%08X" % gid, disc=disc)

    # ---- sbhelper hooks ----

    def on_hello(self, caps, game):
        """Server.handle(HELLO), after its own loads: answer a front (any LOAD client) with the phase's disc. A MiSTer's
        old linktest dialling again before the game's core load (exit_to_menu with no Satiator: connect() at once) has
        had that load cancelled by its HELLO: it is set again, and its LT_GO is not linktest back (call_open)."""
        if self.phase is None or self.plan is None:
            return
        sb, srv = self.sb(), self.lab.helper
        self.log("hello", caps="%08X" % caps, game="%08X" % game, phase=self.phase)
        gid, disc = self._target()
        if self.phase == FRONT and game == gid:
            self._phase(GAME)               # its session file at its MY_GAME (on_my_game)
            return
        if self.phase == FRONT and self.loaded and srv.launch_at is None:
            self._load_here()
        self._arm(caps, game)

    def on_my_game(self, game):
        """Server.handle(MY_GAME): the game disc's menu is up; its session file now (not at its HELLOs)."""
        if self.phase != GAME or self.plan is None or game != int(self.plan["game_id"], 16):
            return
        self.log("my_game", game="%08X" % game)
        self._publish()

    def _arm(self, caps, game):
        """T_LOAD of the phase's disc on the client's next POLL, when it loads discs and is not on that disc."""
        sb, srv = self.sb(), self.lab.helper
        gid, disc = self._target()
        if gid is None or not caps & sb.CAP_LOADS_DISCS or game == gid:
            return
        srv.load = (gid, sb.LOAD_OWN)
        srv._set_pick(gid, sb.LOAD_HOLD_S)
        self.log("load", game="%08X" % gid, disc=disc, to="%08X" % game)

    def call_open(self):
        """linktest is back (LT_GO): the game is over here, whatever happened. True: it is not back, this is the old
        disc's redial (exit_to_menu with no Satiator dials again at once) while the game's core load is still
        pending; the load replaces it, so the step stays away and the call is left alone."""
        if self.phase == FRONT and self.loaded and self.lab.helper.launch_at is not None:
            self.log("redial_ignored", why="the game's core load is pending")
            return True
        if self.phase is not None:
            self._end_game("linktest is back")
            self.phase = None
        return False

    def tick(self):
        if self.phase not in (FRONT, GAME):
            return
        ls, now = self.ls(), self.lab.clock()
        if ls is None:
            return
        gid = int(self.plan["game_id"], 16)
        r = self.rec
        if ls.sid is not None and ls.game == gid:
            if r["sid"] != ls.sid:
                r.update(sid=ls.sid, started=round(now, 3))
                self.log("started", sid="%08X" % ls.sid, host=ls.host)
                self._phase(GAME)
            if ls.feed is not None and ls.feed.hash_log is not None:
                self.hash_log = ls.feed.hash_log    # the lockstep leaves it open when the session ends
            rel = ls.relay
            if rel is not None:                     # the host: main's own judgement of the checks (LS_HINTS)
                r["relay"] = dict(desync=rel.desync, hints=rel.hints, parts=rel.parts, text=rel.parts_text(),
                                  first=None if rel.first_desync is None else rel.first_desync[0])
            frame = ls.relay.next if ls.relay is not None else (ls.feed.run if ls.feed is not None else None)
            r["last_frame"] = frame
            if ls.stop is not None and ls.stop.get("frame") is not None:
                r["stopped_at"] = ls.stop["frame"]
            if now - self.info_t >= INFO_EVERY_S:
                self.info_t = now
                r["summary"] = ls.summary()
            if ls.relay is not None and ls.stop is None and ls.relay.hold is not None and \
                    ls.relay.next >= ls.relay.hold:
                at = ls.stop_all(self.sb().LT_MATCH, None)
                r["stopped_at"] = at
                self.log("stop", frame=at, why="the recording's end" if ls.relay.hold == self.plan.get("frames")
                         else "the stop frame")
        elif r["sid"] is not None:
            self._end_game("the lockstep session ended")

    def _end_game(self, why):
        if self.hash_log is not None:
            try:
                self.hash_log.close()
            except OSError:
                pass
            self.hash_log = None
        r = self.rec
        if r is None or r.get("ended"):
            return
        if r["sid"] is None and self.phase != LINK:
            r["ended"] = why
            self.log("ended", why=why, started=False)
        elif r["sid"] is not None:
            r["ended"] = why
            self.log("ended", why=why, sid="%08X" % r["sid"], stopped_at=r["stopped_at"], last=r["last_frame"],
                     summary=r.get("summary"))
            self._send_replay()
        self._phase(LINK)

    def away_failed(self, run):
        """The EXIT step's budget ran out: logged where it was; a late front is still sent back to linktest."""
        if self.plan is None or run.step.name != self.plan.get("step"):
            return
        run.helper["game"] = dict(self.rec or {}, phase=self.phase)
        self.log("timeout", phase=self.phase)
        ls = self.ls()
        if ls is not None and ls.sid is not None and ls.relay is not None and ls.stop is None:
            ls.stop_all(self.sb().LT_MATCH, None)
        if self.rec is not None and not self.rec.get("ended"):
            self.rec["ended"] = "the step's budget ran out in phase %s" % self.phase
        self._phase(LINK)

    # ---- the replay check ----

    def _watch_digests(self):
        """The lockstep logs (and drops) each bundle digest as it comes (Lockstep.pump: "bundles 0-N digest H"): a log
        handler keeps those of the game's session in its record, the play helper's code untouched."""
        if getattr(self, "digest_handler", None) is not None:
            return
        games = self

        class Keep(logging.Handler):
            def emit(self, rec):
                if not str(rec.msg).startswith("lockstep %08X: bundles 0-%d digest") or not rec.args:
                    return
                sid, last, hexd = rec.args[:3]
                r = games.rec
                if r is not None and r.get("sid") == sid:
                    r.setdefault("digests", []).append([last + 1, hexd])
        self.digest_handler = Keep(logging.INFO)
        self.sb().log.addHandler(self.digest_handler)

    def _send_replay(self):
        r, p = self.rec or {}, self.plan or {}
        if r.get("sid") is None or not p.get("step"):
            return
        m = dict(op="game_replay", step=p["step"], n=p.get("n"), digests=r.get("digests") or [],
                 relay=r.get("relay"), stopped_at=r.get("stopped_at"))
        self.replay_sent[p["step"]] = [m, self.lab.clock()]
        self.lab._peer_send(m)

    def on_replay(self, m):
        """The lab peer's replay record for a game step (its digests; the host's relay counts too)."""
        self.peer_replay[m.get("step")] = m
        self.lab._peer_send(dict(op="game_replay_ok", step=m.get("step")))

    def judge_ready(self, run, now):
        """An EXIT step with a game waits, once linktest is back, for the lab peer's replay record (REPLAY_WAIT_S at
        most); our own goes again each REPLAY_RESEND_S until the peer says it has it."""
        if not is_game(run.step) or self.lab.peer() is None or not (self.rec or {}).get("sid"):
            return True
        name = run.step.name
        sent = self.replay_sent.get(name)
        if sent is not None and not sent[0].get("acked") and now - sent[1] >= REPLAY_RESEND_S:
            sent[1] = now
            self.lab._peer_send(sent[0])
        since = run.helper.setdefault("replay_wait_t", now)
        return name in self.peer_replay or now - since >= REPLAY_WAIT_S

    def replay_acked(self, step):
        sent = self.replay_sent.get(step)
        if sent is not None:
            sent[0]["acked"] = True

    def replay_check(self, name):
        """(problems, record): the host's relay counts (parts 0-2 at every run; part 3 hints only) and both helpers'
        bundle digests at the frames both have."""
        r = self.rec or {}
        peer = self.peer_replay.get(name)
        host = r.get("relay") if self.lab.label == "A" else (peer or {}).get("relay")
        out = dict(relay=host, digests_compared=0, digests_differ=[], peer=peer is not None)
        problems = []
        if self.lab.peer() is None:
            return problems, out
        if peer is None:
            return ["replay not checked: no replay record from the lab peer in %.0f s" % REPLAY_WAIT_S], out
        if host is None:
            problems.append("replay not checked: no relay counts from the lab host")
        elif host["desync"]:
            problems.append("replay: the consoles' checks differed %d times%s (first at run %s)" % (
                host["desync"], " in state, fpf or fields" if host["parts"] else "", host["first"]))
        mine = dict((f, h) for f, h in r.get("digests") or [])
        theirs = dict((f, h) for f, h in peer.get("digests") or [])
        common = sorted(set(mine) & set(theirs))
        out["digests_compared"] = len(common)
        out["digests_differ"] = [f for f in common if mine[f] != theirs[f]]
        if not common:              # nothing to compare is not a pass (R11's step 4 approval, F1)
            problems.append("replay not checked: no frame both helpers digested (ours %d, the lab peer's %d)" % (
                len(mine), len(theirs)))
        elif out["digests_differ"]:
            problems.append("replay: the bundles played differ from the lab peer's by frame %d" %
                            out["digests_differ"][0])
        out["hints"] = (host or {}).get("hints")
        return problems, out

    def judge(self, run):
        """The EXIT step's problems once linktest is back: [] when the game ran to its planned frame and its replay
        check passed (part 3, cd, only counted)."""
        if self.plan is None or run.step.name != self.plan.get("step"):
            return []
        r = self.rec or {}
        run.helper["game"] = dict(r)
        if r.get("sid") is None:
            return ["the game never started (%s)" % (r.get("ended") or "no lockstep session")]
        want = r.get("planned")
        got = r.get("stopped_at")
        if got is None or want is None or got < want:
            return ["the game stopped at frame %s, planned %s (%s)" % (got, want, r.get("ended"))]
        if r.get("short"):
            run.no_retry = True     # a recording too short for the stop frame does not get longer
            return ["the recording ends at frame %d, before the stop frame %d" % (r["frames"], r["stop"])]
        problems, rep = self.replay_check(run.step.name)
        run.helper["game"]["replay"] = rep
        self.log("replay", **rep)
        return problems

    # ---- lab_session's runner for EXIT ----

    def prepare(self, run, session):
        """A game step's plan is in (Lab._next_ok waited for it): set it up, or skip the step on both consoles."""
        if not is_game(run.step):
            return
        plan = self.lab.take_game_plan(run.step)
        run.helper["plan"] = {k: v for k, v in plan.items() if k != "op"}
        if plan.get("budget"):
            run.budget = int(plan["budget"])
        if not self.begin(plan):
            run.skip = plan.get("skip") or "no game"

    def next_due(self):
        return 0.25 if self.phase in (FRONT, GAME) else None

    # ---- the lab peer ----

    def on_peer(self, m):
        """The host's plan (B): kept for the step's _next_ok; answered so the host stops resending."""
        self.lab.peer_state.setdefault("game", {})[m.get("step")] = m
        self.lab._peer_send(dict(op="game_ok", step=m.get("step"), n=m.get("n")))


def is_game(step):
    return step.probe == lw.P_EXIT and bool(step.meta.get("game"))
