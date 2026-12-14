#!/usr/bin/env python3
"""Make the switchboard's online discs from your own disc images.

  mkonline.py GAME SOURCE.cue OUTDIR     one game (GAME: SBDHL, SBTANK, SBWH4, SBVON, ... or 'list')
  mkonline.py all SOURCE_DIR OUTDIR      every release disc's image found under SOURCE_DIR

Writes OUTDIR/AetherOnlineGames/<NAME>/<NAME>.cue (the folder a Satiator card and Aether read), NAME the game's plain title plus " (Aether)" (mkaether.py DISPLAY_NAMES; the code for
a disc not in a release), with a new Track 01 beside the untouched audio tracks, every track named <NAME> (Track NN).bin (hard links when
SOURCE and OUTDIR share a drive, else copies; an image with one .bin for every track is first cut into Redump's
one file per track), and out.desc: the Satiator's description of the image, which a disc's
switchboard mounts to start another game (the Satiator menu writes the same bytes when it boots one). Never writes to SOURCE. Runs mkdisc.py and patches/*/mk*.py.
The switchboard and hooks come from bin/ (the PATCH-YOUR-OWN kit) or build/ and patches/*/build/ (a checkout, after
./build.sh and patches/*/build.sh). The lockstep discs made from a retail image also need Sega's XBAND files in lib/
(--lib, SB_XBAND_LIB); those made from an XBAND build (no {lib} in their patch step's arguments) take them from it.
SBWC2 is made from the Redump image and LikeAGFeld's XBAND build RC2 of it (--rc2, SB_WC2_RC2: RC2's .cue).
"""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from mkdesc import desc  # noqa: E402
from mkdisc import cue_sheet, needs_split, split_cue, track01_md5  # noqa: E402
from mkaether import DISPLAY_NAMES  # noqa: E402
KIT = (HERE / "bin").is_dir()
H2H_LIB = Path(os.environ.get("SB_XBAND_LIB", str(HERE / "lib")))
WC2_RC2 = os.environ.get("SB_WC2_RC2")
H2H_FILES = ("LOADER.BIN", "FLD_KNL.BIN", "XBLIBUS.BIN", "XBAND.BIN", "DRAMDB.BIN", "XBAND.DAT", "GAMEINFO.BIN", "XBMAP.BIN")
IMAGE = HERE / ("bin/switchboard.bin" if KIT else "build/switchboard.bin")
# The images the reference Track 01 md5s below were made with (the 2026-11-27 kit); other builds make other bytes.
REF_IMAGES = {"switchboard": "281cba7c1f5ab89228aaf2fced65f100", "bomb": "7df04cdd0bc5f8e63510aef2838ef355",
              "gh": "cfc08ea06898aefe768557c14c2fc743", "mega": "e229c352f6a772fe32a57b5558a026bb",
              "dh": "d3d8b21d7aa641d64b90078e8ad76867", "dt": "71967d190f63896f6b959cedd83fd760",
              "wh": "b7089262301b761d603a196d66b57f82"}
SB = ["--dial", "#199#", "--wait", "#099#"]


PROBE = False               # --probe: the lag probe hooks (PROBE=1, patches/*/build-probe/), never a release disc


def hook(patch, short):
    if PROBE:
        return HERE / "patches" / patch / "build-probe" / "hook.bin"
    return HERE / ("bin/hook-%s.bin" % short if KIT else "patches/%s/build/hook.bin" % patch)


