# The Legend of Oasis (USA): the game's own two-player mode, online

Disc: Legend of Oasis, The (USA) MK-81302 V1.002 (Redump, Track 01 81,986,016 bytes, md5
eb0ba70a984d74fceec62f35b26e999d, one audio track: the CD-player warning). 0TH2.BIN (the first read, 535,552 bytes at
0x06004000) md5 f66eed9285d076cc3828bd8c35085510; TH2.LOW (149,504 bytes, loaded at 0x002DA000) md5
a22cec4fc309d67d6c5fbea2a7874e72. Display name "The Legend of Oasis (Aether)", disc SBOASIS, title THE LEGEND OF OASIS,
two lockstep seats, 2-byte pads. Not in games.json or Aether's feed yet (mkonline.py `retail=False`).

Verdict: built; host tests and the offline boot only. No session has run (no rig, no MiSTer, no Saturn).

## The mode

The game has a hidden co-op: in play, Z opens the menu and L+X there spawns a second Leon driven by pad 2; L+X again
removes him (community-documented; the check is TH2.LOW 0x002E3474: P1 holds exactly L+X with one of them new). Online
seat 1 is P1 (Leon, the host) and seat 2 the clone. The clone is permanent: the toggle is blocked (0x002E347C `bf` ->
`bra`, online only) and the hook spawns him (0x06009BAC, the toggle's own call) whenever his slot (0x06088E44) is
empty in play: at a committed field frame (mode 0x0609653F = 2) with P1 in play (0x06088D30 > 0) and HP above 0. The
toggle itself tests only the slot (0x002E3484). Neither 0x06088B11 (0 in all 292 offline Mednafen states, the clone
present in 228) nor 0x060917D5 (left at 2 after a removal until the next spawn clears it) is a term: the first build
tested both and never spawned him (loopback, 230 s). Measured in Mednafen before the build: one HP bar for both (the clone's 0x06088EB6 is a copy of P1's
0x06088DA2), a Game Over removes the clone and soft-resets to the title, only P1 talks, saves and opens menus, the
camera follows P1, a save never holds the clone.

## Build

```sh
SB_BUILD_IMAGE=switchboard-build:latest ./build.sh                    # build/hook.bin
/usr/bin/python3 -m unittest -v test_oasis && /usr/bin/python3 prove_fail.py     # host cc
OASIS_CUE="SRC.cue" OASIS_DISC="OUT/AetherOnlineGames/SBOASIS/SBOASIS.cue" /usr/bin/python3 -m unittest -v test_oasis
/usr/bin/python3 -I mkoasis.py "SRC.cue" OUT --name SBOASIS --lib DIR   # Sega's H2H layout + hook, untouched audio
/usr/bin/python3 -I ../../mkdisc.py OUT/SBOASIS.cue SB --dial '#199#' --wait '#099#' --mailbox 06003FFC \
    --save OASIS2ONSV0:002FF000:2B8 --zero-unread
```

mkonline.py SBOASIS does the last two (the title comes from GAMEINFO.BIN until the merge adds TITLES).
`mkoasis.py --plain` keeps the stock boot and layout with OASIP.BIN as the system IP (IP size 0x2000): an offline
probe disc.

## The disc

Root: `0` (LOADER.BIN, the BIOS's first read), OASIS/, the 35 retail files in their stock order, then FLD_KNL.BIN,
OASINFO/, OASIP.BIN, XBAND/, XBMAP.BIN. The game's GFS reads the root (no reader of the BIOS boot directory
0x06000CCC in 0TH2) into a table of 40 records (GFS_Init at 0x0600A0E4, `mov #40` at 0x0600A102), so its files sit
in records 4-38; it opens every file by name ("TH2.LOW" at 0x06081C3C). OASIS/ is the retail root's own sector with
the same records (0TH2.BIN first, for FLD_KNL). CDDA1 names the audio track and moves with Track 01's new length
(36116). The last two retail sectors (the run-out before the audio track) give way to the new files. The boot IP
boots every region (JTUBKAEL, as mkker4.py's).

## The hook

OASIP.BIN tail 0x06003000- (4060 of 4088 bytes), bss 0x060023E8- (216 of 280), the shared save 0x06002100-0x060023E3,
the mailbox 0x06003FF8. .text2 (the movie's steps and the BUP routing, 528 bytes) runs at 0x06002500, in the IP's dead
security code: mkoasis.py appends it to 0TH2.BIN (0x82C00 bytes; its last sector has 1 KB spare) and hook_boot copies
it there, then zeroes the copy's source above 0TH2.BIN. hook.bin md5 1146601f56eb48c1cec4ca9725a59b24, match id **E4225CD8**
(pinned by mkonline.py) and, with a switchboard.bin built on main 6008eb4 (a34aa92e65feba659ee35080c252084a), Track 01
md5 47bcd64db85395f4a1f86944240f5541. Both md5s move with any hook or switchboard build.


- **Boot** (IP+0xEE8, the AIP's jmp to 0TH2.BIN): zeroes its bss, takes START's seed and the session seed. In a session
  it moves the host's save from the stage 0x002FF000 into the IP's dead security code 0x06002100 (no save block: an
  empty one, so no console reads its own), zeroes HWRAM 0x06086C00-0x06100000 and all of LWRAM (but the 1 KB under
  the stack), arms the line, patches 0TH2.BIN's poll loops and sets the TRAPA #0x30 vector (VBR+0xC0, the BIOS's
  default handler in every state measured).
- **Steps.** In a session the records P1 0x06096A48 / P2 0x06096A52 change only at a step, written by the game's own
  pad step 0x06004CF8 from a table the hook fills (seat k = entry k, active-low SMPC bytes, A+B+C+Start never all
  four), so presses, histories and hold counts are the game's. Two kinds of step:
  - at the vblank-in that commits a finished frame (the frame flag 0x0609653C > 0): every frame loop that uses the
    flag (the field, the title, the TH2.LOW menus) is parked in its wait then. The clone's spawn happens here;
  - in the main context, at the poll loops that wait without the flag: TRAPA in place of the loop's load, online only
    (oasis_logic.h `os_low`, `os_krnl`). A spin on a record (14 in TH2.LOW, 10 in 0TH2.BIN) and a vblank-counter wait
    (4 + 4) each step once after the next vblank, then do the load. Among them the Z menu (0x002E33A4): its entry spin
    0x002E33C6, its frame wait 0x002E3532, its exit spin 0x002E3562. Five of the spins call the text/sprite routine
    0x06014D28 (which never finishes a frame) in the loop: the script's page wait 0x06006DDA (every text page, 7
    callers in the event script; its entry spin 0x06006E12, its exit test 0x06006EAE) and TH2.LOW's box 0x002E4312
    (the save screen's, 0x002E448E, 0x002E44C2, 0x002E44D2). The Start status menu 0x002E23BE never sets the frame
    flag (its loop 0x002E243A-0x002E2766 is paced only by the countdown 0x06096534, mostly 0) and leaves only on P1's
    new presses: its exit test 0x002E2760 steps (the rig's run-990 stop). The two disc-error screens (0x002E21E2,
    0x002E231C) return to Aether. Loops that also use the frame flag keep their stock vblank wait (no second step).
  The vblank-out reads only this console's pad (the first connected entry), presses kept to the next step.
- **RNG**: srand's literal (0x06004374) points at hook_srand, which seeds the session's seed on every console (the
  game's 0x12345678 offline) and re-applies TH2.LOW's patches: it runs right after each TH2.LOW load (the boot and the
  soft reset after a Game Over).
- **Saves** (patches/common/lssave.h): TH2.LOW's names become OASIS2ONSV0-2 and OASIS2ONSYS; its 7 BUP table words and
  its BUP_Init word point at the hook. In a session the game sees one internal device: OASIS2ONSV0 (slot 0) is the
  host's shared save (every console loads it, only the host's backup RAM takes the writes); slots 1-2 and the config
  are never found and their writes are dropped, but the host's own backup RAM takes a config write. Offline: the
  BIOS's own calls, the online names.
- **The attract movie** (the story's opening; CD-timed, callback 0x002EA0E8 while it plays, no frame flag): each
  vblank-in while the callback is set takes at most one run, only once its bundle is in (never a wait); a run whose
  bundle has Start on either seat sets the skip flag 0x002FDF24 on every console at that run (the game's own test is
  P1's Start). The next step first steps on with LS_PAD_SYNC until a bundle where every seat is SYNC, so every
  console leaves the movie at one run; movie and wait runs never reach the records.
- **Leave**: A+B+C+Start held two fields on this console's pad (read in every vblank-out, movie and loads' fields
  included) leaves at once through lsnet's ls_sysres (Aether's guard; none: the console stops on orange); one field
  of it at a step is lsnet's LEAD 0x80 as before. A lost call resets (LS_DROP_RESETS), back to Aether the same way.
- **Offline** (no START seed): the stock pad step, vblank-in and seed, no RAM patch, no trap vector.

## Gates (measured before the build, Mednafen 1.32.1 and static; scratch FINDINGS.md / GATES.md)

Clock 320 in every state (no 352 mode, no SYS_CHGSYSCK needed on the return). First lockstep run at the boot's first
frame flag (0x060042BA), a few seconds after the licence screen: well under LS_NO_SHOW_S. No CDDA in play; music is
sequenced; the attract movie streams the drive (ended online at once). Nothing in the 10 code images points into
Aether's stub or guard, nothing writes 0x0600026C; the lid and fatal file errors reach SYS_EXECDMP by themselves.
Delay: the room's (not measured).

## Tests

- Host (`test_oasis`, 40 with the disc): the START seed, the local pad, the table entries against the game's own
  decoder (0x06004086), seat 1 -> P1 and seat 2 -> P2 at the run that carried them, the leave, the spawn rule, the
  session seed, the movie, the patch tables (Z menu stepped, toggle a `bra`, stock-or-nothing), the trap's load, the
  save routes, the boot's zero ranges, the check word; source rules (offline untouched, seed, frame-flag step, spawn
  only there, the trap's vblank then step, records through the game's step, this console's pad only, lsnet knobs);
  every table word against the retail files (stock value, a poll loop); the built disc.
- `prove_fail.py`: 57 mutations, 0 survived.
- The call-through census (`Retail.test_every_call_poll_steps`): every loop in 0TH2.BIN and TH2.LOW (a backward
  branch, at most 256 bytes) that reads a pad record and calls out, with no frame flag in it, has a trap in it or is
  one of 5 recorded non-waits (the boot's top loop, the field's frame loop, a timer, a vblank flag, the movie). On the
  merged tables it found 5 such loops untrapped, the page wait's two and the box's three (rig: both consoles stopped
  at run 483 on a text page).
- The pad-exit census (`Retail.test_every_pad_exit_steps`): every loop in 0TH2.BIN and TH2.LOW (a backward branch,
  at most 4 KB) with an exit that tests a value loaded from a pad record, and no trap or frame flag in its own code,
  is one of 8 recorded non-waits (two typewriters the pad only skips, the boot's top loop, the field's frame loop,
  a bounded combo check, an object re-dispatch, a range across two functions, the movie); SET00-07 have none
  (`test_no_pad_exit_in_the_overlays`). It failed first naming the status menu's loop 0x002E243A-0x002E2766, which
  the call-through census passed (812 bytes, and a callee reaches a trap on some paths). Rig: both consoles stopped
  at run 990 with equal digests; Mednafen with a loopback build of the hook (seats 2, each step's bundle from this
  console's pads, no line) and the rig's driver (Start every 20 s, A, the d-pad) stopped at run 1628 in the status
  menu (16 states over 170 s at 0x002E2756-0x002E275C or its callee); with the step it ran to run 11790 in 230 s,
  in and out of the menu.
- The spawn rule (`spawn` rows are measured states): the loopback build stopped never spawning the clone (0x06088B11
  read 0 for all 230 s). With the rule above, Mednafen with the loopback build: he spawns at the first committed field
  frame after NEW GAME (in the house, before the elder's opening speech), goes out of the house door with P1 and
  through a debug-teleport room change; a forced removal (0x060917D5 = 1) is followed by a spawn within 2 s; a Game
  Over (HP 0 from a gargoyle's hit) leaves him gone through the banner, and after the title and NEW GAME he is back.
  The --plain disc with this hook offline: no clone until Z then L+X.
- Mednafen 1.32.1 (ss.cart none, per-run override config): the --plain disc boots to the title, NEW GAME, the opening
  dialogue, the house; Z then L+X spawns the clone and pad 2 moves him (offline untouched: no trap, no vector, stock
  words). The release disc boots the LOADER into the switchboard ("No helper answered").
- Rig (Beetle, no cart, rig/leavebench.py, this console + a bot seat counted as a console): armed at field 693, the
  title at run 1, the attract movie at run 485 after idling; the bot's Start at run 600 ends it at run 607 and the
  title comes back; this console's Start (field 1900) ends it at run 739; A+B+C+Start at the title, in the movie and in
  the opening dialogue after NEW GAME: orange (no Aether in the rig) within 2 fields.
- Not yet: MiSTer, two Saturns, a real helper; save + CONTINUE; a boss; chapters 2-4.

## Open risks

- The step sites are a static census (0TH2.BIN 1380 backward branches, TH2.LOW 314, SET00-06 699; a loop longer
  than 1 KB or one whose callee polls through a computed call is classified by hand). A poll the census misses never
  sees a record change online (a hang on every console alike).
- SET07.BIN is not the ending: TH2.LOW loads it to 0x060D8000 and calls it from a Z sub-menu secret (0x002E3C38:
  new presses 0x60 with the sub-menu's indices 6 and 15; "<SEIL SELECT>" beside its name). It reads the pads itself
  through SMPC (file offset 0x9A0) and never the game's records, so online it would run on each console's own pad (a
  desync, not a hang). Not blocked yet.
- 51 readers of the vblank counter 0x06096530: a counter read in game logic (0x06006E80 times a text blink) is
  per-console.
- The per-vblank callbacks (0x06093204) are not audited for RNG draws.
- The spawn runs between frames in the vblank-in, not inside the Z menu as the toggle does.
- A step's wait in the vblank-in masks every interrupt, as Guardian Heroes' does.
- No keepalive (as Guardian Heroes): a CD load inside a frame (room changes) is silence on the line.
- The Game Over restart was followed in Mednafen offline only; the hook assumes it re-runs the boot's init (TH2.LOW
  load, srand) inside the game, as the SEGA/ANCIENT logos suggest, and not a console reset.
