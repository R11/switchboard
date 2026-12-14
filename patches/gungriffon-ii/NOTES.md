# Gungriffon II (Japan): two players online from eaudunord's XBAND build G5

Two consoles, one pilot each. Made from **eaudunord's Gungriffon II XBAND build G5** (Track 01 md5
`3525980b0686cd79bc37107a49f887ed`; Gungriffon II (Japan) T-4511G V1.001 with his XBAND glue), converted to this
repository's lockstep wire by Aether. The transport is `patches/common/lsnet.h`, built with `patches/common/hook.mk`.
Max consoles: 2 (G5's protocol has two pilots; no watchers, no live swaps). Disc: SBGG2.

Credits: G5 is eaudunord's; it is an input only (md5-checked by `mkg5.py`, never committed). Aether's Online patch of
it, this directory, is BSD-3-Clause.

## Build

```sh
./build.sh                                      # build/hook.bin
/usr/bin/python3 -m unittest -v test_g5         # the logic against the helper's encoders, the leave through lsnet.h
/usr/bin/python3 prove_fail.py                  # every mutation of the logic fails its case
python3 ../../mkonline.py SBGG2 "G5.cue" OUT    # mkg5.py, then mkdisc.py --mailbox 06005FFC
G5_CUE="G5.cue" G5_DISC="OUT/AetherOnlineGames/SBGG2/SBGG2.cue" /usr/bin/python3 -m unittest -v test_g5   # + the read-back
```

`DIAG=1 ./build.sh` is the bench build, into the same `build/`: a fatal holds, masked, instead of resetting, and
lsnet.h's `ls_dump` sends work RAM high over the line after about 2 s held in a wait. Build again without `DIAG` before
`mkonline.py`: `mkg5.py` refuses a DIAG hook (its `_g5_hold` symbol), and `test_g5.Shipped` fails on one. There is no
rig mailbox build (`HARNESS=1` stops with an error).

The input is G5 itself, not the retail disc: its XBAND files, layout and stub are already on it, so no `lib/` files.
`mkg5.py` refuses any Track 01 but G5's, checks every word it changes against G5's, and changes only `/GAME2/0` (12
pool words, the IP's CD wait and the hook image), the game's own soft resets (4 stores in `ROBSYS.BIN`, one branch each
in `/2` and `/1`) and the GAMEINFO title (`GUNGRIFFON II 2P`). The match id is mkdisc's CRC over GAMEINFO, the IP, the
library and `/GAME2/0` (not ROBSYS, /2 or /1), so it changes with every hook build. This hook (hook.bin md5
`9166bf3d064087b1f581a0c4cfb02332`, 3,916 B; 4,452 of 7,680 B with its bss) gives match id **EA46156B** (Track 01
`83885340c74eb77d6e51031159cd50e0`, switchboard.bin a06e7c4b).

**The helper's room entry.** 2-byte pads (START `4C53 02 02`); the helper takes the disc as lockstep by its title,
`ROOM_GAMES` `("GUNGRIFFON II 2P", 2, K_LOCKSTEP, 2, 6)`. Without it the helper relays the disc and it stops at its
stub. G5's own title (`GUNGRIFFON II`) stays the two-seat relay disc.

## What G5 is (measured from the disc, scratch disassembly)

- `/GAME2/0` (64 KB, loaded at 0x06009000): G5's stub (0x0000), retail `/0` (0x1000, at 0x0600A000), its glue
  (0x4000, copied to 0x002EC000), and retail's IP block (0x8000, copied over 0x06002000-0x06009FFF after the record
  check; the IP is 0x7C00 bytes, so 0x06002F00 holds retail IP code in play, not XBLIBNET).
- The glue is an XBLIBNET look-alike (dispatch table 0x002EC080, entry 7 the exchange): 0x002EC000-0x002EE1FF its own
  reliable windowed modem transport (UART 0x25895001); 0x002EE200-0x002EEC9F its game layer; 0x002EF000-0x002EF5A0
  trampolines into the game; 0x002EFA00 its halter page.
- The game layer is pad lockstep, three 8-byte exchanges through `0x002ED4F0(tx, master's packet, slave's packet)`
  (dispatch entry 0x002EC0B8 = record +0x29, so the first out-buffer is always the master's):
  - battle `0x002EE498`, once a ROBSYS frame (trampoline 0x002EF180 from ROBSYS 0x060132E8): `[held 0x0605288E,
    presses 0x06052890, frame, check 0x06084ED0 ^ 0x06084C20]`; FCF0 on a frame/check mismatch; P1/P2 pads to
    0x06065188 (P1 = this console's own pilot).
  - menu `0x002EE6D8`, every `/2` pad read (trampoline 0x002EF200 in place of retail 0x0600F36C): two active-low pad
    words, a tag `6D00 | ready` and a count; mode 0 merges both consoles' pads, 1 keeps each console's own (local
    loadout), 2 is a barrier until both are ready.
  - config `0x002EE83C`, at a versus start (0x002EF100 in place of retail 0x0600F39E): 8 rounds of the local loadout
    table 0x26010740 (+ the mode byte), the other's into 0x26010720.
- Load addresses (retail `/0`'s table 0x0600B9A4): `/1`, `/2`, `/3`, `ROBSYS.BIN` at 0x0600E800; `2_1` 0x00202080.

## What the hook does

Each exchange is one lockstep run: this console's 2-byte word up, both seats' words back in the run's bundle, turned
back into the two 8-byte packets G5's game layer checks (`g5_logic.h`). G5's game layer, its trampolines into the game
and every check of its stay; the hook lives in G5's transport code, which nothing calls any more (`mkg5.py`'s ledger).

| G5 (its own transport) | here |
|---|---|
| the stub's record check reads XBAND OS's record | `g5_record`: START's seed exactly `4C53 02 02` in the mailbox (0x06005FF8/FC, read before the stub's IP copy wipes it), then `ls_take_seed`; the record G5's layer reads (+0x28 network game); anything else stops at the stub, as G5 offline |
| connect, master from XBAND OS | `g5_conn` (called masked by 0x002EE3E0): `ls_arm`, then a hello finds this console's seat (seat 1, the room's host, is master) |
| open(8, depth), G5's pipeline depth | `g5_open` (4 pool words): depth 0; the helper's delay replaces it |
| `0x002ED4F0` per exchange | `g5_xbattle` / `g5_xmenu` / `g5_xconfig`: one run each (`step`: `ls_poll`, `ls_offer`, `ls_wait` if the bundle is not in) |
| its pump in the config and barrier loops | `g5_pump`: `ls_rx`, masked |
| its VBL service (0x002EE3D8, in G5's VBL chain once connected) | `g5_vbl`: `ls_rx` and `ls_keepalive` (an old-run STALL after 30 quiet fields under v2, 8 under v1) |
| the IP's CD wait 0x060037BC (every program load reads through it, the VBL masked) | `g5_cdwait` (its first 12 bytes jump there): `ls_rx`; while the VBL has not moved for 16 calls, an old-run STALL as `ls_keepalive` sends it; then the same 32,769 spins and r0 >= 0 |

- **Concurrency:** the main context's lsnet calls run masked except `ls_wait`; while it waits (`t_in_wait`) the VBL and
  the CD wait do no UART work, so the game's VBL work goes on during a wait. The hello waits stay masked (the caller's
  mask is restored around `ls_wait`).
- **Waiting:** `ls_wait`'s own clock (a STALL every 0x2000 polls, about 30 ms by lsnet.h's note; every 16th of them,
  about 0.5 s, under v2) replaces the hook's earlier field / FRC / poll-count clock (a STALL every 2 fields under v1, 30
  under v2): the same cadence. A lost carrier in a wait resets the console (`LS_DROP_RESETS`), as before.
