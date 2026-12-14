#!/usr/bin/env python3
"""One console's lockstep session in Beetle, in process, for the 2-byte-pad hooks (Guardian Heroes, Fighters Megamix,
Die Hard Arcade, Death Tank Zwei, Winter Heat, Batsugun, Battle Garegga, Guardian Force, DoDonPachi,
Fighting Vipers, Virtua Fighter 2, Cotton Boomerang, Street Fighter Alpha, Cho Aniki: rig/chobench.py drives it):
a --plain disc built with the HARNESS=1 hook (a RAM mailbox at 0x06002800 in place of the UART), the helper's own host
relay and feed (helper/sbhelper.py) in place of the call. Seat 1 is this console (Beetle pad 1, scripted); the other
seats are bots (Death Tank: --seats, 2-7).

  RIG=<kit> $RIG/.venv/bin/python lsharness.py gh|mega|dh|dt|wh|bats|bgg|gf|ddp|fv|vf2|cb|sfa PLAIN.cue OUT [--delay 6] [--runs 3000] [--jitter 0.2]
                                                                  [--window 2] [--rare] [--save FILE]

--jitter: the fraction of fields the Saturn is sent nothing; --window: the helper's queue for it (a small one makes it
wait). --rare: the helper never asks for a pad every run (a slow line). --save: a SAV1 shared save (sav1()) put in
place before the hook boots; --bup: this console's internal backup RAM at power on (bup_image()), and OUT/bup-after.bin
at the end. Prints a JSON summary line last; "pad_bad" counts runs whose pad as the helper rebuilt it
differs from the pad the hook took (the hook logs it, HARNESS only).
"""

import argparse
import json
import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SWB = HERE.parent
sys.path.insert(0, str(SWB / "helper"))
sys.path.insert(0, str(SWB / "patches" / "bomberman"))
import sbhelper as sb  # noqa: E402

MB = 0x06002800             # hook.c HARNESS: rx head, rx tail, tx head; rx ring +0x10, tx ring +0x90, pad log +0xD0,
                            # hold flags +0x150
GAMES = {
    "gh": dict(dir="guardian-heroes", hook_base=0x06003320, mailbox=0x06003FF8, boot=("a", "start"), save=0x002FC000),
    "mega": dict(dir="megamix", hook_base=0x06002E40, mailbox=0x06003FF8, boot=()),
    "dh": dict(dir="die-hard", hook_base=0x06002E40, mailbox=0x06003FF8, boot=(), mk="mkdh.py"),
    "dt": dict(dir="death-tank", hook_base=0x06002E40, mailbox=0x06003FF8, boot=(), mk="mkdt.py", save=0x060FE000,
               late_save=True),
    "rsg": dict(dir="radiant-silvergun", hook_base=0x06002E40, mailbox=0x06002FF8, boot=(), mk="mkrsg.py",
                save=0x002FC000),
    "wh": dict(dir="winter-heat", hook_base=0x06003640, mailbox=0x06003FF8, boot=(), mk="mkwh.py", mb=0x06003E00,
               save=0x002FC000),
    "bats": dict(dir="batsugun", hook_base=0x06003200, mailbox=0x06003FF8, boot=("start",), mk="mkbats.py",
                 save=0x002FC000),
    "bgg": dict(dir="battle-garegga", hook_base=0x06003200, mailbox=0x06003FF8, boot=("start",), mk="mkbgg.py",
                save=0x002FC000),     # hook_base: the image; the body runs from 0x002FE000
    "gf": dict(dir="guardian-force", hook_base=0x06003310, mailbox=0x06003FF8, boot=("start",), mk="mkgf.py",
               save=0x002FC000),
    "ddp": dict(dir="dodonpachi", hook_base=0x06003300, mailbox=0x06003FF8, boot=("start",), mk="mkddp.py",
                save=0x002FC000),
    "fv": dict(dir="fighting-vipers", hook_base=0x06002E40, mailbox=0x06003FF8, boot=(), mk="mkfv.py", save=0x002FC000),
    "vf2": dict(dir="virtua-fighter-2", hook_base=0x06002E40, mailbox=0x06003FF8, boot=(), mk="mkvf2.py",
                save=0x002FC000),
    "cb": dict(dir="cotton-boomerang", hook_base=0x0604F750, mailbox=0x06003FF8, boot=(), mk="mkcb.py",
               save=0x002FC000),      # hook_base: appended to A00.BIN
    "sfa": dict(dir="street-fighter-alpha", hook_base=0x060567E0, mailbox=0x06003FF8, boot=(), mk="mksfa.py",
                save=0x002FC000, mb=0x06057600, late_arm=True),     # late_arm: it arms at the intro, after the
                # game's BUP library has taken the mailbox's RAM
    "cho": dict(dir="cho-aniki", hook_base=0x06003200, mailbox=0x06003FF8, boot=(), mk="mkcho.py"),
    "oasis": dict(dir="legend-of-oasis", hook_base=0x06003000, mailbox=0x06003FF8, boot=(), mk="mkoasis.py",
                  save=0x002FF000),
}


DH_GO = 3000                    # Die Hard's lockstep starts before its logos: by this run the intro is up


