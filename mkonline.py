#!/usr/bin/env python3
"""Make the switchboard's online discs from your own disc images.

  mkonline.py GAME SOURCE.cue OUTDIR     one game (GAME: SBDH, SBDHL, SBLB, ... or 'list')
  mkonline.py all SOURCE_DIR OUTDIR      every known image found under SOURCE_DIR

Writes OUTDIR/online/<GAME>/<GAME>.cue with a new Track 01 beside the untouched audio tracks (hard links when
SOURCE and OUTDIR share a drive, else copies), and out.desc: the Satiator's description of the image, which a disc's
switchboard mounts to start another game (the Satiator menu writes the same bytes when it boots one). Never writes to SOURCE. Runs mkdisc.py and patches/*/mk*.py; in the
PATCH-YOUR-OWN kit they find the prebuilt images in bin/ and Sega's XBAND files in lib/.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mkdesc import desc  # noqa: E402
KIT = (HERE / "bin").is_dir()
H2H_LIB = HERE / "lib" if KIT else Path("/Users/r11/Projects/retro/saturn/reference/docs/SATURN_DOCUMENTATION/NETLINK/H2H/library")
IMAGE = HERE / ("bin/switchboard.bin" if KIT else "build/switchboard.bin")
SB = ["--dial", "#199#", "--wait", "#099#"]


def hook(patch, short):
    return HERE / ("bin/hook-%s.bin" % short if KIT else "patches/%s/build/hook.bin" % patch)


# name: (source image, its Track 01 md5, patch step or None, mkdisc args, Track 01 md5 made with this kit's image)
GAMES = {
    "SBDH": ("Die Hard Arcade (USA), XBAND build H7", "11e8643b0b4f05ddc0f5e170d8e1f33a", None, [],
             "588e8c9549877881799f8222c2b03127"),
    "SBLB": ("Last Bronx (USA), XBAND build H9 IP1", "9deca82a8b8fefdbeb17194be2aab93d", None, [],
             "d2aabcd62ebef8ebb535e47bb930ae0a"),
    "SBTOUGE": ("Touge King The Spirits (Japan), XBAND build H11", "b837cfc1e395c3e536f2bf5f8fed6e15", None, [],
                "87bd5d880f8856d108c51cbe84da9ed3"),
    "SBHERC": ("Herc's Adventures (USA), XBAND build H6", "9b35764647e96c9978ccc3da715d112a", None, [],
               "7cef27ae49437d877cc724b8b77a80f4"),
    "SBWHEAT": ("Winter Heat (USA), XBAND build W16 rate2", "950a9d6101cd0ebdc46f3990f4a3d8a8", None, [],
                "1a26b17d0a272fb06110482e6e50ff90"),
    "SBKERIO": ("Keriotosse! (Japan), XBAND build val6 rc r2", "b64aef883ceef277aa764575357b142b", None, [],
                "7a35b9ff76f6c8e0f6d4cbf74c743436"),
    "SBBOMB": ("Saturn Bomberman (USA) (1S), Redump", "b0911243c1b96bdab6ecb5a641e81b4b",
               ("bomberman/mkbomb.py", "bomb", ["--loader", str(H2H_LIB / "LOADER.BIN")]), SB,
               "83f8cba0698c1a08a500354a7d607301"),
    "SBGH": ("Guardian Heroes (USA), Redump", "bfd0671f56d4580627f3a607cf1044a8",
             ("guardian-heroes/mkgh.py", "gh", ["--lib", str(H2H_LIB)]), SB + ["--mailbox", "060033FC"],
             "ac25d57c2b45cebb98fa4efb355160a7"),
    "SBMEGA": ("Fighters Megamix (USA) (RE), Redump", "ce4bfcd83a6efdba045d0ced146b9fa4",
               ("megamix/mkfm.py", "mega", ["--lib", str(H2H_LIB)]),
               SB + ["--mailbox", "06003FFC", "--save", "FIGHTERS_MM:06003A58:574"],
               "127a99049154f5a2d9a26de1d8d6d4a0"),
    "SBDHL": ("Die Hard Arcade (USA), retail", "cf92e7e4283e4b00a74855d5ec98a35f",
              ("die-hard/mkdh.py", "dh", ["--lib", str(H2H_LIB)]), SB + ["--mailbox", "06003FFC"],
              "ee5c5d0abd1c538b61b19f8c67bd850e"),
}


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def first_file(cue):
    for line in Path(cue).read_text(errors="replace").splitlines():
        s = line.strip()
        if s.upper().startswith("FILE") and '"' in s:
            return Path(cue).parent / s.split('"')[1]
    raise SystemExit("%s: no FILE line" % cue)


def run(script, *args):
    r = subprocess.run([sys.executable, "-I", str(HERE / script)] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    if r.returncode:
        raise SystemExit("%s failed:\n%s" % (script, r.stdout))
    return r.stdout


def make(name, cue, out, force=False):
    title, want_in, patch, args, want_out = GAMES[name]
    t1 = first_file(cue)
    got = md5(t1)
    if got != want_in:
        msg = "%s: Track 01 md5 %s, not %s (%s)" % (cue, got, want_in, title)
        if not force:
            raise SystemExit(msg + "; --force to try anyway")
        print("warning: " + msg)
    dest = Path(out) / "online" / name
    if dest.exists():
        raise SystemExit("%s already exists; remove it or pick another OUTDIR" % dest)
    with tempfile.TemporaryDirectory(dir=str(out)) as tmp:
        src = Path(cue)
        if patch:
            script, short, extra = patch
            h = hook(script.split("/")[0], short)
            run("patches/" + script, cue, Path(tmp) / "p", "--hook", h, "--name", name, *extra)
            src = Path(tmp) / "p" / (name + ".cue")
        run("mkdisc.py", src, Path(tmp) / "d", "--image", IMAGE, *args)
        made = next((Path(tmp) / "d").glob("* SWITCHBOARD.cue"))
        made.rename(made.with_name(name + ".cue"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(Path(tmp) / "d"), str(dest))
    (dest / "out.desc").write_bytes(desc(dest / (name + ".cue")))
    got = md5(first_file(dest / (name + ".cue")))
    ok = "matches this kit's reference build" if got == want_out else "DIFFERS from this kit's reference %s" % want_out
    print("%-8s %s  Track 01 %s (%s)" % (name, dest, got, ok))
    return got == want_out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", help="SBDH, SBLB, ..., 'all' or 'list'")
    ap.add_argument("source", nargs="?", help="the game's .cue, or for 'all' a folder searched for .cue files")
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--force", action="store_true", help="build even if Track 01 is not the tested image")
    a = ap.parse_args()
    g = a.game.upper()
    if g == "LIST" or not a.source or not a.outdir:
        for n, v in GAMES.items():
            print("%-8s %-50s Track 01 md5 %s" % (n, v[0], v[1]))
        return
    Path(a.outdir).mkdir(parents=True, exist_ok=True)
    if g != "ALL":
        if g not in GAMES:
            raise SystemExit("unknown game %s (mkonline.py list)" % a.game)
        sys.exit(0 if make(g, a.source, a.outdir, a.force) else 1)
    by_md5 = {v[1]: n for n, v in GAMES.items()}
    found = {}
    for cue in sorted(Path(a.source).rglob("*.cue")):
        try:
            n = by_md5.get(md5(first_file(cue)))
        except (OSError, SystemExit):
            continue
        if n and n not in found:
            found[n] = cue
    ok = True
    for n in GAMES:
        if n in found:
            ok &= make(n, found[n], a.outdir)
        else:
            print("%-8s not found (needs %s)" % (n, GAMES[n][0]))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