- **Words** (`g5_logic.h`, 2-byte pads, active high, high byte R L D U St A C B): bits 2..1 are the kind (1 menu,
  2 battle, 3 control); a slot of another kind is an idle pad, so bundles still in flight across a phase change are
  harmless. Battle: the game's held word (its bits 2..0 are never set, ROBSYS 0x060100B4-0x0601010A; measured over
  1,000+ exchanges); every console takes a seat's presses as its held bits not held in that seat's last battle row.
  Menu: the port's raw pad, the ready flag (the glue's tag LSB) in bit 0; the game's own menu words are the raw pad's
  edges (/2 0x06023AF0-0x06023B1A: presses at block +12, releases at +16, active low), so every console derives
  presses and releases from consecutive rows. Control: hello (nonce 15..12 and 10..4, round parity 3, low bits 6) and
  config (nibble 15..12, index 10..5, generation 4..3, low bits 7); bit 11 is always 0. The same rows in the same order
  on every console give the same words everywhere.
- **Leave:** with this console's raw pad holding St A C B (menus: /2's port block 0x06023B58+8; battle: ROBSYS's frame
  pad 0x06052880) the pad word carries the four, so lsnet.h's leave test (`(pad & 0F00) == 0F00`) sets LEAD bit 80.
  No control word, no keepalive pad (0) and no word this hook can send equals the helper's FFFF or FFFE marks
  (`test_g5` `lead`: every word over each encoder's whole input domain, through lsnet.h and the helper's
  `LsUpParser`). The helper idles the pad from that run and leaves (the room's host ends the game for all). The game's
  own A+B+C+Start soft resets are off (mkg5 `HALFWORDS`): ROBSYS's four detectors (0x0600FCB0 sets the flag
  0x06084CD6 from the local raw pad and the peer's buffer, which 0x06011C8C/0x06011BEC turn into a mission abort) and
  the pad routine's jump through the soft-reset pointer in /2 (0x06023B20) and /1 (0x060106EC).
- **Seat:** a lockstep launch tells no console its seat. Each console sends a hello with an 11-bit nonce (the SH-2 FRC,
  the fields counted, and on a reroll the stalls counted); the first bundle with both of the current round's hellos and
  different nonces tells each its seat; equal nonces go to the next round on both at the same run (8 rounds, then a
  fatal).
- **Config:** at round 0 the hook streams this console's whole table (32 bytes as 64 indexed nibbles, with a stream
  generation; 94 runs on the rig) and takes the other's; every round then answers from it (and checks the table did not
  move). The mode word is not sent: G5's check (0x002EE928) requires the master's and the slave's to differ in bit 0
  only, so the other's is this one's with bit 0 flipped.
