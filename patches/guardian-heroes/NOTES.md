# Guardian Heroes (USA): six players from the offline multitap read

Disc: Guardian Heroes (USA) MK-81035 V1.002 (19960328), NAS `roms/sega/saturn/Guardian Heroes/` (Track 01 data, 23
CD-DA tracks). No XBAND files. Step 1 only: one console, no network.

## Build and run

```sh
./build.sh                                                     # build/hook.bin (lobby-saturn-build image)
/usr/bin/python3 -I mkgh.py "SRC.cue" OUT                      # OUT/GH6.cue: hook in the IP tail, untouched audio
$RIG/.venv/bin/python rig.py versus OUT/GH6.cue SHOTS          # 6-player versus, pads 2-6 scripted bots
$RIG/.venv/bin/python rig.py story  OUT/GH6.cue SHOTS          # story co-op, a bot as 2P
$RIG/.venv/bin/python rig.py record OUT/GH6.cue A              # versus from a step-indexed schedule
$RIG/.venv/bin/python rig.py replay OUT/GH6.cue B --sched A/sched.json [--shift N --cache data --interleave 8 --seed HEX]
$RIG/.venv/bin/python rig.py compare A B
```

`rig.py` uses `../bomberman/beetle.py` (in-process Beetle, no modem); `mkgh.py` reuses mkdisc/mkbomb helpers.

## What the patch does

- Hook code goes in the IP's unused tail: the BIOS loads the IP's 0x2000 bytes at 0x06002000 and the game's own
  data ends at 0x060032FC. Code + bss 0x06003400-0x0600375D (760 + 101 bytes), the test schedule 0x06003800-0x06004000.
  The game never wrote 0x06003300-0x060033FF or the hook from cold boot through versus and story.
- Four 0KRNL.BIN literals (0KRNL loads at 0x06004000, md5 ca391411...):
  - 0x06007374 (SBL per-get 0x060155C2, called from the vblank-out pad read 0x060072F4): real pad in slot 1,
    slots 2-6 from the hook, reported as one six-player tap on port 1 (`10 06 F0 00`).
  - 0x060043B4 (the pad step 0x0600731A, called from the gameplay vblank-in handler 0x060042DA): counts steps and
    refills the records just before the game's step reads them. This is the lockstep point.
  - 0x06004110 (srand 0x06012330 at boot, 0x06004094): stores the RTC seed for reference and seeds with
    `game_seed` instead (0x47480001; step 2 takes it from the session).
  - 0x0600447C (file load 0x06009124 in the overlay dispatcher 0x0600443C): after DEMO.BIN (the intro movie) the
    overlay area 0x06060000-0x060F8000 is zeroed before the next overlay loads.
- `bot_mode`: 0 idle pads, 1 scripted bots, 2 pads poked by the rig (`bot_pad`), 3 every slot (1 included) from the
  step-indexed schedule; outside the pad step slot 1 is still the real pad, which is what the movie skip reads.

## Game facts (stock disc)

- Pads: SBL PER, init 0x060072B6 (12 slots). Raw records at `*0x0602BE3C`, port bytes at `*0x0602BE40`, physical
  slots 0x0602BE44 (12 x 4), logical players 0x0602BED4 (6 x 8: flags, slot, data, press edge, change); player cap
  0x0602BF34 = 6 (set by 0x06007224(6) at boot). Record data bytes: `[R L D U St A C B][R X Y Z L ...]`, active low.
- Buttons through per-player key config 0x0601DB2C (8 bytes each, identity by default): A B C X Y Z L R are all
  actions. A pad needs 13 bits (4 directions, Start, 8 buttons): two bytes, not one.
- Vblank handlers (two sets): loads use 0x060041A6/0x060041E4 (count, pad read only; no steps), play uses
  0x060042DA/0x0600432E. In play, vblank-in runs the pad step only when the main loop is waiting (bit 1 of
  0x0601D6B4); otherwise it sets bit 7 and the frame is a drop. Logic is one step per completed main-loop frame: the
  game slows down rather than skipping logic.
- Overlays load at 0x06060000 (TITLE, VSTART, VS, GAME, TVS, ...). CHR.BIN data sits at 0x060F8000.
- RNG: 0x06012336, `x = 5x + 0x3573`, state 0x0601D6A0. Seeded once at boot from the SMPC RTC
  (`day<<24 | hour<<16 | day<<8 | second`, e.g. 21122144), not called in menus, called during battles.
- 0x0601D6B8 counts every vblank-in (both handler sets, drops included); reset by the game at match start. Readers:
  HUD blinks (`&24`, `&28`, `&32`) in VS/GAME/TVS and a timed transition in VS at 0x06062754 (advances when >= 48).

## Modes and menus

- Versus: 6 rows; each pad joins with its own Start (row shows 1P-6P) and edits its own character/level/team; Start
  again = ready; "Are you sure?" and the stage select accept A from any joined pad. Six players fight in one arena.
- Story: 2P joins at Player Select with Start and picks its own character; C from either pad advances dialogue.
- Title "press start": any pad. Title menu cursor: pad 1 (pad 2 Down did not move it). Boot save-device prompt: pad 1.
- Intro movie (DEMO.BIN playing OPEN.CPK): skippable with the real pad outside the pad step.
- Beetle's default cart is backup RAM, so a save-device prompt appears at boot (~frame 900).

## Measured (Beetle, 2026-11-21)

| What | Result |
|---|---|
| versus setup | rows 1P-6P after five bot Starts; battle with six fighters, bots move and attack |
| story | bot joins as 2P (Ginjirou), fights beside 1P through stage 1 |
| steps / frames, 6-player versus | 1800 / 1800 (no drops) |
| steps / frames, story co-op stage 1 | 1723 / 1800, longest gap 1 frame |
| versus load (stage pick to READY) | about 570 frames with no step |
| RTC seed, two stock boots 8 s apart | 21122144 vs 21122152 |

Determinism (all pads from one step schedule, checkpoints at steps 863 / 2309 / 2609 / 2909; referents: the hook's
step count, RAM dumps and Beetle screenshots of each run):

| Run vs record | Screens | RAM differing |
|---|---|---|
| same, other RTC | identical | hook's rtc_seed, SMPC status 0x060474A5 |
| movie skip +37 / +400 frames | identical | + BIOS stack 0x06001C00-0x06001FFF, PER buffers 0x0604741A-0x060474FE |
| cache data + SH-2 interleave 8 + skip +37 | identical | same classes; low RAM identical |
| seed + 1 (proves the test can fail) | 617 px by step 2909 | 4439 bytes |
| before the overlay clear, skip +37 | identical | 18716 stale bytes 0x060DED5A-0x060EB337, and two VS objects at 0x06039660/0x06039760 copied stale words in battle (`a904c5eb` vs `ad27bdaa`) |

## Open (step 2 and later)

- The vblank count 0x0601D6B8 includes drops; a console that drops differently could pass the VS transition at
  0x06062754 on another step. Candidate: count it per step in play.
- Saves differ per console (key config 0x0601DB2C, options, unlocks): key config is applied inside the pad step, so
  consoles must agree on it (or exchange mapped bits).
- Slave SH-2 cache: the overlay clear writes through the master only.
- The XBAND side (LOADER, XBAND.BIN, room for the network hook) still has to be added to this disc, as the Die Hard
  patch did; the switchboard's IP copy must carry the full 0x2000 bytes so the hook comes with it.
- Load duration is not varied by Beetle; loads run no steps, but this needs checking on hardware.
- Not run: MiSTer, real Saturn, network.
