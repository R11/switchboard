"""The S0 version gate (#20, 14:23Z; the manifest spec of 17:09Z): before any measurement, each console's discs, its
linktest build and its helper are checked against the pinned games.json, both helpers compare notes, and the clock is
checked. Any mismatch stops the session in S0 and says what differs. Its report is gate.json (data list R5).

What is checked, for console X:
- IDENT: LT_GO v2 and the lab caps; the forwarded /aether/ONLINE.MAN (format 1, front aether|switchboard); every disc
  it lists that games.json has, by Track 01 md5 (track01_md5_aether or track01_md5 by front) and match id; SBLINK,
  SBWH4 and SBBOMB must be there; its switchboard_commit and games_json_schema against the pin.
- No Satiator (MiSTer): the helper reads the discs itself from its game folders (as mkmanifest.py --check).
- linktest's build (IDENT's version and commit) against the pin's release.
- This helper: sbhelper.py's md5 and the commit it is pinned to; the other helper's must be the same.
- The clock: NTP offset <= 5 ms and its uncertainty <= 2 ms (unknown fails).
"""

import hashlib
import json
import os
import re

import labwire as lw

REQUIRED = ("SBLINK", "SBWH4", "SBBOMB")
OFFSET_MAX_S = 0.005
UNCERTAINTY_MAX_S = 0.002
OMSAT = "run `python -m omsat …`"


class Gate:
    """The IDENT runner and the gate's checks."""

    def __init__(self, lab):
        self.lab = lab
        self._games = None
        self.report = dict(console=lab.label, checks=[], ok=None)
        self.mine = None            # what we tell the peer
        self.passed = False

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
            why = self.check_clock()
        if why is not None:
            self.lab._stop(why)
            return
        self.passed = True
        self.mine = dict(op="gate", md5=self.lab.helper_md5, commit=self.lab.commit(),
                         linktest="%s/%s" % (_s(r.get("version")), _s(r.get("commit"))),
                         front=self.report.get("front"), console=self.lab.label)
        self.lab._peer_send(self.mine)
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
        if r.get("satiator") is True:
            if r.get("manifest_status") == 12:
                self._check("manifest", False, why="absent")
                return "%s: no card manifest: %s" % (X, OMSAT)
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
            self._check("discs from files", False, why="no game folders with the discs")
            return "%s: no Satiator and no disc files to check: put the release's discs in the helper's game " \
                   "folders" % X
        self.report.update(front=front, discs_from="files")
        return self.check_discs(rows, front, games)

    def check_discs(self, rows, front, games):
        X = "console %s" % self.lab.label
        key = "track01_md5_aether" if front == "aether" else "track01_md5"
        pinned = {d["disc"]: d for d in games.get("discs", [])}
        seen = set()
        for disc, match, md5 in rows:
            seen.add(disc)
            want = pinned.get(disc)
            if want is None:
                self._check("disc %s" % disc, True, why="not in games.json: not checked")
                continue
            if not self._check("disc %s md5" % disc, (md5 or "").lower() == (want.get(key) or "").lower(), md5,
                               want.get(key)):
                return "%s: %s Track 01 md5 %s is not the pinned games.json's %s %s" % (X, disc, md5, key,
                                                                                         want.get(key))
            wm = want.get("match_id")
            if wm is not None and not self._check("disc %s match id" % disc, (match or "").upper() == wm.upper(),
                                                   match, wm):
                return "%s: %s match id %s is not the pinned games.json's %s" % (X, disc, match, wm)
        for disc in REQUIRED:
            if not self._check("disc %s present" % disc, disc in seen):
                return "%s: %s is not on the card (ONLINE.MAN): %s" % (X, disc, OMSAT)
        return None

    def from_files(self, games):
        """([(disc, match id, md5)], front) read from the helper's game folders, or (None, None)."""
        shelf = getattr(self.lab.helper, "shelf", None)
        folders = list(getattr(shelf, "folders", None) or [])
        rows, fronts = [], set()
        for d in games.get("discs", []):
            for folder in folders:
                cue = os.path.join(folder, d["disc"], d["disc"] + ".cue")
                if not os.path.isfile(cue):
                    continue
                t1 = _first_track(cue)
                if t1 is None:
                    continue
                md5 = _md5(t1)
                front = "aether" if md5 == d.get("track01_md5_aether") else \
                    "switchboard" if md5 == d.get("track01_md5") else None
                if front:
                    fronts.add(front)
                rows.append((d["disc"], d.get("match_id"), md5))
                break
        if not rows:
            return None, None
        return rows, (fronts.pop() if len(fronts) == 1 else "switchboard")

    def check_clock(self):
        X = "console %s" % self.lab.label
        s = self.lab.stamps.sample_ntp("gate")
        if s is None:
            self._check("clock", False, why="no NTP reading")
            return "%s: clock offset unknown (no NTP reading on this DreamPi)" % X
        off, unc, src = s
        self.report.update(clock=dict(offset_ms=off * 1e3, uncertainty_ms=unc * 1e3, source=src))
        if not self._check("clock offset", abs(off) <= OFFSET_MAX_S, off * 1e3, OFFSET_MAX_S * 1e3):
            return "%s: clock offset %.1f ms is over %.0f ms (%s)" % (X, off * 1e3, OFFSET_MAX_S * 1e3, src)
        if not self._check("clock uncertainty", unc <= UNCERTAINTY_MAX_S, unc * 1e3, UNCERTAINTY_MAX_S * 1e3):
            return "%s: clock uncertainty %.1f ms is over %.0f ms (%s)" % (X, unc * 1e3, UNCERTAINTY_MAX_S * 1e3, src)
        return None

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