- **Checks:** G5's frame/tag/count checks run on the rebuilt packets; the battle check word goes to the helper as the
  aux hash (`ls_hash`; all 16 bits folded into 6) instead of the glue's FCF0, so a desync is the helper's to see.
- **Session end:** the helper's RESET (a quit, a switch, the other console left), DCD lost in a wait, or a fatal (no
  seat, a foreign hello, a config table that moved): `ls_sysres`, SMPC SYSRES, back to the front end.
- **Memory:** the hook (4,452 B with its bss) is linked at 0x002EC400 in G5's transport code (0x002EC400-0x002EE1FF;
  `hook.ld` asserts the end), which nothing calls once the 12 pool words point at the hook; `mkg5.py` zero-fills after
  hook.bin, so the bss ships as zeros. Ledger (`mkg5.verify`, run on every build): every pool word or branch in the stub
  and the kept glue that points into that range is one of the 12 sites, at its entry, or one of 4 named G5 words that
  are data (`KNOWN`). The glue's variables (0x002EC000-0x002EC3FF) and game layer stay.
- **D25:** `-mhitachi`; the only multiplies (the nonce, in `g5_conn`) save and restore MACL (hook.lst).

## Evidence

- `test_g5.py`: 11 logic cases against `helper/sbhelper.py`'s own encoders at 2-byte pads (START seed, the words, every
  console's edge derivation, every kind decoding the others as idle, the leave words, LEAD through lsnet.h, the hash
  reaching all 16 check bits, the hello, the config stream, and two two-console models of the helper's relay: delays
  0-12, a repeated bundle, a dropped equal frame; a forced equal first round; identical entropy giving up on both
  consoles at one run; two config streams back to back); the shipped build has no DIAG code. `prove_fail.py`: 29
  mutations, each fails its case. The wire (bundles, spans, rate, RESET, bad packets, the send rule) is
  `patches/common/tests/test_lsnet.py`'s. With the built disc: the read-back (only the 12 sites, the CD wait, the hook,
  the six soft-reset halfwords and the title changed; the ledger) and mkg5 refusing a G5 with one bit changed at a site,
  and a DIAG hook.
