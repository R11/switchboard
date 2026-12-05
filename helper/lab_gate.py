"""The S0 version gate (#20, 14:23Z; the manifest spec of 17:09Z): before any measurement, each console's discs, its
linktest build and its helper are checked against the pinned games.json, both helpers compare notes, and the clock is
checked. Any mismatch stops the session in S0 and says what differs. Its report is gate.json (data list R5).

What is checked, for console X:
- IDENT: LT_GO v2 and the lab caps; the forwarded /aether/ONLINE.MAN (format 1, front aether|switchboard); the discs
  the plan uses (SBLINK, and each EXIT step's game: SBWH4 and SBBOMB in the full plan) must be there and match the
  pin by Track 01 md5 (track01_md5_aether or track01_md5 by front) and match id; any other disc it lists that differs
  is noted in gate.json, not a stop (rehearsal 3: B stopped on SBVON, an older build the session never runs); its
  switchboard_commit and games_json_schema against the pin.
- No Satiator (a MiSTer on switchboard's own front): the helper reads the discs itself, as mkmanifest.py --check
  does: each disc the plan uses is found in the helper's online folders by its match id (the shelf a MiSTer loads its
  cores from), and its Track 01 is hashed here (no other disc is hashed); the front is the one whose md5 it matches
  (switchboard on a MiSTer).
- linktest's build (IDENT's version and commit) against the pin's release.
- This helper: sbhelper.py's md5 and the commit it is pinned to; the other helper's must be the same.
The clock is not checked (#20, 19:43Z): NTP's offset, root distance and jitter go in the report and ntp.jsonl as
data, and the run's validity is R2's drift check on H1 at the end (lab_stamps.h1_analysis).
"""

import hashlib
import json
import os
import re

import labwire as lw

REQUIRED = ("SBLINK", "SBWH4", "SBBOMB")     # the full plan's: SBLINK and the EXIT steps' games (needed() says)
OMSAT = "run `python -m omsat …`"


