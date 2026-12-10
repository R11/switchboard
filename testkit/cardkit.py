#!/usr/bin/env python3
"""Puts the Saturn online test kit on a Satiator SD card, and takes it off again.

  python3 cardkit.py install CARD     the kit onto the card (it asks you to type the card's name first)
  python3 cardkit.py restore CARD     the card back as it was; the test games go into the card's sbtest folder
  python3 cardkit.py verify CARD      are the kit's files on the card intact?
  python3 cardkit.py status CARD      is the kit on the card?
CARD is the card's drive: E: on Windows, /Volumes/NAME on a Mac.

Nothing on the card is ever deleted. A file the kit replaces is renamed beside it (NAME.sbtest-bak-<time>) and renamed
back by restore; the kit's own files and folders are moved into the card's sbtest/ folder, which you may delete
afterwards. Every step is written to sbtest/JOURNAL.json before it happens, so restore finishes the job whatever
interrupted an install or an earlier restore, and running it again is always safe. menu.bin is never touched. Files Aether itself
rewrites during the test (settings, the library index, favourites...) are copied aside first and put back by restore;
saves made during the test are listed and left where they are. Exit codes: 0 ok, 1 failed (says what state the card
is in), 2 usage / not a card / not installed / already installed, 3 the card's name was not confirmed, 4 a kit file
does not match its checksum (or the kit is unfinished), 5 not enough space.
Python 3.8 or newer, nothing else."""

import hashlib
import json
import ntpath
import os
import posixpath
import re
import shutil
import sys
import time

KIT_DIR = "sbtest"
JOURNAL = KIT_DIR + "/JOURNAL.json"
NEW, BAK = ".sbtest-new", ".sbtest-bak-"
# what Aether (R11/Aether claude/card-next2) rewrites on the card at boot, while browsing and online; copied aside at
# install and put back at restore (testkit_progress 3.1). A replace leaves <name>.NEW when cut.
SNAPSHOT = ["aether/SETTINGS.INI", "aether/FAVS.TXT", "aether/RECENT.TXT", "aether/PERGAME.INI", "aether/PERGAME.BAK",
            "aether/MUSICPOS.TXT", "aether/LIBRARY.IDX", "aether/LIBCHK.BIN", "aether/ONLINE.INI", "aether/DIAG.TXT",
            "aether/CHEATS.PAK", "aether/trip/AETHER.TRP"]
NEVER = {"menu.bin"}
# With the builder in the kit (MANIFEST "index"), LIBRARY.IDX and a v2 GAMES.DB are built on the PC for the tester's
# own card (build_index): the menu cannot scan a big card itself (Saturn 2, 689 folders: "card too big to scan"), and
# it refuses a v1 GAMES.DB.
CHUNK = 1 << 20


# -- the card --
def card_root(arg, nt=None):
    nt = os.name == "nt" if nt is None else nt
    if nt:
        p = ntpath.normpath(arg.strip())
        m = re.fullmatch(r"([A-Za-z]):\\?", p)
        if m:
            return m.group(1).upper() + ":\\"
        return p
    return arg.rstrip("/") or "/"


def root_shape(path, nt, system_drive=None):
    """True for the top folder of a removable card: a drive's root that is not the system drive (Windows), or a
    /Volumes/NAME (macOS) or another mount point (Linux). ntpath/posixpath, so either is testable anywhere."""
    if nt:
        drive, rest = ntpath.splitdrive(path)
        system = (system_drive or os.environ.get("SystemDrive", "C:")).upper()
        return bool(drive) and rest in ("\\", "/") and drive.upper() != system
    p = path.rstrip("/")
    if posixpath.dirname(p) == "/Volumes" and p != "/Volumes":
        return True
    return p not in ("", "/") and os.path.ismount(p)


def is_volume_root(card):
    return os.path.isdir(card) and root_shape(card, os.name == "nt")


def card_label(card):
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(261)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(card), buf, 261, None, None, None, None, 0)
        return buf.value if ok else ""
    return os.path.basename(card.rstrip("/"))


def free_bytes(card):
    return shutil.disk_usage(card).free


def _rename(a, b):
    os.rename(a, b)