- Emulator rig (2026-12-02/03, Aether's bench, not in this repository), **on the hook before the move to lsnet.h**
  (its own copy of the same wire; the transport has changed since, the game logic has not; this build has not been on
  the rig): two Windows modem-kit Beetle consoles booting the disc cold, each front end on its own helper; SAT1 makes
  the room, SAT2 joins, SAT1 starts; pads: a G5 script (Start and A taps for 6000 fields, then random directions and
  buttons) on both. MODELED: dial, carrier (a helper's hang-up drops it), the line. Rig-tier: emulated drive timing, a
  shared PC. Helpers: Aether's (with the room entry at width 2) and this repository's (main 871b520 with only the room
  entry added). That disc's match id was C8B76425.

  | run | helper | what | result |
  |---|---|---|---|
  | b1 | Aether's | cold boot to the room, menus, config (94 runs), a battle, the result screen, the next round's briefing on both | GREEN: digests equal at 10 checkpoints, 0 desyncs, 0 overruns, both at run 6224 |
  | q1 | Aether's | the host (SAT1) holds A+B+C+Start 150 fields in a battle | GREEN: both consoles back in their front ends, 0 desyncs |
  | q2 | Aether's | the guest (SAT2) holds it in the menus | as designed: SAT2's helper "our player pressed A+B+C+Start at run 2355: leaving the game", SAT2 back in its front end; SAT1 plays on against an idle pad (run 4590 at the end), 0 desyncs |
  | d1 | Aether's | SAT2's line drops in the menus (DCD low) | as designed: SAT2's hook resets it, back in its front end; SAT1 plays on (idle pad), 0 desyncs |
  | m1 | Aether's | SAT1's check word + 0x1234 at its 100th battle exchange (run 5474) | GREEN: the host's desync count rises, the first at frame 5480 |
  | rq2 | this repo's | the guest's leave in the menus | the helper: "leaving the game" (run 2222), SAT2 back, SAT1 plays on, 0 desyncs |
  | rq1 | this repo's | a battle, then the host's leave | the helper: "our player, the host, ends the game for everyone"; both stop at frame 5541, both back in their front ends, 0 desyncs |
  | long | Aether's | 22,000 fields: menus, config, battles (about 2,950 battle exchanges, 9,047-9,077 runs) | the same game throughout: digests equal at all 15 checkpoints (to bundle 8999), 0 desyncs, 0 overruns, longest silence 28 fields; the end is the rig's: SAT1 stopped at its field limit, its helper saw it go quiet and ended the game, which reset SAT2 |

  (q2 and d1 read RED under the rig's first gate, which wanted both consoles back; the helper's rule takes only the
  leaving console out. The long run reads RED on its seat check, which looks at the consoles after the rig's own end.)
- What those runs found, which this hook keeps:
  - **the combat result screen** (the session ended there): G5's VBL wrapper's entry count (0x002EF838) froze ~200
    fields when ROBSYS handed back to /2 while the VBlank-IN vector and its chain pointers stayed the same: a masked
    program load, not a rerouted vector. The same loads overran the FIFO at every program switch (36-216 overruns).
    They read through the IP's CD wait (0x060037BC; its 44 references are all in the IP); a hook there keeps the line:
    0 overruns since, longest silence 27-28 fields (309 before).
  - **the game's own A+B+C+Start**: ROBSYS aborted the host's mission at the 20th held run while the guest played on
    (one desync per press), and /2 restarted the guest's game on its own. Both are off (mkg5 `HALFWORDS`).
  - **A+B+C+Start never reached a helper as held**: the menu's own first word is an edge word (the combination showed
    in 1 of ~150 exchanges); the hook reads the raw pad.
  - the load keepalive is an old-run STALL, which gives the helper 6 s, not 1.5 (the program loads mask the VBL for
    20-120 fields).
- Measured assumptions: the menu words' unused low bits read 7 in every menu exchange (5,302-5,531 a run), held bit 2
  never set over every battle exchange (496-510 a run); the game's own console reset (ROBSYS 0x060140E8) is armed by the
  Reset button (SMPC SR bit 0x10), not the pad.

## Open

- This build (on lsnet.h): not run on the rig or on hardware.
- Real hardware: not run.
- Every leave on the rig was by a console's own raw pad; a 3D pad (analog) is not tested.
- Inherited from G5, not audited here: the gameplay desync rows, backup RAM ("read-only controls"), G5's halter.