class Gate:
    """The IDENT runner and the gate's checks."""

    def __init__(self, lab):
        self.lab = lab
        self._games = None
        self.report = dict(console=lab.label, checks=[], ok=None)
        self.mine = None            # what we tell the peer
        self.passed = False
        self._md5s = {}             # Track 01 path -> (size, mtime, md5): from_files' hashes, made ahead
        self._prefetch = None

    def start_prefetch(self):
        """A helper with online folders (a MiSTer) hashes the pinned discs' Track 01s in the background at start, so
        S0 does not stall its loop for them (SBBOMB's alone is 143 MB, on a MiSTer's SD card)."""
        shelf = getattr(self.lab.helper, "shelf", None)
        games = self.games()
        if shelf is None or not games or shelf.folders == [] and not shelf.games:
            return                          # no online folders to look in (a DreamPi, or the tests' bench)
        import threading

        def run():
            try:
                self._found(games)
            except Exception:           # noqa: BLE001 - S0 hashes again what this could not
                pass
        self._prefetch = threading.Thread(target=run, daemon=True)
        self._prefetch.start()

    def needed(self):
        """The discs this session's plan uses: SBLINK (this disc) and each EXIT step's game. The session's steps once
        it has begun, else the plan named in the options (the prefetch at start); REQUIRED when neither can say."""
        s = self.lab.session
        if s is not None:
            steps = [r.step for r in s.history] + ([s.run.step] if s.run else []) + [x[0] for x in s.queue] + \
                [x[0] for x in s.at_end]
        else:
            try:
                import lab_matrix
                steps = lab_matrix.plan(None, self.lab.opts.plan, 1)
            except Exception:           # noqa: BLE001 - a plan file's error is options_from_args' to report
                return set(REQUIRED)
        return {"SBLINK"} | {st.meta["game"] for st in steps if st.probe == lw.P_EXIT and st.meta.get("game")}

    def games(self):
        if self._games is None:
            path = self.lab.opts.games_json
            if not path:
                return None
            try:
                with open(path, encoding="utf-8") as f:
                    self._games = json.load(f)
            except (OSError, ValueError):
                self._games = {}
        return self._games or None

    def _check(self, name, ok, got=None, want=None, why=""):
        self.report["checks"].append(dict(check=name, ok=bool(ok), got=got, want=want, why=why))
        return ok

    # ---- the IDENT step's runner ----

    def prepare(self, run, session):
        """Every IDENT (the first, and the one after each EXIT) must pass the gate before any other step runs."""
        self.passed = False

    def on_result(self, run, session):
        r = run.result or {}
        if not r:
            st = run.whole["status"] if run.whole else None
            name = lw.STATUS[st] if st is not None and st < len(lw.STATUS) else "?"
            why = run.why or "status %s, %s" % (st, name)
            self.lab._stop("console %s: IDENT gave no result (%s): the gate cannot pass" % (self.lab.label, why))
            return
        X = "console %s" % self.lab.label
        self.report.update(ident=_plain(r, drop=("manifest",)), session="%07X" % session.session,
                           status=run.whole["status"] if run.whole else None)
        session.satiator = r.get("satiator") is True
        why = self.check_ident(r)
        if why is None:
            why = self.lab.peer_problem()
            self._check("lab peer", why is None, why=why or "")
        self.record_clock()
        if why is not None:
            self.lab._stop(why)
            return
        self.passed = True
        self.mine = dict(op="gate", md5=self.lab.helper_md5, commit=self.lab.commit(),
                         linktest="%s/%s" % (_s(r.get("version")), _s(r.get("commit"))),
                         front=self.report.get("front"), console=self.lab.label)
        # the peer's gate may be in already: say so, or it resends its own for the whole session (N10)
        self.lab._peer_send(dict(self.mine, have_yours=bool(self.lab.peer_state.get("gate"))))
        self.peer_changed()
        self.write_report()
        self.lab.log.write("events", ev="gate_pass", console=X)

    def check_ident(self, r):
        """None if console X's own facts pass, else the stop message."""
        X = "console %s" % self.lab.label
        if r.get("go_ver", 0) < lw.GO_VER or r.get("lab_ver", 0) < 1:
            return "%s: linktest has no lab mode (LT_GO v%d): update the card" % (X, r.get("go_ver", 0))
        games = self.games()
        if not games:
            self._check("games.json", False, why="no pinned games.json (--lab-games-json)")
            return "%s: no pinned games.json to check against (helper option --lab-games-json)" % X
        pin = games.get("switchboard", {})
        if not self._check("games.json schema", games.get("schema") == 2, games.get("schema"), 2):
            return "%s: the pinned games.json is schema %s, not 2" % (X, games.get("schema"))
        lt_build = (_s(r.get("version")), _s(r.get("commit")))
        if not self._check("linktest build", lt_build[0] == pin.get("version") and
                           _same_commit(lt_build[1], pin.get("commit")), "%s/%s" % lt_build,
                           "%s/%s" % (pin.get("version"), pin.get("commit"))):
            return "%s: linktest build %s/%s is not the pinned release's %s/%s" % (
                X, lt_build[0], lt_build[1], pin.get("version"), pin.get("commit"))
        commit = self.lab.commit()        # reported; the two helpers' commits must agree (peer_changed)
        self._check("helper commit vs the pin (reported only)", _same_commit(commit, pin.get("commit")), commit,
                    pin.get("commit"))
        if r.get("satiator") is None:
            self._check("satiator", False, why="unknown")
            return "%s: linktest could not tell whether a Satiator is there: the card cannot be checked (reseat it " \
                   "and boot again)" % X
        if r.get("satiator") is True:
            if r.get("manifest_status") == 12:
                self._check("manifest", False, why="absent")
                return "%s: no card manifest: %s" % (X, OMSAT)
            if r.get("manifest_status") == 13:
                self._check("manifest", False, why="over 4,096 bytes")
                return "%s: ONLINE.MAN is over 4,096 bytes (status 13): the writer that made it has a bug; report " \
                       "it, then %s" % (X, OMSAT)
            man = r.get("manifest") or b""
            if r.get("manifest_status") != 0 or not r.get("manifest_ok"):
                self._check("manifest", False, why="status %s or CRC/length mismatch" % r.get("manifest_status"))
                return "%s: ONLINE.MAN unreadable: %s" % (X, OMSAT)
            try:
                m = json.loads(man.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                m = None
            if not isinstance(m, dict) or m.get("format") != 1 or m.get("front") not in ("aether", "switchboard"):
                self._check("manifest", False, why="not JSON, or format/front wrong")
                return "%s: ONLINE.MAN unreadable: %s" % (X, OMSAT)
            self.report.update(manifest=m, front=m["front"])
            self._check("manifest", True)
            if not self._check("manifest switchboard commit", _same_commit(m.get("switchboard_commit"),
                                                                           pin.get("commit")),
                               m.get("switchboard_commit"), pin.get("commit")):
                return "%s: ONLINE.MAN's discs are from switchboard %s, the pin is %s" % (
                    X, m.get("switchboard_commit"), pin.get("commit"))
            if not self._check("manifest schema", m.get("games_json_schema") == games.get("schema"),
                               m.get("games_json_schema"), games.get("schema")):
                return "%s: ONLINE.MAN is for games.json schema %s, the pin is %s" % (
                    X, m.get("games_json_schema"), games.get("schema"))
            rows = [(d.get("disc"), d.get("match_id"), d.get("track01_md5")) for d in m.get("discs") or []
                    if isinstance(d, dict)]
            return self.check_discs(rows, m["front"], games)
        # no Satiator: the helper reads the discs itself
        rows, front = self.from_files(games)
        if rows is None:
            self._check("discs from files", False, why="no pinned disc in the helper's online folders")
            return "%s: no Satiator and none of the release's discs in the helper's online folders to check: put " \
                   "them there (a MiSTer's games/Saturn/online)" % X
        self.report.update(front=front, discs_from="files")
        return self.check_discs(rows, front, games)

    def check_discs(self, rows, front, games):
        X = "console %s" % self.lab.label
        key = "track01_md5_aether" if front == "aether" else "track01_md5"
        pinned = {d["disc"]: d for d in games.get("discs", [])}
        need = self.needed()
        self.report["needed"] = sorted(need)
        seen = set()
        for disc, match, md5 in rows:
            seen.add(disc)
            want = pinned.get(disc)
            if want is None:
                self._check("disc %s" % disc, True, why="not in games.json: not checked")
                continue
            if not _is_md5(want.get(key)) and disc not in need:
                # the pin has no md5 for it on this front (no retail source): noted, not a stop; the session does not
                # run it
                self._check("disc %s md5" % disc, True, md5, want.get(key), why="no pinned %s: not checked" % key)
                continue
            if disc not in need:
                same = _is_md5(md5) and md5.lower() == want.get(key).lower() and \
                    (want.get("match_id") is None or (match or "").upper() == want["match_id"].upper())
                self._check("disc %s md5" % disc, True, md5, want.get(key),
                            why="not used by this plan: %s" % ("matches" if same else
                                                               "differs from the pin (noted, not a stop)"))
                continue
            ok = _is_md5(md5) and _is_md5(want.get(key)) and md5.lower() == want.get(key).lower()
            if not self._check("disc %s md5" % disc, ok, md5, want.get(key)):         # 32 hex digits on both sides
                return "%s: %s Track 01 md5 %s is not the pinned games.json's %s %s" % (X, disc, md5, key,
                                                                                         want.get(key))
            wm = want.get("match_id")
            if wm is not None and not self._check("disc %s match id" % disc, (match or "").upper() == wm.upper(),
                                                   match, wm):
                return "%s: %s match id %s is not the pinned games.json's %s" % (X, disc, match, wm)
        for disc in sorted(need):
            if not self._check("disc %s present" % disc, disc in seen):
                if self.report.get("discs_from") == "files":
                    return "%s: %s is not in the helper's online folders (no Satiator: the helper loads it)" % (
                        X, disc)
                return "%s: %s is not on the card (ONLINE.MAN): %s" % (X, disc, OMSAT)
        return None

    def from_files(self, games):
        """([(disc, match id, md5)], front) read from the helper's online folders, or (None, None): each pinned disc
        by its match id in the shelf (the discs a MiSTer's helper loads), its Track 01 hashed here."""
        if self._prefetch is not None:
            self._prefetch.join()           # it is hashing the same files: its answers, not a second pass
        try:
            found = self._found(games)
        except Exception as e:          # noqa: BLE001 - a folder that cannot be read is a gate stop, not a crash
            self._check("discs from files", False, why="scan: %s" % e)
            found = []
        rows, fronts, cues = [], set(), {}
        for d, g, md5 in found:
            front = "aether" if md5 and md5 == d.get("track01_md5_aether") else \
                "switchboard" if md5 and md5 == d.get("track01_md5") else None
            if front:
                fronts.add(front)
            rows.append((d["disc"], "%08X" % g["id"], md5))
            cues[d["disc"]] = g["cue"]
        if not rows:
            return None, None
        self.report["disc_files"] = cues
        return rows, (fronts.pop() if len(fronts) == 1 else "switchboard")

    def _found(self, games):
        """[(pinned disc, its shelf entry, Track 01 md5)] for the discs the plan uses in the helper's online folders
        (rehearsal 3: every pinned disc there was hashed, and an old SBVON stopped the gate)."""
        shelf = getattr(self.lab.helper, "shelf", None)
        if shelf is None:
            return []
        if not shelf.games and shelf.searched() != []:
            shelf.scan()                    # at startup its scan may not have run yet
        out = []
        need = self.needed()
        for d in games.get("discs", []):
            if d.get("disc") not in need:
                continue
            try:
                g = shelf.find(int(str(d.get("match_id")), 16))
            except (TypeError, ValueError):
                g = None
            if g is None:
                continue
            t1 = _first_track(g["cue"])
            md5 = None
            if t1:
                try:
                    st = os.stat(t1)
                    key = (st.st_size, st.st_mtime)
                except OSError:
                    key = None
                had = self._md5s.get(t1)
                if had and key and had[:2] == key:
                    md5 = had[2]
                else:
                    md5 = _md5(t1)
                    if key and md5:
                        self._md5s[t1] = key + (md5,)
            out.append((d, g, md5))
        return out

    def record_clock(self):
        """NTP now, in the report as data (R2): not a check."""
        s = self.lab.stamps.sample_ntp("gate")
        if s is None:
            self.report["clock"] = None
            return
        self.report["clock"] = dict(offset_ms=s[0] * 1e3, root_distance_ms=s[1] * 1e3, source=s[2],
                                    jitter_ms=None if len(s) < 4 or s[3] is None else s[3] * 1e3)

    # ---- the two helpers ----

    def peer_changed(self):
        theirs = self.lab.peer_state.get("gate")
        if not (self.mine and theirs) or self.lab.stopped:
            return
        diffs = []
        for k, what in (("md5", "sbhelper.py md5"), ("commit", "helper commit"), ("linktest", "linktest build")):
            if self.mine.get(k) != theirs.get(k):
                diffs.append("%s %s %s, %s %s" % (what, self.lab.label, self.mine.get(k), theirs.get("console"),
                                                  theirs.get(k)))
        self.report["peer"] = dict(theirs)
        self._check("helpers agree", not diffs, why="; ".join(diffs))
        if diffs:
            self.lab._stop("the two consoles differ: " + "; ".join(diffs))
        else:
            self.write_report()

    def write_report(self, stop=None):
        self.report["ok"] = stop is None and self.passed
        if stop:
            self.report["stop"] = stop
        self.lab.log.put_json("gate.json", self.report)


def _s(b):
    return b.decode("ascii", "replace") if isinstance(b, (bytes, bytearray)) else (b or "")


def _is_md5(v):
    return isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{32}", v) is not None


def _same_commit(a, b):
    a, b = (a or "").lower(), (b or "").lower()
    if not (re.fullmatch(r"[0-9a-f]{7,40}", a) and re.fullmatch(r"[0-9a-f]{7,40}", b)):
        return False
    n = min(len(a), len(b))
    return a[:n] == b[:n]


def _plain(r, drop=()):
    return {k: (_s(v) if isinstance(v, (bytes, bytearray)) else v) for k, v in r.items() if k not in drop}


def _first_track(cue):
    try:
        with open(cue, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r'\s*FILE\s+"(.+)"', line)
                if m:
                    return os.path.join(os.path.dirname(cue), m.group(1))
    except OSError:
        pass
    return None


def _md5(path):
    h = hashlib.md5()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()