def dh_local(run):
    """Die Hard: Start at the intro and the title menu (DIE HARD ARCADE), then walk and punch; Start again every 1200
    runs (a continue, or a new game from the attract)."""
    if run < DH_GO:
        return []
    k = (run - DH_GO) % 1200
    if run in range(DH_GO, DH_GO + 4) or run in range(DH_GO + 130, DH_GO + 134) or (run > DH_GO + 1200 and k < 4):
        return ["start"]
    if run < DH_GO + 400:
        return []
    d = DIRS[(run // 24) % len(DIRS)]
    return ([d] if d else []) + (["a"] if run % 20 < 2 else [])


def dh_bot(frame):
    """Die Hard's seat 2: Start to join once the game runs, then walk and punch (R L D U St A C B | R X Y Z L 0 0 0)."""
    if frame < DH_GO + 700:
        return 0
    if frame < DH_GO + 704 or (frame - DH_GO) % 1200 in (700, 701, 702, 703):
        return 0x0800
    return (0x8000 if (frame >> 6) & 1 else 0x4000) | (0x0400 if frame % 16 < 2 else 0)


DT_PERIOD = 1200


def dt_bits(run, seat):
    """Death Tank, every seat by run (2-byte pad): Start, A (PLAY GAME, join, fire), aim and drive; seats past the first
    fire straight up (their own shells end their round), and every third period self-destruct (hold Start, then A B C:
    they leave the game, which ends it); Start carries through results and the shop. Seat 1 presses left in the join
    screen (fewer rounds, 5 at the least) and aims with it later."""
    k = run % DT_PERIOD
    quit = (run // DT_PERIOD) % 3 == 2
    if k < 3 or k in range(600, 1001, 100) and k % 100 < 3 or (k - 600) % 100 < 3 and 600 <= k <= 1000:
        return 0x0800
    if 60 + 10 * seat <= k < 63 + 10 * seat:
        return 0x0400
    if seat and quit and 500 <= k < 520:
        return 0x0800
    if seat and quit and 520 <= k < 530:
        return 0x0F00
    if seat and 100 <= k < 500:
        return 0x0400 if (k + 7 * seat) % 30 < 2 else 0
    if 100 <= k < 500:
        f = run + 37 * seat
        if not seat and run < DT_PERIOD and k % 20 < 4 and k < 340:
            return 0x4000
        d = (0x1000, 0x2000, 0, 0x8000, 0x4000, 0)[(f // 30) % 6]
        return d | (0x0400 if f % 50 < 2 else 0) | (0x0008 if (f // 70) & 1 else 0x0080)
    return 0


def dt_local(run):
    v = dt_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def dt_bot(frame, seat=1):
    return dt_bits(frame, seat)


WH_PERIOD = 2400


def wh_bits(run, seat):
    """Winter Heat, every seat by run (2-byte pad): seat 1 takes the title (START) and 11 EVENT HEAT (A); the others
    join at character select with START; then everyone mashes A (the events' run and push), a few seats at their own
    pace, holds still for 60 runs in every 600 (a start waits for no buttons), and taps B now and then (jump, tuck)."""
    if run < 400:
        if not seat and run in (60, 61, 62, 63, 260, 261, 262, 263):
            return 0x0800 if run < 200 else 0x0400
        if seat and run in range(330 + 8 * seat, 334 + 8 * seat):
            return 0x0800
        return 0
    k = (run + 13 * seat) % 600
    if k < 60:
        return 0
    return (0x0400 if (run // (1 + seat % 2)) % 2 else 0) | (0x0100 if k % 97 < 2 else 0)


def wh_local(run):
    v = wh_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def wh_bot(frame, seat=1):
    return wh_bits(frame, seat)


GH_MOVIE = 400                  # the intro movie's runs: seat 2 skips it at run 100; at this run both end it (SYNC)


def gh_bits(run, seat):
    """Guardian Heroes, every seat by run from the intro movie (rig/gh6.py's story timings after it): seat 2 skips the
    movie (START), seat 1 takes the title (START) and STORY MODE (A), seat 2 joins at player select (START, right, A),
    seat 1 picks (A); C through the dialogue, then both walk and attack."""
    if run <= GH_MOVIE:
        return 0xFFFF if run == GH_MOVIE else 0x0800 if seat and 100 <= run < 104 else 0
    run -= GH_MOVIE + 1
    hit = lambda at: at <= run < at + 4      # noqa: E731
    if not seat:
        if hit(180):
            return 0x0800
        if hit(330) or hit(1070):
            return 0x0400
    elif hit(930):
        return 0x0800
    elif hit(990):
        return 0x8000
    elif hit(1030):
        return 0x0400
    if run < 2270:
        return 0
    if run < 3770:
        return 0x0200 if run % 30 < 2 else 0
    d = (0x8000, 0x2000, 0x8000, 0x1000, 0x4000)[(run // 40 + seat) % 5]
    return d | ((0x0400, 0x0100, 0x0200)[(run // 60) % 3] if run % 20 < 3 else 0)


def gh_local(run):
    v = gh_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b and v != 0xFFFF]


def gh_bot(frame, seat=1):
    return gh_bits(frame, seat)


RSG_GO = 900                    # Radiant Silvergun: by this run after the lockstep starts (GAME.BIN's logos) the title is up
RSG_JOIN = 2900                 # Saturn mode's Stage 3 is playing by this run


RSG_MENU = None               # seat 1's presses by run (--rsg-arcade: ARCADE mode and a coin, L), then RSG_ARC_JOIN
RSG_ARC_MENU = dict([(900, 0x0800), (960, 0x2000), (1000, 0x2000), (1040, 0x0400)] +
                    [(1200 + 30 * k, 0x1000) for k in range(4)] +
                    [(1330, 0x0400), (1400, 0x8000), (1450, 0x0100), (1500, 0x0800), (1650, 0x0800), (1720, 0x0008),
                     (1780, 0x0800), (1830, 0x0400)])
RSG_ARC_JOIN = 3800


def rsg_stage_menu(k):
    """--rsg-stage K: seat 1's presses by run to OPTION+'s Stage Select, RIGHT K times (3, 2, 4, 5, 6), GAME START."""
    m = [(900, 0x0800), (960, 0x2000), (1000, 0x2000), (1040, 0x0400)] + [(1200 + 30 * i, 0x1000) for i in range(5)]
    m += [(1360, 0x0400)] + [(1420 + 40 * i, 0x8000) for i in range(k)]
    t = 1420 + 40 * k
    return dict(m + [(t + 20, 0x0100), (t + 80, 0x0800), (t + 230, 0x0800), (t + 300, 0x0400)])


RSG_MOVIE_NOISE = ((0x00240000, 0x002B0000), (0x0601AE5C, 0x0601AE60))    # the movie decoder's buffers, CD status
RSG_ATTRACT = None             # --rsg-attract: (skip, sync, end) runs, the title idles into the attract movie first


def rsg_bits(run, seat):
    """Radiant Silvergun, every seat by run (2-byte pad): seat 1 takes the title (START) and GAME START (A); seat 2
    joins the stage with START; then both weave and fire A, B and C in turn (each its own weapon). --rsg-attract: the
    title idles into the attract movie, seat 2 skips it with START and, a console, ends its movie at a fixed run
    (LS_PAD_SYNC until the old script resumes, RSG_ATTRACT's end runs later). --rsg-arcade:
    OPTION's GAME CONFIG to ARCADE, a coin and START, seat 2 a coin and START at RSG_ARC_JOIN."""
    if RSG_ATTRACT:
        skip, sync, end = RSG_ATTRACT
        if run < end:
            return 0x0800 if seat and skip <= run < skip + 4 else 0xFFFF if seat and run >= sync else 0
        run -= end - RSG_GO + 100
    if RSG_MENU:
        if run < RSG_ARC_JOIN - 100:
            return next((v for r, v in RSG_MENU.items() if not seat and r <= run < r + 4), 0)
        if seat and run in range(RSG_ARC_JOIN, RSG_ARC_JOIN + 4):
            return 0x0008 if RSG_MENU is RSG_ARC_MENU else 0
        if seat and run in range(RSG_ARC_JOIN + 40, RSG_ARC_JOIN + 44):
            return 0x0800
        run -= RSG_ARC_JOIN - RSG_JOIN
    if run < RSG_JOIN - 100:
        return 0x0800 if not seat and run in range(RSG_GO, RSG_GO + 4) else \
            0x0400 if not seat and run in range(RSG_GO + 150, RSG_GO + 154) else 0
    if seat and run in range(RSG_JOIN, RSG_JOIN + 4):
        return 0x0800
    if run < RSG_JOIN + 60:
        return 0
    d = (0x8000, 0x1000, 0x4000, 0x2000, 0, 0x9000, 0x6000)[((run + 53 * seat) // 40) % 7]
    return d | (0x0400, 0x0100, 0x0200, 0x0400)[((run + 97 * seat) // 300) % 4]


def rsg_local(run):
    v = rsg_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def rsg_bot(frame, seat=1):
    return rsg_bits(frame, seat)


def rsg_lives(h):
    """Both ships' lives held at 2 (a stage's play, not a game over), poked at a held step on every console alike."""
    for a in (0x06076AB6, 0x06076AB7):
        if h.s.peek(a, 1)[0] == 1:
            h.s.poke(a, b"\x02")


BATS_PERIOD = 1500


def bats_bits(run, seat):
    """Batsugun, both seats by run (2-byte pad): seat 1 presses Start at the title twice, seat 2 joins with Start, and
    both again every period (a continue or a new game); between, each ship moves its own way, fires (A, every other
    run) and bombs (B) now and then."""
    k = run % BATS_PERIOD
    if (not seat and k in range(200, 204) or k in range(400, 404)) or (seat and k in range(450, 454)):
        return 0x0800
    if k < 500:
        return 0
    d = (0x1000, 0x8000, 0, 0x2000, 0x4000, 0)[((run + 97 * seat) // (20 + 7 * seat)) % 6]
    return d | (0x0400 if (run + seat) & 1 else 0) | (0x0100 if (k + 50 * seat) % 400 < 2 else 0)


def bats_local(run):
    v = bats_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def bats_bot(frame, seat=1):
    return bats_bits(frame, seat)


BGG_PERIOD = 1800


def bgg_bits(run, seat):
    """Battle Garegga, both seats by run (2-byte pad): seat 1 Start at the title, Start on GAME START, A on a plane;
    seat 2 joins with Start and picks with A; both again every period (a continue or a new game); between, each ship
    moves its own way, fires (A, every other run) and bombs (B) now and then."""
    k = run % BGG_PERIOD
    if not seat and (k in range(200, 204) or k in range(400, 404)) or seat and k in range(650, 654):
        return 0x0800
    if not seat and k in range(600, 604) or seat and k in range(800, 804):
        return 0x0400
    if k < 900:
        return 0
    d = (0x1000, 0x8000, 0, 0x2000, 0x4000, 0)[((run + 97 * seat) // (20 + 7 * seat)) % 6]
    return d | (0x0400 if (run + seat) & 1 else 0) | (0x0100 if (k + 50 * seat) % 400 < 2 else 0)


def bgg_local(run):
    v = bgg_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def bgg_bot(frame, seat=1):
    return bgg_bits(frame, seat)


GF_PERIOD = 1800


def gf_bits(run, seat):
    """Guardian Force, both seats by run (2-byte pad): seat 1 presses Start at the title twice, seat 2 joins with Start
    once the stage runs, and both again every period (a continue or a new game); between, each tank moves its own way,
    fires (A, every other run), turns its turret (B, held a while) and bombs (C) now and then."""
    k = run % GF_PERIOD
    if not seat and (k in range(200, 204) or k in range(400, 404)) or seat and k in range(700, 704):
        return 0x0800
    if k < 600:
        return 0
    d = (0x1000, 0x8000, 0, 0x2000, 0x4000, 0)[((run + 97 * seat) // (20 + 7 * seat)) % 6]
    return d | (0x0400 if (run + seat) & 1 else 0) | (0x0100 if (k + 90 * seat) % 300 < 40 else 0) | \
        (0x0200 if (k + 50 * seat) % 500 < 2 else 0)


def gf_local(run):
    v = gf_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def gf_bot(frame, seat=1):
    return gf_bits(frame, seat)


DDP_PERIOD = 1500


def ddp_bits(run, seat):
    """DoDonPachi, both seats by run (2-byte pad): seat 1 presses Start at the title twice and A through the selects,
    seat 2 joins with Start and A, both again every period (a continue or a new game); between, each ship moves its own
    way, holds A (the laser) in bursts, taps C (shot) and now and then B (bomb). The menu timings are not calibrated."""
    k = run % DDP_PERIOD
    if not seat and (k in range(200, 204) or k in range(400, 404)) or seat and k in range(450, 454):
        return 0x0800
    if not seat and (k in range(500, 504) or k in range(560, 564)) or seat and k in range(520, 524):
        return 0x0400
    if k < 600:
        return 0
    d = (0x1000, 0x8000, 0, 0x2000, 0x4000, 0)[((run + 97 * seat) // (20 + 7 * seat)) % 6]
    fire = 0x0400 if ((run + 31 * seat) // 90) & 1 else (0x0200 if (run + seat) & 1 else 0)
    return d | fire | (0x0100 if (k + 50 * seat) % 400 < 2 else 0)


def ddp_local(run):
    v = ddp_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def ddp_bot(frame, seat=1):
    return ddp_bits(frame, seat)


CB_GO = 1600


def cb_bits(run, seat):
    """Cotton Boomerang, both seats by run (2-byte pad): seat 1 presses Start at the title and on GAME START and picks
    three characters with A; seat 2 joins in play with Start and picks its three. Then each witch moves its own way and
    holds A (shot) in bursts, now and then B; every 1200 runs each seat presses Start twice (a pause and its end in
    play, a continue or a new pick after a game over). The menu timings are not calibrated."""
    if run < CB_GO:
        if not seat and (run in range(100, 104) or run in range(400, 404) or run in range(500, 504)):
            return 0x0800
        if not seat and (run in range(640, 644) or run in range(700, 704) or run in range(760, 764)):
            return 0x0400
        if seat and run in range(1300, 1304):
            return 0x0800
        if seat and (run in range(1400, 1404) or run in range(1460, 1464) or run in range(1520, 1524)):
            return 0x0400
        if run < 900 or seat:
            return 0
    k = (run + 600 * seat) % 1200
    if k in range(0, 4) or k in range(60, 64):
        return 0x0800
    d = (0x1000, 0x8000, 0, 0x2000, 0x4000, 0)[((run + 97 * seat) // (20 + 7 * seat)) % 6]
    fire = 0x0400 if ((run + 31 * seat) // 90) & 1 else 0
    return d | fire | (0x0100 if (run + 50 * seat) % 500 < 2 else 0)


def cb_local(run):
    v = cb_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def cb_bot(frame, seat=1):
    return cb_bits(frame, seat)


SFA_MENU = ((110, 0, 0x0800), (190, 0, 0x0800), (250, 0, 0x2000), (290, 0, 0x0800), (370, 1, 0x8000),
            (390, 0, 0x0400), (410, 1, 0x0400))
SFA_GO = 470
SFA_BACKUP = ((110, 0, 0x0800), (190, 0, 0x0800), (250, 0, 0x1000), (290, 0, 0x0800), (400, 0, 0x0400),
              (480, 0, 0x0400), (560, 0, 0x0400), (640, 0, 0x0400))
SFA_BUTTONS = (0x0400, 0x0100, 0x0200, 0x0040, 0x0020, 0x0010)
SFA_SCRIPT = SFA_MENU               # --sfa-backup: SFA_BACKUP


def sfa_bits(run, seat):
    """Street Fighter Alpha, both seats by run (2-byte pad), from the intro's first pass: seat 1 skips the intro and
    takes VERSUS MODE, both pick, seat 2 one to the right (SFA_MENU); from SFA_GO each fighter mostly walks at the other
    and presses a punch or kick every few runs, which also takes the screens between matches. SFA_BACKUP takes the
    BACKUP row and saves. Never Start in play (a pause)."""
    if SFA_SCRIPT is SFA_BACKUP:
        return next((v for at, who, v in SFA_BACKUP if who == seat and at <= run < at + 4), 0)
    if run < SFA_GO:
        return next((v for at, who, v in SFA_MENU if who == seat and at <= run < at + 4), 0)
    toward, away = (0x8000, 0x4000) if not seat else (0x4000, 0x8000)
    d = (toward, toward, 0x2000 | toward, toward, away, 0x1000 | toward, 0)[((run + 97 * seat) // (24 + 5 * seat)) % 7]
    b = SFA_BUTTONS[((run + 31 * seat) // 5) % 6] if (run + seat) % 4 < 2 else 0
    return d | b


def sfa_local(run):
    v = sfa_bits(run, 0)
    return [n for n, b in PAD_BITS.items() if v & b]


def sfa_bot(frame, seat=1):
    return sfa_bits(frame, seat)


SCRIPTS = {"dh": (dh_local, dh_bot), "dt": (dt_local, dt_bot), "wh": (wh_local, wh_bot), "rsg": (rsg_local, rsg_bot),
           "bats": (bats_local, bats_bot), "bgg": (bgg_local, bgg_bot), "gf": (gf_local, gf_bot),
           "ddp": (ddp_local, ddp_bot), "cb": (cb_local, cb_bot), "sfa": (sfa_local, sfa_bot)}
SCRIPTED_ONLY = {"gh": (gh_local, gh_bot)}     # only with --scripted: the game's other runs keep the default walk
# Die Hard's game state for an A/B: its data and objects, and the malloc heap. DH_NOISE is each console's own timing,
# zeroed before the hash: CD status, GFS's work area, the frame sync, SBL's raw pads, slave counters, the SCU DMA list.
DH_LOGIC = ((0x06094000, 0x060AB000), (0x060CB970, 0x060F8000))
DH_NOISE = ((0x0609D5D8, 0x0609D5E4), (0x0609E8A4, 0x0609FA44), (0x0609FA48, 0x0609FA4C), (0x0609FC20, 0x0609FC34),
            (0x0609FD48, 0x0609FD58), (0x0609FD64, 0x0609FD6C), (0x0609FD98, 0x0609FDAC))
# Death Tank: its data and bss and its low RAM heap. DT_NOISE is each console's own timing: the field counters, the
# vblank-in's colour cycle, SBL's PER work and buffers, the RTC, the stack, the slave's smoke bitmap (a copy of VDP2's),
# the VDP1 command list and gouraud table being built (their VRAM pointers, counts and staging).
DT_LOGIC = ((0x0602E000, 0x060E5AC8), (0x00200000, 0x00226000))
DT_NOISE = ((0x0602EDA4, 0x0602EDAC), (0x0602EDB4, 0x0602EDB8), (0x0603C52C, 0x0603C5C0), (0x0603DA0C, 0x0603DBA4),
            (0x0603E300, 0x0603E308), (0x0603E94C, 0x0603E950), (0x0603E970, 0x0603E974), (0x06058000, 0x0605AA30),
            (0x0605AA54, 0x0605AA58), (0x0605AC74, 0x06096C74), (0x06035908, 0x06035918), (0x06036118, 0x06038930))
# Winter Heat: the game's data and bss, the overlay region and the heap above it, low RAM, slRandom. WH_NOISE is each
# console's own timing: the sound channel tables the sequencer fills from the sound CPU's status and its count of
# busy retries, GFS's work area.
WH_LOGIC = ((0x06052000, 0x060C0000), (0x00200000, 0x00300000), (0x060FFF3C, 0x060FFF40))
WH_NOISE = ((0x06062C80, 0x06062CF8), (0x0606BAC8, 0x0606C900))
# Guardian Heroes: NOTES.md's replay values: the RNG state, the step count and the globals, low RAM.
GH_LOGIC = ((0x0601D6A0, 0x0601D6A4), (0x0601D6B8, 0x0601DFC0), (0x00200000, 0x00300000))
# Radiant Silvergun: 0BIOS and everything above it, low RAM, SGL's work. RSG_NOISE is each console's own timing: the
# vblank count and the main loop's copy of it, the play-time stamps (0BIOS 0x0600B402-), the stack, SGL's field work,
# the staged save (its own flag is per seat; dead after BACK_CHK's Read), the BIOS's BUP work (only the host writes),
# GFS's last CD status and position (0x06010014), SGL's SMPC command queue indices (its SMPC interrupt).
RSG_LOGIC = ((0x06003000, 0x06100000), (0x00200000, 0x00300000))
RSG_NOISE = ((0x06003C40, 0x06004000), (0x0601AE18, 0x0601AE1C), (0x0601AE40, 0x0601AE58), (0x0601D560, 0x0601D564), (0x0601D920, 0x0601D9A0), (0x060162F4, 0x06016300), (0x06018410, 0x06018414), (0x06076714, 0x0607693C), (0x0601CDD0, 0x0601CDD4), (0x0601D54C, 0x0601D550), (0x06041988, 0x0604198C),
             (0x06041994, 0x06041998), (0x060FE000, 0x060FFC00), (0x060FFC20, 0x060FFC24), (0x060FFC34, 0x060FFC38), (0x060FFCB0, 0x060FFCD0), (0x060C0000, 0x060FE000),
             (0x002FC000, 0x002FC778), (0x060B9000, 0x060C0000), (0x06042264, 0x0604226C), (0x060FFF90, 0x060FFFA0))
# Batsugun: the emulated arcade work RAM (below the GFS directory table at 0x060B7000) and the shell's variables.
# BATS_NOISE is each console's own timing: the SCU mask copy and DMA-end flags, the vblank wait's armed flag, CD-DA
# and sound state, the VDP1 mode copies.
BATS_LOGIC = ((0x060B0000, 0x060B7000), (0x06020B90, 0x06020E00))
BATS_NOISE = ((0x06020B9C, 0x06020BA8), (0x06020BC8, 0x06020BCC), (0x06020C68, 0x06020C84))
# Battle Garegga: the 68000 register file and arcade work RAM, the shell's variables (the random pool among them) and
# the save image. BGG_NOISE is each console's own timing: the SCU mask copy and DMA-end flags, the vblank wait's armed
# flag and spin count, GFS's work area, the CD-DA step's countdowns and the VDP1 mode copies.
BGG_LOGIC = ((0x060A7FE0, 0x060C0000), (0x0601A840, 0x0601AF10), (0x060C6000, 0x060C74D0))
BGG_NOISE = ((0x0601A844, 0x0601A850), (0x0601A878, 0x0601A87C), (0x0601A884, 0x0601A888), (0x060AF000, 0x060AF900),
             (0x0601A9D4, 0x0601A9F0))
# Guardian Force: both players and the options in 0.BIN's shared block, the kernel's data and bss (the generator, the
# pads, the frame count), the overlay and its bss. GF_NOISE is each console's own timing: the vblank count, dropped
# frames and the frame-ready flags, the character stream's ring state, the BGM request flags the sound loader clears.
# The heaps (low RAM, 0x060B8000-) are left out until the bench names their writers (the stream's ring is in one).
GF_LOGIC = ((0x06004000, 0x06004300), (0x06044000, 0x06064000), (0x06064000, 0x060B8000))
GF_NOISE = ((0x0604AEA8, 0x0604AEB8), (0x060498E8, 0x060498EC), (0x06058580, 0x060585A8), (0x0604ABB0, 0x0604ABC0))
# DoDonPachi: 01AAAAAA.BIN's game variables in its data (0x06015000-0x06019000) and its bss. DDP_NOISE is each
# console's own timing: GFS's work area (GFS_Init's r5 at 0x0601F5F6, 24 files).
DDP_LOGIC = ((0x06015000, 0x06019000), (0x060AAC10, 0x060C3D8C))
DDP_NOISE = ((0x060B9670, 0x060BB000),)
# Cotton Boomerang: A00.BIN's data and bss (the game block 0x0604E770 among them), the overlay and its bss. CB_NOISE is
# each console's own timing: the vblank's late-frame flag, the sound driver's tables, the CD and GFS libraries' state
# and work, the vblank and late-frame counts, the VDP2 scroll parameters the vblank computes when a frame runs late.
CB_LOGIC = ((0x06040000, 0x0604F750), (0x0605A000, 0x060C0000))
CB_NOISE = ((0x06043534, 0x06043536), (0x06044790, 0x06044C00), (0x06046E68, 0x06046EC4), (0x06046EF0, 0x06046EF8),
            (0x06047150, 0x06047170), (0x0604F600, 0x0604F750))
SFA_LOGIC = ((0x0600B880, 0x060567E0), (0x06058000, 0x06100000), (0x00200000, 0x00300000))
SFA_NOISE = ((0x060391E0, 0x060391F2), (0x060532C4, 0x060532C8), (0x06055E60, 0x06055E70), (0x060566A0, 0x06056700),
             (0x060567A0, 0x060567E0), (0x06066204, 0x06066206), (0x060B48D0, 0x060B4970))
LOGIC = {"dh": (DH_LOGIC, DH_NOISE), "dt": (DT_LOGIC, DT_NOISE), "wh": (WH_LOGIC, WH_NOISE), "gh": (GH_LOGIC, ()),
         "rsg": (RSG_LOGIC, RSG_NOISE), "bats": (BATS_LOGIC, BATS_NOISE), "bgg": (BGG_LOGIC, BGG_NOISE),
         "gf": (GF_LOGIC, GF_NOISE), "ddp": (DDP_LOGIC, DDP_NOISE),
         "cb": (CB_LOGIC, CB_NOISE), "sfa": (SFA_LOGIC, SFA_NOISE)}
HELD_FIX = {"rsg": rsg_lives}
PAD_BITS = {"right": 0x8000, "left": 0x4000, "down": 0x2000, "up": 0x1000, "start": 0x0800, "a": 0x0400,
            "c": 0x0200, "b": 0x0100, "r": 0x0080, "x": 0x0040, "y": 0x0020, "z": 0x0010, "l": 0x0008}


def dh_pad(buttons):
    """Beetle button names as a 2-byte pad (R L D U St A C B | R X Y Z L 0 0 0)."""
    v = 0
    for b in buttons:
        v |= PAD_BITS[b]
    return v


SAVE_ADDR = 0x06003A58
DIRS = ("right", "right", None, "left", "down", None, None, "up")


class Harness:
    def __init__(self, game, cue, out, delay, jitter=0.0, window=None, rare=False, seed=1, cache="full", seats=2,
                 bdir=None):
        from beetle import Saturn       # the kit's venv (PIL); the tests only call run()
        global MB, SAVE_ADDR
        self.g = GAMES[game]
        self.game = game
        MB, SAVE_ADDR = self.g.get("mb", 0x06002800), self.g.get("save", 0x06003A58)
        self.seats = seats
        self.s = Saturn(cue, out, pads=1, cache=cache)
        bdir = Path(bdir) if bdir else SWB / "patches" / self.g["dir"] / "build-harness"
        sym = dict((l.split()[2], int(l.split()[0], 16)) for l in (bdir / "hook.sym").read_text().splitlines()
                   if len(l.split()) == 3)
        self.hook = (bdir / "hook.bin").read_bytes()
        self.S = sym["_S"]
        self.fields = 0
        self.sub = 0.0                  # seconds into the field: the helper's pump wakes within it (pump)
        self.ring_max = 0               # the most bytes the rx ring held for the hook
        self.relay = sb.LsRelay(seats, delay, clock=lambda: 0.0, width=2)
        self.relay.consoles = {0}
        self.feed = sb.LsFeed(0, seats, delay, clock=lambda: self.fields * sb.LS_FIELD_S + self.sub, width=2)
        if window:
            self.feed.queue = self.feed.queue_v2 = window
        if rare:
            self.feed.want_every = lambda: False
        self.jitter, self.rng = jitter, random.Random(seed)
        self.tx = 0
        self.bot_next = 0
        self.local = None               # by run: seat 1's pad in place of the console's own (an A/B needs equal input)
        self.bot = SCRIPTS[game][1] if game in SCRIPTS else (lambda f, seat=1: 0x8000 if (f >> 7) & 1 else 0)
        if game == "gh":                # its lockstep starts at the intro movie: seat 2 skips it
            self.bot = lambda f, seat=1: 0x0800 if 100 <= f < 104 else 0x8000 if (f >> 7) & 1 else 0
        self.seeded = False
        self.armed = False
        self.taken = {}             # run -> the pad the hook took (its log)
        self.rebuilt = {}           # run -> the pad the helper rebuilt from the packets
        self.last_run = 0
        self.up = sb.LsUpParser(2)
        self.stall_run, self.wait_ends = None, 0     # wait_ends: a packet for the run just waited on, without STALL
        self.snap = None                # every run's work RAM hashed while the hook holds
        self.dump_at = set()            # runs whose whole work RAM is written beside the screenshots
        self.logic = None               # [logic_hash() at each held step], with --logic
        self.hold_at, self.held = set(), {}
        self.late_save = None           # a save the plain boot's BIOS first-read call would clear: kept until hook_boot
        self.mortal = False             # HELD_FIX's lives hold off: game over and continue

    def u32(self, a):
        return int.from_bytes(self.s.peek(a, 4), "big")

    def state(self):
        b = self.s.peek(self.S, 6)
        return dict(run=int.from_bytes(b[0:4], "big"), seats=b[4], armed=b[5])

    def seed(self, save=None):
        """Once the IP (with the hook) is in RAM and before the hook reads it: START's seed for two seats."""
        if self.seeded or self.s.peek(self.g["hook_base"], 16) != self.hook[:16]:
            return
        mb = self.g["mailbox"]
        self.s.poke(mb, (0x1234567).to_bytes(4, "big") + sb.ls_start_seed(self.seats, 2).to_bytes(4, "big"))
        if save:
            self.s.poke(SAVE_ADDR, save)
            self.late_save = save if self.g.get("late_save") else None
        self.s.poke(MB, bytes(0x152))
        if self.game == "wh":
            self.s.poke(MB + 0x1F0, bytes(4))     # hook.c: the phase test's late-step spin (rig/whphase.py)
        self.seeded = True

    def pump(self):
        st = self.state()
        if not self.armed:              # Megamix's S is IP code until hook_boot zeroes it
            if not (self.seeded and st["armed"] == 1 and st["seats"] == self.seats and
                    (self.g.get("late_arm") or not self.u32(self.g["mailbox"] + 4))):
                return st
        self.armed = True
        log = self.s.peek(MB + 0xD0, 128)
        for r in range(max(self.last_run, st["run"] - 63), st["run"] + 1):     # the log holds 64 runs
            k = (r & 63) * 2
            self.taken[r] = int.from_bytes(log[k:k + 2], "big")
        self.last_run = max(self.last_run, st["run"] - 1)
        head = self.s.peek(MB + 2, 1)[0]
        data = b""
        while self.tx != head:
            data += self.s.peek(MB + 0x90 + self.tx, 1)
            self.tx = (self.tx + 1) & 0x3F
        for fr8, _, info, _ in self.up.feed(data):
            if info & sb.LS_STALL:
                self.stall_run = fr8
            elif fr8 == self.stall_run:
                self.wait_ends += 1
                self.stall_run = None
        for frame, pad in self.feed.feed(data):
            self.rebuilt[frame - self.feed.delay] = pad
            self.relay.put(0, frame, self.local(frame - self.feed.delay) if self.local and pad != 0xFFFF else pad)
            while self.bot_next <= frame:
                for seat in range(1, self.seats):
                    self.relay.put(seat, self.bot_next, self.bot(self.bot_next) if seat == 1 and self.seats == 2
                                   else self.bot(self.bot_next, seat))
                self.bot_next += 1
        for f in self.relay.emit():
            self.feed.add(f, self.relay.bundles[f])
        if self.jitter and self.rng.random() < self.jitter:
            return st
        f = self.feed
        self.send(f.out())
        # the helper's pump also wakes within the field when its FIFO window frees (next_due, wake_in): those bytes
        # are in the ring before the field runs
        while f.v2 and f.sent < f.have:
            w = f.wake_in(f.clock())
            if self.sub + w >= sb.LS_FIELD_S:
                break
            self.sub += w
            self.send(f.out())
        self.sub = 0.0
        return st

    def send(self, out):
        rh, rt = self.s.peek(MB, 2)
        room = (rt - rh - 1) & 0x7F
        assert len(out) <= room, "rx ring full"
        for b in out:
            self.s.poke(MB + 0x10 + rh, bytes([b]))
            rh = (rh + 1) & 0x7F
        self.s.poke(MB, bytes([rh]))
        self.ring_max = max(self.ring_max, (rh - rt) & 0x7F)

    def logic_hash(self):
        """The game's state at a held step: its LOGIC ranges of work RAM, its NOISE bytes zeroed."""
        import hashlib
        ram = C_ram(self.s)
        h = hashlib.blake2b(digest_size=8)
        logic, noise = LOGIC[self.game]
        for lo, hi in logic:
            base = 0x100000 - 0x06000000 if lo >= 0x06000000 else -0x00200000
            b = bytearray(ram[lo + base:hi + base])
            for nlo, nhi in noise:
                if nlo < hi and nhi > lo:
                    b[max(nlo, lo) - lo:min(nhi, hi) - lo] = bytes(min(nhi, hi) - max(nlo, lo))
            h.update(b)
        return h.hexdigest()

    def snapshot(self):
        """HARNESS hooks that hold each step (MB+0x150) until released: hash work RAM in 4 KB pieces, per run."""
        import hashlib
        if not self.armed or self.s.peek(MB + 0x151, 1) != b"\x01":
            if self.armed and self.snap:
                self.s.poke(MB + 0x151, b"\x01")
            return
        if self.s.peek(MB + 0x150, 1) != b"\x01":
            return
        run = self.state()["run"]
        if self.logic is not None:
            self.logic.append(self.logic_hash())
            self.logic_at.append(run)
            if self.game in HELD_FIX and not self.mortal:
                HELD_FIX[self.game](self)
            if self.snap is True:
                if run in self.dump_at:
                    (self.s.out / ("ram%06d.bin" % run)).write_bytes(C_ram(self.s))
                self.s.poke(MB + 0x150, b"\x00")
                return
        ram = C_ram(self.s)
        out = bytearray(run.to_bytes(4, "big"))
        for k in range(0, len(ram), 0x1000):
            out += hashlib.blake2b(ram[k:k + 0x1000], digest_size=4).digest()
        self.snap.write(out)
        if run in self.dump_at:
            (self.s.out / ("ram%06d.bin" % run)).write_bytes(ram)
        self.s.poke(MB + 0x150, b"\x00")

    def hold_once(self):
        """--hold-at: hold the hook at those runs only (an unheld session otherwise) and hash the game's state there."""
        if not self.armed or not self.hold_at:
            return
        run = self.state()["run"]
        if self.s.peek(MB + 0x150, 1) == b"\x01":
            self.held[run] = self.logic_hash()
            self.s.poke(MB + 0x151, b"\x00")
            self.s.poke(MB + 0x150, b"\x00")
        elif run in self.hold_at and run not in self.held:
            self.s.poke(MB + 0x151, b"\x01")

    def field(self, pads=None, save=None):
        if not self.seeded:
            self.seed(save)
        elif self.late_save:            # hook_boot takes the mailbox's seed: the switchboard's save is in place by then
            if self.u32(self.g["mailbox"]):
                self.s.poke(SAVE_ADDR, self.late_save)
            else:
                self.late_save = None
        self.hold_once()
        if self.snap:
            self.snapshot()
        st = self.pump()
        self.s.run(1, pads)
        self.fields += 1
        return st


def C_ram(s):
    """Work RAM low then high, as the emulator holds them (byte-swapped pairs: equal either way)."""
    import ctypes
    return ctypes.string_at(s.ram, 0x200000)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", choices=sorted(GAMES))
    ap.add_argument("cue")
    ap.add_argument("out")
    ap.add_argument("--delay", type=int, default=6)
    ap.add_argument("--runs", type=int, default=3000)
    ap.add_argument("--jitter", type=float, default=0.0)
    ap.add_argument("--window", type=int)
    ap.add_argument("--rare", action="store_true")
    ap.add_argument("--save", help="a shared save image (SAV1 header + BupDir + data) for the hook's save address")
    ap.add_argument("--bup", help="this console's internal backup RAM (32 KB) at power on; OUT/bup-after.bin at the end")
    ap.add_argument("--offline", type=int, help="no session: the disc boots as with no modem, for this many fields")
    ap.add_argument("--peek", action="append", default=[], help="ADDR:N, printed at the end")
    ap.add_argument("--shots", type=int, default=0, help="a screenshot every N runs")
    ap.add_argument("--snap", help="write every run's work RAM hashes here (HARNESS hooks that hold, e.g. dh)")
    ap.add_argument("--logic", action="store_true", help="each held step's DH_LOGIC hash, in the summary")
    ap.add_argument("--dump-at", type=int, action="append", default=[], help="with --snap or --logic: work RAM at this run")
    ap.add_argument("--scripted", action="store_true", help="seat 1 plays the script by run, not the console's pad")
    ap.add_argument("--idle", action="store_true", help="no seat presses anything (not even a game's script)")
    ap.add_argument("--boot-every", type=int, default=120, help="fields between boot presses (each console's own boot)")
    ap.add_argument("--seed", type=int, default=1, help="the jitter's random seed")
    ap.add_argument("--stuck", type=int, default=3600, help="stop (stuck.png, stuck.bin) after this many fields with no "
                    "step; 0: never")
    ap.add_argument("--cache", default="full", help="Beetle's CPU cache emulation (full, data_only, fast): CPU timing")
    ap.add_argument("--reset-at", type=int, help="at this run the helper sends LS_RESET: the console must boot again")
    ap.add_argument("--seats", type=int, default=2, help="the session's seats (Death Tank: 2-7)")
    ap.add_argument("--abcs-at", type=int, help="seat 2 holds START A C B for 240 frames from this one (a soft reset)")
    ap.add_argument("--abcs-pad", type=lambda v: int(v, 16), default=0x0F00, help="... or this pad (hex) instead")
    ap.add_argument("--local-abcs-at", type=int, help="seat 1 (this console) holds START A B C for 30 runs from this run")
    ap.add_argument("--trap", action="store_true", help="with --abcs-at: SYS_EXECDMP becomes a stub that stores PR at "
                    "0x06002A10 and spins (which call sends the console to the BIOS)")
    ap.add_argument("--rsg-arcade", action="store_true", help="Radiant Silvergun's script plays ARCADE mode")
    ap.add_argument("--rsg-attract", help="SKIP,SYNC,END: Radiant Silvergun's script first idles into the attract "
                    "movie; seat 2 (a console) skips it at SKIP and is SYNC from SYNC to END")
    ap.add_argument("--rsg-stage", type=int, help="... or Saturn mode from Stage Select after this many RIGHTs")
    ap.add_argument("--sfa-backup", action="store_true", help="Street Fighter Alpha's script takes the mode select's "
                    "BACKUP row and saves (SFA_BACKUP), not VERSUS MODE")
    ap.add_argument("--mortal", action="store_true", help="no HELD_FIX (Radiant Silvergun's lives hold): a game over")
    ap.add_argument("--hold-at", type=int, action="append", default=[], help="hash the game's state held at this run "
                    "only (HARNESS hooks that hold), in the summary's held")
    a = ap.parse_args()
    h = Harness(a.game, a.cue, a.out, a.delay, a.jitter, a.window, a.rare, a.seed, a.cache, a.seats)
    if a.abcs_at is not None:
        bot = h.bot
        h.bot = lambda f, seat=1: a.abcs_pad if seat == 1 and a.abcs_at <= f < a.abcs_at + 240 else bot(f, seat)
    if a.scripted:
        local, bot = {**SCRIPTS, **SCRIPTED_ONLY}[a.game]
        h.local = lambda r: dh_pad(local(r))
        if a.game in SCRIPTED_ONLY:
            h.bot = bot
    if a.idle:
        h.bot = lambda f, seat=1: 0
    h.dump_at = set(a.dump_at)
    if a.snap:
        h.snap = open(a.snap, "wb")
    h.hold_at = set(a.hold_at)
    h.mortal = a.mortal
    global RSG_MENU, SFA_SCRIPT
    SFA_SCRIPT = SFA_BACKUP if a.sfa_backup else SFA_MENU
    RSG_MENU = RSG_ARC_MENU if a.rsg_arcade else rsg_stage_menu(a.rsg_stage) if a.rsg_stage else None
    global RSG_ATTRACT
    if a.rsg_attract:
        RSG_ATTRACT = tuple(int(x) for x in a.rsg_attract.split(","))
        h.relay.consoles = {0, 1}
        LOGIC["rsg"] = (RSG_LOGIC, RSG_NOISE + RSG_MOVIE_NOISE)
    if a.logic:
        h.logic, h.logic_at = [], []
        h.snap = h.snap or True
    save = Path(a.save).read_bytes() if a.save else None
    if a.bup:
        h.s.set_bup(Path(a.bup).read_bytes())
    if a.offline:
        for k in range(a.offline):
            h.s.run(1, {0: ["start"]} if k % 240 < 4 else None)
        (Path(a.out) / "bup-after.bin").write_bytes(h.s.bup())
        print(json.dumps(dict(("peek_" + p.split(":")[0].lower(), h.s.peek(int(p.split(":")[0], 16),
                                                                         int(p.split(":")[1])).hex()) for p in a.peek)))
        return
    k = 0
    while not h.armed:                          # each console's own boot: GH's save prompt (A) and movie (Start)
        boot = h.g["boot"]
        btn = boot[(k // a.boot_every) % len(boot)] if boot and a.boot_every and k % a.boot_every < 4 else None
        h.field({0: [btn]} if btn else None, save)
        k += 1
        if k > 20000:
            raise SystemExit("never armed")
    armed_at = h.fields
    shot_at = None
    print("armed at field %d" % armed_at, flush=True)
    while h.state()["run"] < (a.reset_at or a.runs):
        st = h.state()
        if a.trap and st["run"] >= a.abcs_at - 20 and not getattr(h, "trapped", False):
            h.s.poke(0x06002A00, bytes.fromhex("012ad0022012affe00090009") + (0x06002A10).to_bytes(4, "big") + bytes(4))
            h.s.poke(0x0600026C, (0x06002A00).to_bytes(4, "big"))
            h.trapped = True
        watch = a.abcs_at if a.abcs_at is not None else a.local_abcs_at
        if watch is not None and not 0 <= st["run"] - h.last_run < 1000:     # S was reset or reloaded
            print("the run went from %d to %d: the console restarted" % (h.last_run, st["run"]), flush=True)
            h.s.shot("restarted.png")
            break
        if a.idle:
            h.field(None)
        elif a.game in SCRIPTS:
            btn = SCRIPTS[a.game][0](st["run"])
            h.field({0: btn} if btn else None)
        elif a.local_abcs_at is not None and a.local_abcs_at <= st["run"] < a.local_abcs_at + 30:
            h.field({0: ["start", "a", "b", "c"]})
        else:
            d = DIRS[(st["run"] // 16) % len(DIRS)] if st["run"] % 400 < 300 else None     # then 100 runs idle
            h.field({0: [d]} if d else None)
        if a.shots and st["run"] and st["run"] % a.shots == 0 and st["run"] != shot_at:
            shot_at = st["run"]
            h.s.shot("run%06d.png" % st["run"])
        if h.fields - armed_at > a.runs * 8:
            break
        if st["run"] != getattr(h, "step_run", None):
            h.step_run, h.step_at = st["run"], h.fields
        elif a.stuck and h.fields - h.step_at > a.stuck:      # the game stopped stepping (a hang or a wait loop)
            print("stuck: no step for %d fields from run %d" % (a.stuck, st["run"]), flush=True)
            h.s.shot("stuck.png")
            (h.s.out / "stuck.bin").write_bytes(C_ram(h.s))
            break
        if watch is not None and st["run"] > watch:              # the held pad stopped the steps: say so, stop
            if st["run"] != getattr(h, "last_seen", None):
                h.last_seen, h.seen_at = st["run"], h.fields
            elif h.fields - h.seen_at > 600:
                print("no step for 600 fields from run %d" % st["run"], flush=True)
                break
    reset = None
    if a.reset_at:
        at = h.state()["run"]
        rh = h.s.peek(MB, 1)[0]
        for b in sb.ls_reset():
            h.s.poke(MB + 0x10 + rh, bytes([b]))
            rh = (rh + 1) & 0x7F
        h.s.poke(MB, bytes([rh]))
        h.s.shot("before_reset.png")
        for k in range(1200):           # the hook's run count starts again only if the console booted again
            h.s.run(1, None)
            if h.state()["run"] < at // 2:
                reset = dict(at_run=at, fields=k + 1)
                break
        h.s.run(240, None)
        h.s.shot("after_reset.png")
        print(json.dumps(dict(reset=reset)), flush=True)
        return
    st = h.state()
    h.s.shot("end.png")
    (Path(a.out) / "bup-after.bin").write_bytes(h.s.bup())
    runs = [r for r in sorted(h.rebuilt) if r in h.taken and r < st["run"] - 2]
    bad = [r for r in runs if h.rebuilt[r] != h.taken[r]]
    f = h.feed
    out = dict(st, fields=h.fields - armed_at, packets=f.packets, up_bad=f.parser.bad, v2=f.v2, v3=f.v3,
               every=f.every, spare=f.spare(), rtt=f.rtt, waits=f.waits, queue=f.queue, aux=f.aux, naks=f.naks,
               bundles=f.have, wait_ends=h.wait_ends, pads_checked=len(runs), pad_bad=len(bad), first_bad=bad[:3],
               changed=sum(1 for r in runs if r and h.taken.get(r - 1) is not None and h.taken[r] != h.taken[r - 1]),
               leaving=getattr(f, "leaving", None), ring_max=h.ring_max)
    if h.logic is not None:
        out.update(logic=h.logic, logic_at=h.logic_at, logic_runs=len(h.logic))
    if h.held:
        out.update(held=dict((str(k), v) for k, v in sorted(h.held.items())))
    for p in a.peek:
        ad, n = p.split(":")
        out["peek_" + ad.lower()] = h.s.peek(int(ad, 16), int(n)).hex()
    print(json.dumps(out), flush=True)


def sav1(save, own=False):
    """The session's save as the switchboard leaves it (xos_launch.c): SAV1, data length, own, then the BupDir and data
    (save: b"" for a host with none)."""
    return b"SAV1" + struct.pack(">HH", max(len(save) - 36, 0), int(own)) + save


def bup_image(files):
    """A formatted 32 KB internal backup RAM holding files [(BupDir + data)], laid out as the BIOS keeps them
    (bupraw.c): a first block with the BupDir and a block list, the data running on through the listed blocks."""
    img = bytearray(b"BackUpRam Format" * 4 + bytes(32768 - 64))
    nxt = 2
    for f in files:
        d, data = f[:36], f[36:]
        n = 1
        while 30 + 60 * (n - 1) < 2 * (n - 1) + 2 + len(data):
            n += 1
        blocks = list(range(nxt, nxt + n))
        nxt += n
        stream = b"".join(struct.pack(">H", b) for b in blocks[1:]) + b"\0\0" + data
        a = blocks[0] * 64
        img[a:a + 34] = b"\x80\0\0\0" + d[:11] + d[23:24] + d[12:22] + d[24:32]
        img[a + 34:a + 64] = stream[:30].ljust(30, b"\0")
        for k, b in enumerate(blocks[1:]):
            img[b * 64 + 4:b * 64 + 64] = stream[30 + 60 * k:90 + 60 * k].ljust(60, b"\0")
    return bytes(img)


def bup_file(img, name):
    """The data of file name in a 32 KB internal backup RAM image (bup_image's layout, which the BIOS writes), or None."""
    for b in range(2, 512):
        a = b * 64
        if not img[a] & 0x80 or img[a + 4:a + 15].rstrip(b"\0") != name:
            continue
        size = struct.unpack(">I", img[a + 30:a + 34])[0]
        stream, blocks, used, i = bytearray(img[a + 34:a + 64]), [], 0, 0
        while True:
            while len(stream) < i + (size if blocks and not blocks[-1] else 2):
                if used >= len(blocks) or not 2 <= blocks[used] < 512:
                    return None
                stream += img[blocks[used] * 64 + 4:blocks[used] * 64 + 64]
                used += 1
            if blocks and not blocks[-1]:
                return bytes(stream[i:i + size])
            blocks.append(stream[i] << 8 | stream[i + 1])
            i += 2
    return None


def plain_disc(game, cue, out):
    """A --plain disc of the stock image with the HARNESS=1 hook (build-harness/), for this harness."""
    import subprocess
    g = GAMES[game]
    mk = SWB / "patches" / g["dir"] / g.get("mk", "mkgh.py" if game == "gh" else "mkfm.py")
    subprocess.run(["/usr/bin/python3", "-I", str(mk), cue, out, "--name", "LSH", "--plain",
                    "--hook", str(SWB / "patches" / g["dir"] / "build-harness" / "hook.bin")],
                   check=True, stdout=subprocess.DEVNULL)
    return str(Path(out) / "LSH.cue")


def run(game, cue, *extra, out=None):
    """One harness process (its own Beetle): the summary dict (OUT: its screenshots and bup-after.bin)."""
    import subprocess
    import tempfile
    sys.path.insert(0, str(HERE))
    from kit import kit
    out = out or tempfile.mkdtemp(prefix="lsh-%s-" % game)
    r = subprocess.run([str(kit() / ".venv" / "bin" / "python"), str(HERE / "lsharness.py"), game, cue, out] +
                       [str(x) for x in extra], capture_output=True, text=True, timeout=3600)
    last = [l for l in r.stdout.splitlines() if l.startswith("{")]
    if not last:
        raise AssertionError("harness failed: %s" % (r.stdout[-2000:] + r.stderr[-2000:]))
    return json.loads(last[-1])


if __name__ == "__main__":
    main()