# name: what a player sees (DISPLAY_NAMES' for a release disc: folders, games.json), source image, its Track 01 md5, patch step or None, mkdisc args,
# Track 01 md5 made with this kit's image, retail: False for a disc made from an XBAND build (not in a release)
Game = namedtuple("Game", "name source md5 patch args ref retail", defaults=(True,))
GAMES = {
    "SBLB": Game("Last Bronx (USA)", "Last Bronx (USA), XBAND build H9 IP1",
                 "9deca82a8b8fefdbeb17194be2aab93d", None, [], "fcd3d9eade5dec44359f36994829fa4e", False),
    "SBTOUGE": Game("Touge King The Spirits (Japan)", "Touge King The Spirits (Japan), XBAND build H11",
                    "b837cfc1e395c3e536f2bf5f8fed6e15", None, [], "274c3826fcea3e59608c07479ae7f60b", False),
    "SBHERC": Game("Herc's Adventures (USA)", "Herc's Adventures (USA), XBAND build H6",
                   "9b35764647e96c9978ccc3da715d112a", None, [], "9d6c17e1ca2d2cee0c45aa80fa92828a", False),
    "SBKERIO": Game("Keriotosse! (Japan)", "Keriotosse! (Japan), XBAND build val6 rc r2",
                    "b64aef883ceef277aa764575357b142b", None, [], "eb1be3ffebeeaa5af387bc698e344b0a", False),
    "SBVON": Game(DISPLAY_NAMES["SBVON"], "Virtual-On for SegaNet (Japan)",
                  "9a7754533f9ff9fe8715b0e57655a04e", None, ["--dial", "#160#", "--wait", "#060#"],
                  "565b7d20a7cffb67c047264ece702071"),
    "SBDAY": Game(DISPLAY_NAMES["SBDAY"], "Daytona USA Circuit Edition (Japan)",
                  "e6809cf3f2feb49d7ca59a2a5ee651e4", None, ["--dial", "#161#", "--wait", "#061#"],
                  "7baedf48f7307230f12a92ecf83a5696"),
    "SBPB3": Game(DISPLAY_NAMES["SBPB3"], "Puzzle Bobble 3 for SegaNet (Japan)",
                  "bcb5eaa2fa33c83582e711bb05f67b14", None, ["--dial", "#162#", "--wait", "#062#"],
                  "387d4dd1bcd4b9f32279fd160ad8c647"),
    "SBWWS": Game(DISPLAY_NAMES["SBWWS"], "Sega Worldwide Soccer 98 (Japan)",
                  "764ac185df0074cf9e38235f1a0d7505", None, ["--dial", "#163#", "--wait", "#063#"],
                  "5069d24f85be06f3e4f36ed6f80b57f5"),
    "SBTUSK": Game(DISPLAY_NAMES["SBTUSK"], "Shadows of the Tusk (Japan)",
                   "f474b0c3418a7516a77ad05ab7ee6ba2", None, ["--dial", "#164#", "--wait", "#064#"],
                   "e345a8e79fc8c1fff900807d6498f498"),
    "SBRALJ": Game(DISPLAY_NAMES["SBRALJ"], "Sega Rally Championship Plus (Japan)",
                   "18ef32c494da9957aea796ce04e2abf5", None, ["--dial", "#165#", "--wait", "#065#"],
                   "a234ca4303e05674c1a2334df8feebc0"),
    "SBVFR": Game(DISPLAY_NAMES["SBVFR"], "Virtua Fighter Remix for SegaNet (Japan)",
                  "f205e50169703a8a00adc8d54717f73c", None, ["--dial", "#166#", "--wait", "#066#"],
                  "719e1ff1422f0051f4e8eba5cd19e7db"),
    "SBDEC": Game(DISPLAY_NAMES["SBDEC"], "Decathlete for SegaNet (Japan)",
                  "1a0b6e9a5e8214b6b3b390fda106e06a", None, ["--dial", "#167#", "--wait", "#067#"],
                  "477f9feb6e63c5db1d04948da644d22f"),
    "SBPUYO": Game(DISPLAY_NAMES["SBPUYO"], "Puyo Puyo Sun for SegaNet (Japan)",
                   "9e6bf1712a802ead8d2d1d87cbe37a5d", None, ["--dial", "#168#", "--wait", "#068#"],
                   "e40f6b1ddaaa5563d407ec0fa1b9a055"),
    "SBBOMB": Game(DISPLAY_NAMES["SBBOMB"], "Saturn Bomberman (USA) (1S), Redump",
                   "b0911243c1b96bdab6ecb5a641e81b4b", ("bomberman/mkbomb.py", "bomb", ["--loader", "{lib}/LOADER.BIN"]),
                   SB + ["--mailbox", "06005FFC", "--save", "BOMBERSO_01:06002EB0:C"], "b8de9ac86991163daf07eea43262c1dd"),
    "SBGH": Game(DISPLAY_NAMES["SBGH"], "Guardian Heroes (USA), Redump",
                 "bfd0671f56d4580627f3a607cf1044a8", ("guardian-heroes/mkgh.py", "gh", ["--lib", "{lib}"]),
                 SB + ["--mailbox", "06003FFC", "--save", "GUARDIAN_ON:002FC000:488"], "1dc88c5ed25b6b072da9f8b9679d532b"),
    "SBMEGA": Game(DISPLAY_NAMES["SBMEGA"], "Fighters Megamix (USA) (RE), Redump",
                   "ce4bfcd83a6efdba045d0ced146b9fa4", ("megamix/mkfm.py", "mega", ["--lib", "{lib}"]),
                   SB + ["--mailbox", "06003FFC", "--save", "FIGHTERS_ON:06003A58:574"],
                   "f9c708683842f5dfb04b9dcd68e8ad26"),
    "SBDHL": Game(DISPLAY_NAMES["SBDHL"], "Die Hard Arcade (USA), retail",
                  "cf92e7e4283e4b00a74855d5ec98a35f", ("die-hard/mkdh.py", "dh", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC"], "b59904a89be2a0316114afa704f4ec81"),
    "SBTANK": Game(DISPLAY_NAMES["SBTANK"], "Duke Nukem 3D (USA) (Death Tank Zwei)",
                   "653f4d65c053e2f5b44ab1bd09ceb69a", ("death-tank/mkdt.py", "dt", ["--lib", "{lib}"]),
                   SB + ["--mailbox", "06003FFC", "--save", "DEATHTNK_ON:060FE000:C80"],
                   "c667e8aa83e754a06e874ce24fe14ec5"),
    "SBRSG": Game(DISPLAY_NAMES["SBRSG"], "Radiant Silvergun (Japan), retail",
                  "86a11ab20e5f78ee4244cadda558cc25", ("radiant-silvergun/mkrsg.py", "rsg", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06002FFC", "--save", "RADIANT_ON:002FC000:74C"], None),
    "SBWH4": Game(DISPLAY_NAMES["SBWH4"], "Winter Heat (USA), retail",
                  "3a10f37b8fec880a0981868242809b28", ("winter-heat/mkwh.py", "wh", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC", "--save", "WINTERHT_ON:002FC000:8C8"],
                  "a26a1f757988adc0390744990379535d"),
    "SBKER4": Game(DISPLAY_NAMES["SBKER4"], "Keriotosse! (Japan), Redump",
                   "dbad4a2f0025e096b9b1033c0fe44d8e", ("keriotosse/mkker4.py", "ker4", ["--lib", "{lib}"]),
                   SB + ["--mailbox", "060F3BFC", "--save", "KERIOTOSSO0:06003300:5C"], None),
    "SBBATS": Game(DISPLAY_NAMES["SBBATS"], "Batsugun (Japan), Redump",
                   "f926cebcc89bc05f85133987c2dde2da", ("batsugun/mkbats.py", "bats", ["--lib", "{lib}"]),
                   SB + ["--mailbox", "06003FFC", "--save", "BATSUGUN_ON:002FC000:2D0"], None),
    "SBGAREG": Game(DISPLAY_NAMES["SBGAREG"], "Battle Garegga (Japan), Redump",
                    "b0c6d96fe425ac8468f9ea0eff44143d", ("battle-garegga/mkbgg.py", "bgg", ["--lib", "{lib}"]),
                    SB + ["--mailbox", "06003FFC", "--save", "GAREGGA_ON:002FC000:14D0"], None),
    "SBGFORCE": Game(DISPLAY_NAMES["SBGFORCE"], "Guardian Force (Japan), Redump",
                     "bcfc800d2697f324f4092d0f3c0b1286", ("guardian-force/mkgf.py", "gf", ["--lib", "{lib}"]),
                     SB + ["--mailbox", "06003FFC", "--save", "GUARDF_ON:002FC000:1D0"], None),
    "SBDDP": Game(DISPLAY_NAMES["SBDDP"], "DoDonPachi (Japan), Redump",
                  "52a1db1f0a2f60b8dc19e96a0ef39203", ("dodonpachi/mkddp.py", "ddp", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC", "--save", "DODONPAC_ON:002FC000:1C0"], None),
    "SBFV": Game(DISPLAY_NAMES["SBFV"], "Fighting Vipers (USA) (6S), Redump",
                 "34aa336b0a11b0b29c54ef4e9573c814", ("fighting-vipers/mkfv.py", "fv", ["--lib", "{lib}"]),
                 SB + ["--mailbox", "06003FFC", "--save", "FVIPER_ON:002FC000:C10"], None),
    "SBVF2": Game(DISPLAY_NAMES["SBVF2"], "Virtua Fighter 2 (USA) (RE), Redump",
                  "59931fdb3d121315268ca2a6348ad8d6", ("virtua-fighter-2/mkvf2.py", "vf2", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC", "--save", "VFIGHTER_ON:002FC000:2CA8"], None),
    "SBFPS": Game(DISPLAY_NAMES["SBFPS"], "Fire Prowrestling S - 6Men Scramble (Japan) (2M), Redump",
                  "737e83c03bb52f42a2d1e734cda1117b", ("fire-pro-s/mkfps.py", "fps", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC"], None),
    "SBTDD3": Game(DISPLAY_NAMES["SBTDD3"], "Three Dirty Dwarves (USA), Redump",
                   "14aad12cee42a5d1119cf3c8560e7d3a", ("three-dirty-dwarves/mk3dd.py", "tdd3", ["--lib", "{lib}"]),
                   SB + ["--mailbox", "060FC0FC", "--save", "3DWARVES_ON:060FC000:10"], None),
    "SBOASIS": Game(DISPLAY_NAMES["SBOASIS"], "Legend of Oasis, The (USA), Redump",
                    "eb0ba70a984d74fceec62f35b26e999d", ("legend-of-oasis/mkoasis.py", "oasis", ["--lib", "{lib}"]),
                    SB + ["--mailbox", "06003FFC", "--save", "OASIS2ONSV0:002FF000:2B8"], None),
    # the game's own two-player co-op (Idaten and Benten); no save
    "SBCHO": Game(DISPLAY_NAMES["SBCHO"], "Chou Aniki - Kyuukyoku... Otoko no Gyakushuu (Japan), Redump",
                  "4cfc765d24e06db5872f599c05d7d7bd", ("cho-aniki/mkcho.py", "cho", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC"], None),
    # the game's own two-player co-op (seat 2 joins in play with Start); the hook rides on A00.BIN
    "SBCOTTON": Game(DISPLAY_NAMES["SBCOTTON"], "Magical Night Dreams - Cotton Boomerang (Japan), Redump",
                     "b84b0a35d3e4dec786862cb12e7a36bd", ("cotton-boomerang/mkcb.py", "cb", ["--lib", "{lib}"]),
                     SB + ["--mailbox", "06003FFC", "--save", "COTTONBM_ON:002FC000:658"], None),
    # two-player versus; the hook rides on 1STREAD.PRG and BACKUP.Z carries its save name and unlocks
    "SBSFA": Game(DISPLAY_NAMES["SBSFA"], "Street Fighter Alpha - Warriors' Dreams (USA), Redump",
                  "bdc3ac318f0b249b07399d7a7c4eeea4", ("street-fighter-alpha/mksfa.py", "sfa", ["--lib", "{lib}"]),
                  SB + ["--mailbox", "06003FFC", "--save", "SF_ALPHA_ON:002FC000:7D4"], None),
    # Aether's ports, made from an XBAND build (no lib/); no reference build yet
    "SBGG2": Game("Gungriffon II 2P (Japan)", "Gungriffon II (Japan), XBAND build G5 (eaudunord)",
                  "3525980b0686cd79bc37107a49f887ed", ("gungriffon-ii/mkg5.py", "gg2", []),
                  SB + ["--mailbox", "06005FFC"], None, False),
    # from the Redump image, with LikeAGFeld's XBAND build RC2 of it as a build-side input (--rc2)
    "SBWC2": Game(DISPLAY_NAMES["SBWC2"], "WarCraft II - The Dark Saga (USA), Redump",
                  "634edb3622c00b75f55bbcf8d377420e", ("warcraft-ii/mkwc2.py", "wc2", ["--rc2", "{rc2}"]),
                  SB + ["--mailbox", "002E5DBC"], None),
}

# The lockstep discs' published match ids (games.json, sbhelper.py ROOM_GAME_IDS): mkdisc.py's default is a CRC over the
# game's files, hooks included, so a hook rebuild would move the id. Change one only when the lockstep wire changes.
MATCH_IDS = {"SBBOMB": "20EB4DDD", "SBGH": "E7558C56", "SBMEGA": "99C1ECA1", "SBDHL": "FE60B651", "SBTANK": "F3088D4F",
             "SBWH4": "5AD43FB7", "SBKER4": "C1D6678E", "SBWC2": "0B92CDD7",
             "SBBATS": "402C9A54", "SBGAREG": "3E7A892F", "SBGFORCE": "0630E1E1",
             "SBDDP": "A278D664",
             "SBFV": "0C542E8C", "SBVF2": "6D6A0788", "SBRSG": "D9B290D9", "SBFPS": "427EBFAF",
             "SBTDD3": "9CC23CB8", "SBOASIS": "E4225CD8", "SBCHO": "11659EE9",
             "SBCOTTON": "1CD04323", "SBSFA": "E074E35A"}

# The title players see on the Saturn and in the helper's lists, which the helper also matches the game on
# (sbhelper.py ROOM_GAMES): the plain retail title, at most 24 characters (TITLE_MAX); mkdisc.py --title.
TITLES = {"SBVON": "VIRTUAL-ON", "SBDAY": "DAYTONA USA CE", "SBPB3": "PUZZLE BOBBLE 3",
          "SBWWS": "SEGA WORLDWIDE SOCCER 98", "SBTUSK": "SHADOWS OF THE TUSK", "SBRALJ": "SEGA RALLY CHAMP. PLUS",
          "SBVFR": "VIRTUA FIGHTER REMIX", "SBDEC": "DECATHLETE", "SBPUYO": "PUYO PUYO SUN",
          "SBBOMB": "SATURN BOMBERMAN", "SBGH": "GUARDIAN HEROES", "SBMEGA": "FIGHTERS MEGAMIX",
          "SBDHL": "DIE HARD ARCADE", "SBTANK": "DEATH TANK ZWEI", "SBWH4": "WINTER HEAT", "SBKER4": "KERIOTOSSE",
          "SBWC2": "WARCRAFT II", "SBRSG": "RADIANT SILVERGUN", "SBBATS": "BATSUGUN", "SBGAREG": "BATTLE GAREGGA",
          "SBGFORCE": "GUARDIAN FORCE", "SBDDP": "DODONPACHI", "SBFV": "FIGHTING VIPERS", "SBVF2": "VIRTUA FIGHTER 2",
          "SBFPS": "FIRE PRO WRESTLING S", "SBTDD3": "THREE DIRTY DWARVES",
          "SBOASIS": "THE LEGEND OF OASIS", "SBCHO": "CHO ANIKI", "SBCOTTON": "COTTON BOOMERANG",
          "SBSFA": "STREET FIGHTER ALPHA"}


CARD_DIR = "AetherOnlineGames"     # the card's folder of online discs; satlaunch.c scans it first


def disc_name(disc):
    """The folder and file name a player copies: DISPLAY_NAMES' title for a release disc, else the code."""
    return DISPLAY_NAMES.get(disc, disc)


def disc_dir(online, disc):
    """disc's folder under online: its display name, or its code when only an older build's folder is there."""
    new, old = Path(online) / disc_name(disc), Path(online) / disc
    return old if not new.is_dir() and old.is_dir() else new


def disc_cue(online, disc):
    d = disc_dir(online, disc)
    return d / (d.name + ".cue")


def rename_disc(cue, stem):
    """Renames cue and every file it names to stem.cue and "stem (Track NN).bin", rewriting its FILE lines."""
    cue = Path(cue)
    files = cue_sheet(cue)[1]
    width = 2 if len(files) >= 10 else 1
    names = iter(["%s (Track %0*d).bin" % (stem, width, f["tracks"][0]["no"]) for f in files])
    lines = []
    for line in cue.read_text().splitlines():
        m = re.match(r'(\s*FILE\s+)(?:"[^"]+"|\S+)(.*)$', line)
        lines.append(m.group(1) + '"%s"' % next(names) + m.group(2) if m else line)
    for f, line in zip(files, (x for x in lines if re.match(r"\s*FILE", x))):
        os.rename(str(cue.parent / f["name"]), str(cue.parent / line.split('"')[1]))
    out = cue.with_name(stem + ".cue")
    with open(str(out), "w", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    if out != cue:
        cue.unlink()
    return out


# Release discs left out of `all`, games.json and the feed until the reason is gone.
UNBUILT = {"SBBATS": "the room hangs at its first lockstep frame in the VDP1 end-of-draw wait (rig, 2026-12-13)"}


def utility_discs(out):
    """The lobby and link test discs (build.sh's build/SBLOBBY and build/SBLINK, or the kit's bin/) copied into
    out/AetherOnlineGames/ under their display names; returns the codes copied."""
    done = []
    for code in UTILITY:
        src = HERE / ("bin" if KIT else "build") / code
        if not (src / (code + ".cue")).is_file():
            continue
        dest = Path(out) / CARD_DIR / disc_name(code)
        if dest.exists():
            raise SystemExit("%s already exists; remove it or pick another OUTDIR" % dest)
        with tempfile.TemporaryDirectory(dir=str(out)) as tmp:
            shutil.copytree(str(src), str(Path(tmp) / "d"))
            rename_disc(Path(tmp) / "d" / (code + ".cue"), dest.name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(Path(tmp) / "d"), str(dest))
        done.append(code)
    return done


UTILITY = ("SBLOBBY", "SBLINK")     # build.sh's discs with no game


def zero_unread(patch):
    """mkdisc.py --zero-unread for a disc laid out with library files the retail disc lacks (lib/'s, or RC2's)."""
    return bool(patch) and any(k in patch[2] for k in ("--lib", "--rc2"))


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


def need(path, how):
    if not Path(path).is_file():
        raise SystemExit("missing %s: %s" % (path, how))
    return md5(path)


def make(name, cue, out, force=False):
    title, want_in, patch, args, want_out = GAMES[name][1:6]
    ref = need(IMAGE, "run ./build.sh") == REF_IMAGES["switchboard"]
    if patch:
        script, short, extra = patch
        h = hook(script.split("/")[0], short)
        ref &= need(h, "run %spatches/%s/build.sh" % ("PROBE=1 " if PROBE else "", script.split("/")[0])) == \
            REF_IMAGES.get(short)
        for f in H2H_FILES if any("{lib}" in e for e in extra) else ():   # an XBAND build carries its own
            need(H2H_LIB / f, "Sega's XBAND files go in %s (or --lib DIR); see docs/patch-your-own.md" % H2H_LIB)
        if any("{rc2}" in e for e in extra):
            need(WC2_RC2 or "", "the WarCraft II XBAND build RC2's .cue: --rc2 or SB_WC2_RC2 (patches/warcraft-ii)")
    got = track01_md5(cue)
    if got != want_in:
        msg = "%s: Track 01 md5 %s, not %s (%s)" % (cue, got, want_in, title)
        if not force:
            raise SystemExit(msg + "; --force to try anyway")
        print("warning: " + msg)
    dest = Path(out) / CARD_DIR / disc_name(name)
    if dest.exists():
        raise SystemExit("%s already exists; remove it or pick another OUTDIR" % dest)
    with tempfile.TemporaryDirectory(dir=str(out)) as tmp:
        src = Path(cue)
        if needs_split(src):        # one .bin for the whole disc: the patch step and mkdisc.py take Redump's layout
            src = split_cue(src, Path(tmp) / "s")
        if patch:
            run("patches/" + script, src, Path(tmp) / "p", "--hook", h, "--name", name,
                *[e.format(lib=H2H_LIB, rc2=WC2_RC2) for e in extra])
            src = Path(tmp) / "p" / (name + ".cue")
        pin = ["--game-id", MATCH_IDS[name]] if name in MATCH_IDS and not PROBE else []
        zero = ["--zero-unread"] if zero_unread(patch) else []     # laid out with library files the retail disc lacks
        title = ["--title", TITLES[name]] if name in TITLES else []
        run("mkdisc.py", src, Path(tmp) / "d", "--image", IMAGE, *args, *pin, *zero, *title)
        rename_disc(next((Path(tmp) / "d").glob("* SWITCHBOARD.cue")), dest.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(Path(tmp) / "d"), str(dest))
    cue = dest / (dest.name + ".cue")
    (dest / "out.desc").write_bytes(desc(cue))
    got = md5(first_file(cue))
    if not ref:
        ok = "no reference: this switchboard or hook is not the 2026-11-27 kit's build"
    elif got == want_out:
        ok = "matches this kit's reference build"
    else:
        ok = "DIFFERS from this kit's reference %s" % want_out
    print("%-8s %s  Track 01 %s (%s)" % (name, dest, got, ok))
    return got == want_out or not ref


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", help="SBLB, SBBOMB, ..., 'all' or 'list'")
    ap.add_argument("source", nargs="?", help="the game's .cue, or for 'all' a folder searched for .cue files")
    ap.add_argument("outdir", nargs="?")
    ap.add_argument("--force", action="store_true", help="build even if Track 01 is not the tested image")
    ap.add_argument("--lib", help="folder holding Sega's XBAND files (default: lib/ here, or $SB_XBAND_LIB)")
    ap.add_argument("--rc2", help="WarCraft II: the XBAND build RC2's .cue (default: $SB_WC2_RC2)")
    ap.add_argument("--probe", action="store_true", help="the lag probe hooks (PROBE=1 patches/*/build.sh): a bench "
                    "disc for sbhelper.py --lag-probe, not for games.json")
    a = ap.parse_args()
    global H2H_LIB, PROBE, WC2_RC2
    PROBE = a.probe
    if a.lib:
        H2H_LIB = Path(a.lib)
    if a.rc2:
        WC2_RC2 = a.rc2
    g = a.game.upper()
    if g == "LIST" or not a.source or not a.outdir:
        for n, v in GAMES.items():
            print("%-8s %-50s Track 01 md5 %s%s" % (n, v.source, v.md5, "" if v.retail else "  (not in a release)"))
        return
    Path(a.outdir).mkdir(parents=True, exist_ok=True)
    if g != "ALL":
        if g not in GAMES:
            raise SystemExit("unknown game %s (mkonline.py list)" % a.game)
        sys.exit(0 if make(g, a.source, a.outdir, a.force) else 1)
    by_md5 = {v.md5: n for n, v in GAMES.items() if v.retail}
    found = {}
    for cue in sorted(Path(a.source).rglob("*.cue")):
        try:
            n = by_md5.get(track01_md5(cue))
        except (OSError, SystemExit):
            continue
        if n and n not in found:
            found[n] = cue
    ok = True
    for n in (n for n, v in GAMES.items() if v.retail):
        if n in UNBUILT:
            print("%-8s not built: %s" % (n, UNBUILT[n]))
        elif n in found:
            ok &= make(n, found[n], a.outdir)
        else:
            print("%-8s not found (needs %s)" % (n, GAMES[n].source))
    copied = utility_discs(a.outdir)
    for n in UTILITY:
        print("%-8s %s" % (n, Path(a.outdir) / CARD_DIR / disc_name(n) if n in copied else "not found (run ./build.sh)"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