# -- small helpers --
def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(CHUNK), b""):
            h.update(b)
    return h.hexdigest()


def at(card, rel):
    return os.path.join(card, *rel.split("/"))


def say(*a):
    print("cardkit:", *a)
    sys.stdout.flush()


def load_journal(card):
    try:
        with open(at(card, JOURNAL)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_journal(card, j):
    p = at(card, JOURNAL)
    with open(p + ".tmp", "w") as f:
        json.dump(j, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(p + ".tmp", p)


def listing(card):
    """name -> [size, mtime] of the saves and the launch descriptors (out.desc, out1..9.desc) on the card."""
    out = {}
    for d, dirs, files in os.walk(card):
        rel = os.path.relpath(d, card).replace(os.sep, "/")
        if rel == ".":
            dirs[:] = [x for x in dirs if x != KIT_DIR]
        saves = rel == "aether/SAVES" or rel.startswith("aether/SAVES/")
        for f in files:
            if saves or re.fullmatch(r"out[1-9]?\.desc", f, re.I):
                st = os.stat(os.path.join(d, f))
                out[(rel + "/" + f) if rel != "." else f] = [st.st_size, int(st.st_mtime)]
    return out


def unique(path):
    p, n = path, 1
    while os.path.lexists(p):
        n += 1
        p = "%s.%d" % (path, n)
    return p


# -- the kit --
def load_kit(kit):
    with open(os.path.join(kit, "MANIFEST.json")) as f:
        m = json.load(f)
    if "PLACEHOLDER" in json.dumps(m):
        raise ValueError("this kit is not finished: its MANIFEST.json still has PLACEHOLDER values")
    bad = [p for p in m["files"] if p.lower() in NEVER or p.startswith(KIT_DIR + "/") or ".." in p.split("/")]
    if bad:
        raise ValueError("this kit names files it must never write: %s" % ", ".join(bad))
    return m


def check_payload(kit, m):
    for rel, f in sorted(m["files"].items()):
        p = at(os.path.join(kit, "payload"), rel)
        if not os.path.isfile(p):
            return "%s is missing from the kit" % rel
        got = md5_of(p)
        if got != f["md5"]:
            return "%s does not match the kit's checksum (md5 %s, expected %s): download the kit again" % (
                rel, got, f["md5"])
    return None


# -- install --
def install(card, kit, ask=input, stamp=None):
    if not is_volume_root(card):
        say("%s is not the top folder of an SD card; give the card's drive (E: or /Volumes/NAME)" % card)
        return 2
    try:
        m = load_kit(kit)
    except (OSError, ValueError) as e:
        say(e)
        return 4
    why = check_payload(kit, m)
    if why:
        say(why + "; nothing on the card was changed")
        return 4
    j = load_journal(card)
    if j and j.get("state") != "restored":
        say("the test kit is already on this card (%s); run: python3 cardkit.py restore %s" % (j.get("state"), card))
        return 2
    label = card_label(card)
    files = m["files"]
    replaced = [r for r in files if os.path.lexists(at(card, r))]
    say("card %s, named %r; %d kit files (%d new, %d replace yours, kept beside them)" % (
        card, label, len(files), len(files) - len(replaced), len(replaced)))
    want = label or card
    if ask("Type the card's name (%s) to go on: " % want).strip() != want:
        say("the name did not match; nothing on the card was changed")
        return 3
    snap = [r for r in SNAPSHOT if r not in files]
    need = sum(f["size"] for f in files.values()) + sum(
        os.path.getsize(at(card, r)) for r in snap if os.path.isfile(at(card, r))) + (1 << 20)
    if free_bytes(card) < need:
        say("the card needs %d MB free, it has %d MB; nothing on the card was changed" % (
            need >> 20, free_bytes(card) >> 20))
        return 5
    menu = at(card, "menu.bin")
    menu_before = md5_of(menu) if os.path.isfile(menu) else None
    stamp = stamp or time.strftime("%Y%m%d-%H%M%S")
    say("scanning the card for saves and launch files first (this can take a while on a full card)")
    os.makedirs(at(card, KIT_DIR), exist_ok=True)
    old = at(card, JOURNAL)
    if os.path.exists(old):
        _rename(old, unique(at(card, "%s/JOURNAL-%s.json" % (KIT_DIR, stamp))))
    j = {"format": 1, "state": "installing", "stamp": stamp, "pins": m.get("pins", {}), "files": files, "steps": [],
         "snapshot": [], "listing": listing(card)}
    save_journal(card, j)
    try:
        _install(card, kit, j, snap, stamp)
        if m.get("index"):
            say("building the card's game index (LIBRARY.IDX, GAMES.DB) on this computer")
            try:
                built = build_index(card, kit, m)
            except Exception as e:                  # a scan that fails is reported, and the card put back
                raise OSError("the game index could not be built: %s" % e)
            _install_built(card, j, built, stamp)
    except OSError as e:
        say("install failed (%s); putting the card back" % e)
        failed = _undo(card, j, report=False)
        if failed:
            say("could not put back: %s. The card's sbtest/JOURNAL.json lists every change." % "; ".join(failed))
        else:
            say("the card is as it was")
        return 1
    if menu_before is not None and md5_of(menu) != menu_before:
        say("menu.bin changed during install: this must never happen; putting the card back")
        _undo(card, j, report=False)
        return 1
    bad = [r for r in files if md5_of(at(card, r)) != files[r]["md5"]]
    if bad:
        say("these files did not copy correctly: %s; putting the card back" % ", ".join(bad))
        _undo(card, j, report=False)
        return 1
    j["state"] = "installed"
    save_journal(card, j)
    say("Done. To undo: python3 cardkit.py restore %s" % card)
    return 0


def _intent(card, j, **s):
    """A step written to the journal (fsync'd) BEFORE it acts; _done() marks it after. Restore reads what is on the
    card, so it resolves a cut on either side of the action."""
    s["state"] = "intent"
    j["steps"].append(s)
    save_journal(card, j)
    return s


def _mark(card, j, s, state):
    s["state"] = state
    save_journal(card, j)


def _mkdirs(card, j, r):
    parts = r.split("/")[:-1]
    for i in range(len(parts)):
        rd = "/".join(parts[:i + 1])
        if not os.path.isdir(at(card, rd)):
            s = _intent(card, j, op="mkdir", path=rd)
            os.mkdir(at(card, rd))
            _mark(card, j, s, "done")


def _put(card, j, r, stamp):
    """The staged r (r + NEW) renamed into place, an existing file first renamed beside it; journal before each."""
    dst = at(card, r)
    if os.path.lexists(dst):
        bak = unique(dst + BAK + stamp)
        s = _intent(card, j, op="backup", path=r, to=os.path.relpath(bak, card).replace(os.sep, "/"),
                    md5=md5_of(dst))                  # the original, recognisable later wherever it is
        _rename(dst, bak)
        _mark(card, j, s, "done")
    s = _intent(card, j, op="place", path=r)
    _rename(dst + NEW, dst)
    _mark(card, j, s, "done")


def build_index(card, kit, man):
    """LIBRARY.IDX and a v2 GAMES.DB for this card, as Aether's card build makes them (R11/Aether tools/omsat
    cardbuild.build's scan, disc sets, IP.BIN dates, compat rows and USEREDIT.INI, without the covers), with the omsat
    modules the kit carries (stdlib only). Reads the card; writes nothing."""
    import importlib
    from pathlib import Path
    tools = os.path.join(kit, man["index"]["tools"])
    if tools not in sys.path:
        sys.path.insert(0, tools)
    cardscan = importlib.import_module("omsat.cardscan")
    discsets = importlib.import_module("omsat.discsets")
    compat = importlib.import_module("omsat.compat")
    useredit = importlib.import_module("omsat.useredit")
    gamesdb = importlib.import_module("omsat.gamesdb")
    with open(os.path.join(kit, man["index"]["gamesdb"]), "rb") as f:
        gdb = gamesdb.to_v2(f.read())
    recs, _, aliases = gamesdb.read_gamesdb(gdb)
    ue_path = at(card, "aether/USEREDIT.INI")
    ue_text = ""
    if os.path.isfile(ue_path):
        with open(ue_path, encoding="utf-8", errors="replace") as f:
            ue_text = f.read()
    date = int(time.strftime("%Y%m%d"))
    forced = cardscan.parse_match(ue_text)
    res = cardscan.scan(cardscan.FsSource(Path(card)), [r.key for r in recs], aliases, date,
                        forced_keys=forced or None)
    discsets.apply_edits(res, date, discsets.parse_overrides(ue_text))
    gdb, _ = gamesdb.fill_dates(gdb, res.dates)
    cdir = os.path.join(tools, "data", "compat")
    rules = compat.load(Path(cdir, "loader_compat.json"), Path(cdir, "controller_compat.json"), report=[],
                        save_tools_json=Path(cdir, "save_tools.json"))
    gdb, _ = compat.fill_compat(gdb, rules, compat.discs_of(res.entries, res.sysids), [])
    gdb, _ = useredit.apply(gdb, useredit.parse(ue_text) if ue_text else {})
    return {"aether/LIBRARY.IDX": res.data, "aether/GAMES.DB": gdb}


def _install_built(card, j, built, stamp):
    """The built index files: recorded in the journal (md5, so verify and restore know them), staged, checked, put."""
    for r in sorted(built):
        data = built[r]
        j["files"][r] = {"md5": hashlib.md5(data).hexdigest(), "size": len(data)}
        _mkdirs(card, j, r)
        s = _intent(card, j, op="stage", path=r)
        with open(at(card, r) + NEW, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if md5_of(at(card, r) + NEW) != j["files"][r]["md5"]:
            raise OSError("%s did not write correctly" % r)
        _mark(card, j, s, "done")
    for r in sorted(built):
        _put(card, j, r, stamp)


def _install(card, kit, j, snap, stamp):
    for r in snap:                                                   # what Aether may rewrite, copied aside
        src = at(card, r)
        existed = os.path.isfile(src)
        if existed:
            dst = at(card, "%s/snapshot/%s" % (KIT_DIR, r))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
        j["snapshot"].append({"path": r, "existed": existed})
    save_journal(card, j)
    for r in sorted(j["files"]):                                     # staged under a temporary name, checked
        _mkdirs(card, j, r)
        s = _intent(card, j, op="stage", path=r)
        shutil.copyfile(at(os.path.join(kit, "payload"), r), at(card, r) + NEW)
        if md5_of(at(card, r) + NEW) != j["files"][r]["md5"]:
            raise OSError("%s did not copy correctly" % r)
        _mark(card, j, s, "done")
    for r in sorted(j["files"]):                                     # then renamed into place, one at a time
        _put(card, j, r, stamp)


# -- restore --
def _aside(card, j, rel, removed):
    """rel (a file or a folder) moved into sbtest/removed-<time>/; nothing on the card is ever deleted."""
    src = at(card, rel)
    dst = unique(at(card, "%s/%s/%s" % (KIT_DIR, removed, rel)))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    _rename(src, dst)
    return os.path.relpath(dst, card).replace(os.sep, "/")


def _undo_step(card, j, s, removed, moved):
    """One step undone from what is on the card now, whichever side of its action a cut came. Safe to repeat: once
    undone it is marked, and the checks below never take the tester's own file for the kit's."""
    p = at(card, s["path"])
    kit_dirs = [x["path"] for x in j["steps"] if x["op"] == "mkdir"]
    if any(s["path"].startswith(d + "/") for d in kit_dirs):
        return                                # inside a folder the kit made: it leaves with that folder, in one piece
    if s["op"] in ("stage", "place"):
        if os.path.lexists(p + NEW):          # staged, never placed: the original (if any) is still at its backup
            _aside(card, j, s["path"] + NEW, removed)
        elif s["op"] == "place" and os.path.lexists(p):
            # placed: the original went to its backup first, so what is at p is normally the kit's file or what Aether
            # made of it. But if this undo failed once and the backup's undo then moved the kit's file away and put
            # the original back, p is the tester's again: leave it (its backup is undone, or p is the original by the
            # md5 journalled at backup time).
            bk = [x for x in j["steps"] if x["op"] == "backup" and x["path"] == s["path"]]
            if bk and (bk[-1].get("state") == "undone" or
                       (not os.path.lexists(at(card, bk[-1]["to"])) and md5_of(p) == bk[-1].get("md5"))):
                return
            _aside(card, j, s["path"], removed)
    elif s["op"] == "backup":
        bak = at(card, s["to"])
        if os.path.lexists(bak):              # the original is still aside: anything at p is not the tester's
            if os.path.lexists(p):
                _aside(card, j, s["path"], removed)
            _rename(bak, p)
    elif s["op"] == "mkdir":
        if os.path.isdir(p):                  # a folder the kit made, with whatever the test left in it
            moved.append(_aside(card, j, s["path"], removed))


def _undo(card, j, report=True):
    removed = j.setdefault("removed", "removed-" + time.strftime("%Y%m%d-%H%M%S"))
    failed, moved = [], []
    for s in reversed(j["steps"]):
        if s.get("state") == "undone":
            continue
        try:
            _undo_step(card, j, s, removed, moved)
            _mark(card, j, s, "undone")
        except OSError as e:
            failed.append("%s %s (%s)" % (s["op"], s["path"], e))
    for snap in j["snapshot"]:                                       # what Aether rewrote, back as it was
        r = snap["path"]
        try:
            if os.path.lexists(at(card, r + ".NEW")):
                _aside(card, j, r + ".NEW", removed)
            saved = at(card, "%s/snapshot/%s" % (KIT_DIR, r))
            if os.path.lexists(at(card, r)):
                if snap["existed"] and md5_of(at(card, r)) == md5_of(saved):
                    continue
                _aside(card, j, r, removed)
            if snap["existed"]:
                shutil.copy2(saved, at(card, r))
        except OSError as e:
            failed.append("put back %s (%s)" % (r, e))
    if report:
        _report(card, j, moved, removed)
    j["state"] = "restored" if not failed else "restore-incomplete"
    save_journal(card, j)
    return failed


def _report(card, j, moved, removed):
    before, now = j.get("listing", {}), listing(card)
    changed = sorted(r for r, v in now.items() if before.get(r) != v)
    if changed:
        say("made or changed during the test, left where they are:")
        for r in changed:
            say("  " + r)
    for m in moved:
        if m.endswith("/aether") or "/SAVES" in m or m.endswith("SAVES"):
            say("the test's Aether folder, with any SAVES made during the test, is kept in %s" % m)
            break


def restore(card):
    j = load_journal(card)
    if not j:
        say("the test kit was never put on this card (no %s)" % JOURNAL)
        return 2
    if j.get("state") == "restored":
        say("this card is already restored")
        return 0
    failed = _undo(card, j)
    if failed:
        say("could not put back: %s. Run restore again; sbtest/JOURNAL.json lists every change." % "; ".join(failed))
        return 1
    say("Done: the card is as it was before the test. The sbtest folder holds only the kit's notes; you may delete it.")
    return 0


def verify(card):
    j = load_journal(card)
    if not j or j.get("state") != "installed":
        say("the test kit is not on this card")
        return 2
    bad = [r for r, f in sorted(j["files"].items()) if not os.path.isfile(at(card, r)) or md5_of(at(card, r)) !=
           f["md5"]]
    for r in bad:
        say("changed or missing: " + r)
    if not bad:
        say("all %d kit files are intact" % len(j["files"]))
    return 1 if bad else 0


def status(card):
    j = load_journal(card)
    if not j:
        say("the test kit is not on this card")
        return 2
    say("state %s since %s, %d files, pins %s" % (j.get("state"), j.get("stamp"), len(j.get("files", {})),
                                                  json.dumps(j.get("pins", {}), sort_keys=True)))
    return 0


def main(argv):
    if len(argv) != 2 or argv[0] not in ("install", "restore", "verify", "status"):
        sys.stderr.write(__doc__.split("\n\n")[1] + "\n")
        return 2
    card = card_root(argv[1])
    if argv[0] == "install":
        return install(card, os.path.dirname(os.path.abspath(__file__)))
    return {"restore": restore, "verify": verify, "status": status}[argv[0]](card)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
