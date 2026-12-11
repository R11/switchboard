# Lab mode ↔ `linktest`: the agreed interface

Agreed with likeagfeld on R11/switchboard#20 (all sections 1-7, 2026-12-04); his answers to section 8 are folded in
below and listed in section 8. Section 9 is what the disc side built where the interface left a choice open: those are
the disc's resolutions, posted for confirmation, not changes to sections 1-8. It covers only what both sides must share: the messages, their bytes, the timestamps, the SD record and the S0 data. How the helper schedules steps, and how the disc runs a probe internally, are each side's own business.

Written against origin/main de3d59e (release 261204): `linktest/main.c`, `linktest/lt.h`, `sbc.h`, `sbframe.c`, `patches/common/lsnet.h`, `helper/sbhelper.py` (the link-test classes), and design.md's *Link test*.

## 1. Transport

**The existing link test call and framing, unchanged.** The disc dials 7926 as it does today, sends HELLO and then LT_GO, and the call carries the link-test stream (`sync, length, head, pad, check`, big-endian, check `c = 5A; c = rol8(c) ^ b`). Every lab message is an LT_CTRL (B4) packet with a new control type. The control channel stays inside the stream; there are no new sbframe types.

| What | Change |
|---|---|
| HELLO caps | New client bit **8000 `SB_CAP_LAB`** (the disc has lab probes). In WELCOME, the same bit means the helper has lab mode. The next free bit after 4000. |
| LT_GO (50) | `ver` goes from 1 to **2**. After the dial settings come: lab ver u8 (1), lab caps u32, lsnet wire u8 (§3), and build id len+bytes (§6). |
| LT_CTRL types | New: **20-25 H->S** and **28-2D S->H** (§2). Old types 01-05 and 10-12 are unchanged. |
| Stream syncs | New: **B5** stamped up, **B6** stamped echo, **B7** stamped peer (§4). These are only sent once lab mode has started. B1-B4 are unchanged. |

**Lab caps (u32):** 01 IDENT, 02 stamped line (B5-B7), 04 DIAL, 08 FIFO (C1), 10 DECODE (C2), 20 XOR (C3), 40 SEAT (S5), 80 SD record, 100 field interrupt (§4), 200 LOAD/GET, 400 EXIT.

**Old and new together:**
- An old disc sends HELLO without 8000, or LT_GO v1. Lab mode then sends it no lab message, and S0 stops with "console A: linktest has no lab mode (LT_GO v1): update the card". The old disc still runs a normal link test.
- A new disc with an old helper (or with lab mode off) gets no LAB_STEP, so it is today's link test. `LinkTest.begin` reads LT_GO's two strings by length and ignores the tail (a test in `test_linktest.py` pins this).
- Lab messages are only valid after the first IDENT (§2). Before IDENT the disc ignores every LTC 2x type.

## 2. Messages

All lab bodies are big-endian (as `put16` and the helper's `struct ">"`). Every body starts with **session u32**, which the helper picks and the first IDENT sets. The disc ignores a lab message for any other session, except a new IDENT, which starts a new record (§5). A control body may be up to 1,000 bytes (`lt_pack` allows 1,024). A longer result goes in parts.

**Saturn stamp (S-stamp), 6 bytes:** field u32 (the interrupt-counted field, §4), frt u16 (FRT ticks at φ/128 since that field's VBlank-IN). **Helper stamp (H-stamp), 16 bytes:** monotonic ns u64, then realtime ns u64.

### Helper -> disc

| Type | Name | Body after session |
|---|---|---|
| 20 | LAB_STEP | seq u16, sstep u8 (0-8 = S0-S8), probe u8, attempt u8, H-stamp, budget s u16, params len u16 + params |
| 21 | LAB_ABORT | seq u16 (FFFF: whatever runs), reason u8 (1 this step; 2 the session stopped, as the S0 gate does: seq FFFF, and the disc's screen says so. Its pending SDREQ still gets its window, so the record holds what the gate stopped on) |
| 22 | LAB_PING | n u16, H-stamp |
| 23 | LAB_GRANT | seq u16 (the result or SDREQ being answered), window ms u16 (0: an ack only, no write now) |
| 24 | LAB_LOAD | blob u8, total u16, off u16, piece (at most 512 bytes) |
| 25 | LAB_GET | off u32, len u16 (at most 900): optional; reads back the record file |

### Disc -> helper

| Type | Name | Body after session |
|---|---|---|
| 28 | LAB_ACK | seq u16, probe u8, status u8, S-stamp, flags u8 (01 a raw window follows, 02 wants an SD window first), arg u16 |
| 29 | LAB_RESULT | seq u16, sstep u8, probe u8, attempt u8, status u8, part u8, parts u8, common block, probe body |
| 2A | LAB_PONG | n u16, S-stamp at receipt, S-stamp at send, state u8 (0 idle, 1 step, 2 raw window, 3 SD window), current seq u16 |
| 2B | LAB_SDREQ | bytes pending u32 |
| 2C | LAB_SDDONE | status u8, bytes u32, commands u16, fields during u16, slowest command (fields u16, frt u16), overruns during u16, bytes still waiting u32 (from LT_COMMIT of 261204; absent before) |
| 2D | LAB_DATA | off u32, bytes: LAB_GET's answer |

**Status codes (ACK and RESULT):** 0 ok, 1 aborted (helper), 2 aborted (button B on the console), 3 budget spent, 4 unsupported probe, 5 bad params, 6 busy, 7 blob missing or bad CRC (arg: the first missing offset), 8 call lost, 9 helper silent, 10 SD error, 11 no Satiator, 12 manifest absent, 13 manifest too big (over 4,096 B: a writer bug).

**Common result block (30 bytes):**
- the step's start and end S-stamps;
- fields the polled counter missed u16 (§4);
- ticks per field ×16 u32: the FRT's referent, calibrated against video fields;
- longest UART service gap in ticks u16 (C4);
- drawing ticks in the step u32 (C4);
- overruns u16, framing u16, bad packets u16 (a counter a new call reset, as a DIAL's, counts from that call).

### Probes

| Probe | Data ids | Params | Result body |
|---|---|---|---|
| 00 IDENT | S0 gate | none | §6 |
| 01 LINE | L1, L3-L5 (Saturn side) | size u16, rate u8, dir u8, mode u8 (CFG's meanings), fields u16, stamped u8 | up/down bytes and packets, lost, resent, not sent, CTS-low fields; round trip n u16, then min, median, p90, p99 and max u16 in 1/256 field (FFFF: none) |
| 02 DIAL | L6, L7 (Saturn's modem), M1 | setup u8 (the helper's label, echoed), ec u8, comp u8, mod u8, rep u8 (the knobs' meanings), n u8, then n × {flags u8 (01 apply to this dial, 02 query after hang-up, 00 probe only), len u8, AT text} | per command: OK, ERROR or none, plus its response (at most 200 bytes); the CONNECT line; fields from ATD to CONNECT; fallback u8. Arrives on the new call |
| 03 FIFO | C1 | reads per field u8 (1 or 2), second read at FRT offset u16, most bytes per read u8 (lsnet's 48), rates: start B/s u16, step B/s u16, steps u8, fields per step u16 | per step: bytes taken u32, pattern bytes lost u32, overruns u16, fields with an overrun u16, most bytes in one read u8, histogram of bytes per read (0-48) |
| 04 DECODE | C2 | wire u8, seats u8, padw u8, blob u8 (the helper's encoded stream), crc32 u32, repeats u16 | frames u16, ticks per frame (min, median, max; φ/8), total ticks, empty-loop ticks (the timer's own cost), CRC32 of the decoded pads |
| 05 XOR | C3 | k u8 (frames per group), bytes per frame u8, groups u16 | ticks per repair (min, median, max; φ/8), empty-loop ticks, repaired-correctly count |
| 06 SEAT | W1-W3, W6 (Saturn side), C4 | §3 | §3 |
| 07 EXIT | S6/S7 hand-off | why u8 | none (the disc sends BYE, then goes back to the front, as Exit does today) |
| 08 END | S8 | done u16, steps u16: the helper's checker, attempts done of all its attempts before END, sent or not (absent: none) | the totals; the disc then shows the summary screen (below) |

**The summary screen** (rehearsal 2, O4) counts only the steps before END, each line saying what it counts:
- `SUMMARY of the steps before END`
- `DISC: ran N, status ok K, unacked U`: as END's body, the steps the disc ran (an attempt it refused at its ACK, or
  one the helper never sent, is not one) and those whose RESULT was status 0; results unacked over the session.
- `HELPER CHECK: D of A attempts passed`: END's params, every attempt the helper made before END and those its checker
  passed. check.jsonl has one entry per attempt (one the checker never saw, such as a step with no RESULT, has
  `checked` false and `ok` false), so its entries before END are A and their ok ones D. summary.json's `before_end`
  holds both counts with these labels. They differ only by the attempts the disc never ran.

C5 is not a step; it comes from the stamps of every step (§4). The disc's own pads in DECODE, XOR and SEAT come from the helper (LAB_LOAD, checked by CRC32), so the helper's encoder is the reference. The disc's CRC32 of what it decoded is the independent second path.

**FIFO and SEAT are raw windows.** After LAB_ACK with flag 01, the call carries no link-test packets. FIFO carries a byte pattern (30-6F counting, so a gap shows as a skip). SEAT carries lsnet bytes. The window ends on the disc's own field count, or after 3 s with no byte. The disc then goes back to the link-test stream and sends LAB_RESULT. The helper sends nothing else in a window, LAB_ABORT included: it stops the window by going silent.

**Timeouts and retries:**
- **LAB_STEP:** the helper resends the same seq every 1 s until LAB_ACK. A duplicate seq gets the ACK again (or the RESULT, if the step has finished); it never runs the step twice.
- **LAB_RESULT:** the disc resends every 1 s until LAB_GRANT with that seq, 10 tries. After that it keeps the result for the SD record and goes idle.
- **Keepalive:** the helper sends LAB_PING after 1 s with nothing else to send, except in raw and SD windows. The disc answers at once.
  - The disc ends a running step as "helper silent" after 15 s with no byte outside a window. It does not hang up.
  - The helper counts no PONG within 3 s, three times in a row, as a lost console.
- **Budget:** the step's own budget field; the disc ends the step with status 3.
- **Call lost (DCD low):**
  - the disc ends the step (status 8) and keeps the session;
  - it redials with the last DIAL setup;
  - it sends LAB_RESULT on the new call.
- **Windows:** the helper waits a raw window's length plus 5 s for the result, and an SD window's length plus 2 s for LAB_SDDONE.

## 3. The S5 seat role

SEAT params:
- wire u8 (1 = `lsnet.h` as compiled: today's bundles; wire 2 is the #20 compact coding once it lands in lsnet.h, run beside wire 1 in one session if ready, §8);
- seats u8 (10 or 4, the two configs below), my seat u8, padw u8 (2);
- reads per field u8 and second-read offset u16 (as FIFO, so S5 can use C1's answer);
- fields u32;
- silence end, fields u16;
- up pads: blob u8 (a change list {run u32, pad u16}; 0: idle pad), crc32 u32;
- hash period, runs u16 (600).

**What the disc runs:** `lsnet.h`'s own parser and sender, compiled with `LS_SEATS 10`, `LS_PADW 2`, v3 up packets (LEAD included), and `ls_rx` called at the read schedule given. So what is measured is the code the hooks run.
- **One run per field.** A field whose run has no bundle yet is a stall field (the hook's wait), and the step resumes when the bundle arrives.
- **The hash** is CRC32 over every applied run's 10 pads (all of `LS_SEATS`, whatever the seats param: a 4-seat window's seats 4-9 are 0 in it, and the helper's W6 hash pads its rows the same way). Its low 6 bits go up every 4th run, as `ls_hash` does in a hook.
- **Ending:** RESET (A9 52 53 9E) must never be sent in S5. The window ends by count or silence.

| Result | Data id |
|---|---|
| bytes per field: a histogram 0-63 (u16 counts), mean ×100, p99, max | W1 |
| overruns, fields with an overrun, lsnet's RX_BAD | W1, L5 |
| stall fields, stall count, longest stall in fields; the first 64 stalls as {run u32, field u32, fields u16} | W2 |
| runs applied, last run, presses decoded per seat (0-to-1 bit edges, 10 × u32), presses sent up | W3 |
| CRC32 every hash period (in the SD record; the last 8 in the result) | W6 |
| longest service gap, drawing ticks | C4 |

**S5's runs** (#20, 19:03Z and 22:58Z; helper side, nothing new on the disc): two seat configs, 10 seats (2 real + 8 virtual, seat 9 a watcher) and 4 seats (2 real + 2 virtual), each run with the input delay **adaptive**, then **fixed 12**, then **fixed 15**, all six on the same lines (one virtual-seat profile, `typical`, and the same traces). The modes are the room's `RO_DELAY` ones, with no new setting: fixed N holds the delay at N for the whole window (the room's `DM_FIXED` freezes a measured delay instead; the lab compares against a set N, as agreed), and adaptive is the room host's own decision, sbhelper's `Lockstep._adapt_delay` run on the lab's timeline (R11's step 1 review: `helper/lab_seats.py`'s HostModel feeds it each console's link and counters; the two lab helpers change it at the same run, lab console A deciding, B's waits and their run, late runs and LEAD in its LAB_SEAT datagrams), starting from the modem round trip as measured through the session and moved by each wait as the host's `_waited` does (#20 step 2). Every row of the helper's `seats.jsonl` carries `seats`, `delay_mode` and `delay` (the delay of the sample its console takes then), and each window's result carries the mode, its first delay, every change and the runs played at each delay.

| Step | seats | delay |
|---|---|---|
| S5 10 seats adaptive | 10 | adaptive (from `LS_DELAY`, 4) |
| S5 10 seats fixed 12 | 10 | 12 |
| S5 10 seats fixed 15 | 10 | 15 |
| S5 4 seats adaptive | 4 | adaptive |
| S5 4 seats fixed 12 | 4 | 12 |
| S5 4 seats fixed 15 | 4 | 15 |

Each is 5 min (18,000 fields), so S5 takes 30 min of windows, 15 more than the three 10-seat profiles it replaces (the agreed +15-20 min). The three profiles' coverage (good, typical, bad) is traded for the delay comparison; a plan file can give any S5 step another profile.

**The plan file** (`--lab-plan FILE`): a JSON list. A string names a step of the full plan to run (kept in the full plan's order; anything not named is left out). An object sets an S5 step's own settings: `{"step": "S5 4 seats fixed 12", "seats": 4, "mode": "fixed", "delay": 12, "profile": "typical"}` (seats 10 or 4; mode `adaptive` or `fixed`; delay 1-30, fixed only; any key left out stays the full plan's). An object naming a step the full plan does not have adds an S5 step with those settings, after the full plan's S5 steps, in the file's order. Anything else (an unknown name, settings on a step that is not S5, a key not listed) stops the helper with the entry named.

**For the SD record only (§5):** per run, the field and frt when its bundle's check byte was read, the field it was applied, and the S-stamp of its up packet. That is 10 bytes a run, about 180 KB for 5 min. The helper logs its own per-run H-stamps, and the two join on the run number. lsnet's wire carries no stamps, so S5 traffic is byte-for-byte what a hook gets. W4, W5 and W7 are helper-side.

## 4. Per-hop timestamps

**Clock domains:**
- **S, the Saturn:** a field count from a VBlank-IN interrupt, plus FRT ticks at φ/128 since that field's VBlank-IN.
  - In lab mode the disc lowers SR to level 14, so only VBlank-IN (level 15) is taken. The handler counts the field and latches the FRT.
  - Why: a blocking SD command (Aether c5681a6 saw 1.36 s) would otherwise lose fields from today's polled count, and the FRT wraps every ~0.3 s.
  - The polled count is kept beside it, and every result reports their difference as "fields missed". That is a second path: if it is non-zero outside SD windows, the readout is wrong, not the line.
  - The interrupt's cost is measured once in S4, as C4 with it on and off.
- **H, the helper:** CLOCK_MONOTONIC ns.
- **W, wall time:** CLOCK_REALTIME ns, disciplined by NTP. The helpers log (H, W) pairs with NTP's offset, root distance and jitter as data, never as a check (#20, 19:43Z).

**Stamped packets (lab mode only):**

| Sync | Dir | Head | Min size |
|---|---|---|---|
| B5 up | S->H | seq u16; tx: field low 16 u16, frt u16; rx: src u8 (0 our helper's echo, 1-20 a peer idx, FF none), its seq u16, field low 16 u16, frt u16 | 16 |
| B6 echo | H->S | seq u16 of the up | 5 |
| B7 peer | H->S | peer idx u8, seq u16, the sender Saturn's tx field low 16 u16, frt u16, flags u8 | 11 |

- **tx** is taken when the packet is built, which in lab mode is only when the transmit queue is empty and THRE is set. So it is within a few µs of the first byte entering the FIFO.
- **rx** is taken at the UART read that completes the packet's check byte. It goes back to the helper in the next B5 (the newest one each time).
- Field low 16 wraps every ~18 min. The helper unwraps it against H, since every one-way delay is far shorter.
- B5 at 16 bytes is 960 B/s at one packet a field. The stamps cost 8 bytes over today's 8-byte UP, so S2 should run one setup unstamped as the A/B.

**Where each hop stamps:**
1. Saturn send (S, in B5).
2. Its helper's read of the modem (H).
3. That helper's UDP send (H).
4. The peer helper's receive (H).
5. Its write to its modem (H).
6. Peer Saturn read (S, returned in its next B5).

LAB_PING and LAB_PONG give S↔H pairs at about 1 Hz with an S-stamp at receipt and at send. LAB_STEP carries an H-stamp, so every SD record step carries helper time.

**Precision, and its referent:**
- **S resolution:** one FRT tick, about 4.5 µs. The referent is the video field: ticks per field is measured at every field, and the field's length in ns is C5.
- **S accuracy (continuous polling):** the true arrival is bracketed by the service gap before the read, reported as the step's longest gap (C4).
- **S accuracy in raw windows read once or twice a field (C1, S5):** the stamp is when the game would see the byte. The true arrival is only known to within that read interval (16.7 or 8.3 ms). This is deliberate, not a flaw.
- **C5 (drift):** the slope of S fields against H ns, fitted on the lower envelope of the PONG and B5 samples, per call (each call has its own delay floor). At an 80 min session with a stable floor of a few ms, that is about 1 ppm. The fit itself will state its spread.
- **The split of the modem leg by direction has no referent.** The Saturn and its helper share no clock, so the offset between S and H cancels only in the round trip. For L2 we report each direction's delay *variation* (its delay minus its own minimum), which is exact, and the round-trip minimum. Any absolute up/down split (e.g. half each) is labelled uncalibrated (agreed, §8). The helper↔helper leg gets the same treatment (#20, 19:43Z): H1's round trip and each direction's variation, a linear drift removed, with no absolute one-way delay claimed; R2's validity check is the drift rate between the Pis, fitted from H1 over the run, under 50 ppm, else the run is flagged in summary.json (still bundled).

## 5. The SD record

**No SD command while anything is due from the helper.** A Satiator command stops UART polling, and the FIFO overruns in ~5 ms (design.md §2; Aether c5681a6). So the disc only touches the card inside a **window the helper grants**:
1. The disc sends LAB_SDREQ, or ACK flag 02, or a RESULT that LAB_GRANT then acknowledges with a non-zero window.
2. The disc has no request of its own outstanding at that point.
3. The helper sends nothing to that Saturn until LAB_SDDONE or the window plus 2 s. That includes control and peer packets, which today's `_to_saturn` always sends.
4. The default window is 3 s, with at most 8 commands (16 KB) per window. A bigger write asks for more windows.
5. A write that overruns its window says so in LAB_SDDONE (fields, overruns during).

**Path:**
- `/aether/LAB/Sxxxxxxx.LAB`, where xxxxxxxx is the session in hex. That is 8.3 names under the card's own data folder.
- If `/aether` is absent, `/LAB/Sxxxxxxx.LAB`.
- The disc creates the folder if needed. It never opens anything under `/aether/SAVES` or any save, and never writes backup RAM.
- No Satiator (MiSTer): there is no record (IDENT says so). The helper log and the screen remain.

**Format:** append-only binary records: `'L' 'R'`, type u8, length u16, payload, then CRC16 (sbframe's CCITT), big-endian.

| Record type | Contents |
|---|---|
| 01 HEAD | format ver, session, IDENT's result |
| 02 STEP | LAB_STEP's bytes as received, plus an S-stamp |
| 03 RESULT | LAB_RESULT's bytes exactly as sent: the SD and the helper log can be diffed |
| 04 BULK | probe, part, bytes: S5 per-run logs, C1 per-read histograms |
| 05 SDW | the last window's LAB_SDDONE |
| 06 NOTE | call lost, redial, helper silent, button abort, result unacked |
| 07 END | the totals |

**Crash safety:**
- **What can be lost:** each window opens the file to append, writes whole records, and closes it. FatFs updates the directory on close. A crash loses at most the window in progress. A torn tail shows as a bad length or CRC, and a reader stops there.
- **Reboots:** a record never spans windows. After S6/S7 the disc boots fresh, and IDENT with the same session appends to the same file.

**Write points:** after each step's RESULT is granted, before EXIT, at END, and after every 5-minute S5 profile.

**Size:** about 300 KB for a full session (mostly S5's 3 × ~180 KB, written in 16 KB windows). The disc refuses past 4 MB (status 10). The RAM buffer is 246 KB (§7; 255 KB until #20 step 2, 248 KB until the return to Aether's guard, 247 KB until the per-console divisor). If it fills before a window is granted, the oldest BULK is dropped first and a NOTE records the drop.

## 6. The S0 gate: IDENT's result

| Field | Source |
|---|---|
| linktest build: version len+bytes (`LOBBY_VERSION`, e.g. `261204`), commit len+bytes (new `-DLT_COMMIT`, 7 hex), LT_GO ver, lab ver, lab caps, lsnet wire | compiled in |
| Satiator: present u8, firmware version len+bytes (file calls while an image is mounted need FW 154+) | the bounded `satc_api` knock (satcmd.c) and the firmware call |
| `/aether` present u8 | `s_stat` |
| the manifest: status u8 (0 read, 12 absent, 10 read error), length u16, CRC32, then the file's bytes in parts | the card: `/aether/ONLINE.MAN` |

- **The manifest** is `/aether/ONLINE.MAN`, UTF-8 JSON under 4 KB, written by `python -m omsat` and the Card Manager.
  It carries `front` (`aether` or `switchboard`) and Aether's build id, the pinned switchboard commit, and per online
  disc its card path, Track 01 md5 and match id; likeagfeld posts the exact field list on #20.
- **The disc does not parse the manifest.** It forwards the file verbatim (at most 4 KB). So the front in use, its build id and the per-image md5 and match id are whatever `python -m omsat` writes, and lab mode compares them with the pinned games.json. That keeps the format out of the disc.
- **When it is read:** IDENT's ACK sets flag 02, and the disc reads the manifest in the granted window. A link test outside lab mode never touches the card.
- **If the manifest is absent:** status 12, with the Satiator and `/aether` flags.
  - On a Satiator setup, the gate stops: "console A: no card manifest: run `python -m omsat …`".
  - Without a Satiator, the helper reads the disc files itself (`mkmanifest.py --check`).
  - The disc never guesses an md5. It cannot hash a whole image over 2 KB SD reads in S0's budget.

## 7. Budget on the disc, and what must not change

**Today's footprint (release 261204):**
- 48,176 B image, loaded at 0x06010000;
- text 43,744 B, rodata 4,412 B, bss 16,888 B;
- RAM ends at 0x0601FE28, with the stack at the top of high RAM (0x06100000).

**The lab adds at most:**
- 24 KB of code (lsnet.h at 10 seats, the probes, the Satiator file calls);
- 8 KB of state;
- the 246 KB record buffer (255 KB until #20 step 2, then 248 KB, then 247 KB);
- 32 KB of blobs (LAB_LOAD).

That ends below 0x06070000, leaving over 500 KB under the stack.

**What does not change:**
- **Outside lab mode, link-test behaviour is identical.**
  - The B1-B4 wire, LTC 01-12, the knobs, the sweep, the screen, REPORT every 4 s and the helper's CSV.
  - The dial path: AT, ATZ, the init line with `\N` swapped, each extra command alone, the fallback to defaults with its 10 s wait.
  - BYE, then the helper ends the call.
  - No card access but the dte= read when a call is up at boot, and SR stays at F0.
- **Calls only end cleanly** (#20 rule 1), including EXIT and every DIAL.
- **In lab mode:**
  - the knobs are locked, and the screen shows the step, its status, the record file and bytes written;
  - B aborts the running step (status 2), and START does nothing;
  - the summary screen comes last, at END.

**Disc-side changes this needs beyond the probes:**
- nlc's command call keeps the whole response text (today only `*NLx:` lines), for L7 on the Saturn's own modem;
- satcmd.c gains a data write (it has the buffer write for strings only).

## 8. Agreed answers (likeagfeld, #20, 2026-12-04)

1. **The manifest:** `/aether/ONLINE.MAN`, UTF-8 JSON under 4 KB, with `front` and Aether's build id, the pinned
   switchboard commit, and per online disc its card path, Track 01 md5 and match id. The field list is posted on #20
   before it is written; the disc forwards the file and never reads its fields.
2. **The SD record path:** `/aether/LAB/` on an Aether card, `/LAB/` otherwise.
3. **S5's wire:** today's bundles (wire 1) now; wire 2 when the #20 compact coding lands in lsnet.h, both in one session
   if it is ready by then. The session does not wait for it.
4. **L2 on the modem leg:** per-direction delay variation plus the round-trip minimum; any absolute up/down split is
   labelled uncalibrated. Helper↔helper one-way stays NTP-mapped under the 2 ms rule.
5. **SD windows:** lab mode holds all traffic to that console, control and peer packets included, for the window plus
   2 s, and grants windows **only between steps, never inside one** (about 25 × 3 s a session).

## 9. As built on the disc side (linktest/lab*.c)

Where sections 1-7 left a choice open, the disc does the following. Each is a resolution for likeagfeld to confirm on
#20; none changes a field the interface defines.

**Resolved choices**

| # | Open point | The disc's resolution |
|---|---|---|
| R1 | `Sxxxxxxx.LAB` must be 8.3, but a session is 8 hex digits | `S` and the session's **low 7** hex digits, upper case |
| R2 | LT_GO's build id | `<LOBBY_VERSION>-<LT_COMMIT>`, e.g. `261204-de3d59e` (at most 16 bytes); IDENT carries the two apart |
| R3 | A result in parts | every part repeats the head and the common block; the probe body is cut into 700-byte slices; `parts` ≥ 1 |
| R4 | LAB_GRANT answers an SDREQ, which has no seq | a GRANT whose seq is no unacked RESULT's and no waiting step's is the SDREQ's window |
| R5 | LAB_GET needs the card | the disc asks with SDREQ, reads in the granted window, sends LAB_DATA after LAB_SDDONE (at most 900 bytes) |
| R6 | XOR has no blob parameter | its frames are made on the disc: xorshift32 seeded with the session (0 → 0x9E3779B9), the low byte of each draw, k × bytes per group; the lost frame is `group mod k`; `helper/labwire.py xor_frames` makes the same |
| R7 | budget 0 | no budget |
| R8 | SEAT's silence end against the 3 s rule | the parameter; 0 means 3 s |
| R9 | IDENT granted a 0 ms window | the card is not touched: IDENT waits for a window with time in it, up to its budget (then status 3) |
| R10 | LAB_LOAD piece offsets | any; a piece in order extends the blob's whole prefix, other pieces mark the 64-byte units they cover in full |
| R11 | The interrupt's cost "with it on and off" (S4) | superseded by R16: a step's irq byte |
| R12 | PONG states 2 and 3 | never sent: no PING is answered inside a window, as the helper sends none |
| R13 | "fields missed" when the polled count is ahead | signed: the interrupt's count less the polled count as an i16 (saturating), negative when the polled count is ahead |
| R14 | CRC16 coverage of a record | `'L' 'R'`, type, length and payload |
| R15 | DIAL's 02 and 00 commands | run after the old call's hang-up, before ATZ and the dial, so a probe never changes the dial; 01 run after ATZ; each group in list order |
| R16 | S4's interrupt cost "with it on and off" (R11) | FIFO, DECODE and XOR take one more params byte, **irq** u8: 1 (or absent) the VBlank-IN interrupt counts fields as usual; 0 the step runs on the polled count only (the polled field edge counts lab mode's field and latches the FRT in the interrupt's place), and the interrupt is back on at the step's end. Ticks per field is 0 for a step run wholly with it off |
| R17 | Commands that change a modem for good | DIAL refuses (status 5) any command with `&W`, `&Y`, `&Z`, `**` or a `%!` write (`%!aammvv`), in any case and anywhere in the line, spaces and tabs dropped first (a modem ignores them, V.250: `AT& W` is `AT&W`); only the `%!aa` peek (exactly two hex digits) is allowed. As the lab answer wrapper's `refused()` (helper/dreampi_lab.py) and `labwire.dial_refused` |
| R18 | The long pause (#20 step 2: how much the path holds) | FIFO takes two more params bytes after irq, **pause_at u16, pause u16** (absent: today's FIFO, the same body). In each rate step the disc reads for pause_at fields, reads nothing for pause fields, then reads to the step's end; the helper sends only until the pause ends, so what the disc reads after it is the path's backlog. Silence ends the window only before a step's pause (its sender is silent after it). The result adds a hold block per step after the steps (below) |
| R19 | The input stress (#20 step 2) | SEAT takes seven more params bytes after period: **stress u8 (1), peer seat u8, peer blob u8, peer crc32 u32**: the other real seat and its script (a change list as the up pads). Each distinct value a real seat's row applies is matched to that seat's script's next change (up to 8 further on: those between were skipped); the result adds a stress tail (below). The helper's stress step runs it in a 2-seat window, both real consoles, lockstep at a fixed delay |
| R20 | The measurements on the TV (#20 step 2) | END's params after done and steps: **n u8, then n lines of len u8 + ASCII** (38 at most each). The disc draws them on its summary screen, which then takes the whole screen; the STEP record keeps them on the card |

**LT_GO v2 tail:** lab ver u8 (1), lab caps u32 (0x7FF: every cap), lsnet wire u8 (1), build id len u8 + bytes.

**Result bodies** (after the head and the common block; all big-endian):

| Probe | Body |
|---|---|
| IDENT | version len+bytes, commit len+bytes, LT_GO ver u8 (2), lab ver u8, lab caps u32, wire u8, Satiator u8 (1 present, 2 none, 0 unknown), firmware len+bytes, `/aether` u8, manifest status u8, length u16, CRC32 u32, bytes. RESULT status: 0, 11 no Satiator, 12 no manifest, 10 read error, 3 budget |
| LINE | up bytes, down bytes, up packets, down packets, lost, resent, not sent, CTS-low fields (FFFFFFFF: CTS never seen high), all u32; round trip n u16 (samples seen, saturating), min, median, p90, p99, max u16 in 1/256 field. Stamped: from B5's tx stamp to its B6's rx stamp; unstamped: whole fields × 256 |
| DIAL | setup u8, n u8; per command in list order: flags u8, result u8 (0 none, 1 OK, 2 ERROR, 3 CONNECT, 4 NO CARRIER), response len u8 + every line the modem sent, each ending `\n` (at most 200); CONNECT line len+bytes; fields ATD → CONNECT u16 (the interrupt's count; FFFF: not measured); fallback u8; fields the dial's blocking modem I/O kept from the polled count i16 (the checker exempts exactly these from "fields missed"). Status 8 when no helper answered (the body is still sent and kept) |
| FIFO | steps done u8; per step: bytes taken u32, pattern bytes lost u32 (counted mod 64 per gap), overruns u16, fields with an overrun u16, most in one read u8, histogram of bytes per read 0-48 (49 × u16). With a pause (R18), then per step: read before the pause u32, read after it u32, of those intact u32 (up to the first read that saw a gap or an overrun), the first read after it u8, fields from the pause's end to the first read that found nothing u16 (FFFF: never drained) |
| DECODE | frames u16; min, median, max u16 (φ/8 per run; the runs of one span share its packet's time); total ticks u32; empty-loop ticks u16 (fewest of 8); CRC32 u32 of the first repeat's decoded pads (`seats` × 2 bytes per run) |
| XOR | min, median, max u16 (φ/8 per repair); empty-loop ticks u16 (fewest); repaired correctly u16; groups u16 |
| SEAT | bytes per field histogram 0-63 (64 × u16), mean ×100 u16, p99 u16, max u16; overruns u16, fields with an overrun u16, RX_BAD u16; stall fields u32, stalls u16, longest u16, listed u8 + listed × {run u32, field u32, fields u16}; runs applied u32, last run u32, seats u8 + presses per seat (u32 each), presses sent up u32; hashes u16, last n u8 + n × u32; longest gap between reads u16 (φ/128); drawing ticks u32 (0: nothing is drawn in a window); RESETs seen u8; ended u8 (0 by count, 1 by silence). With stress (R19), then: 1 u8, CRC32 of our own sent values u32 (each distinct value in order, 2 bytes big-endian, as `labwire.change_crc`), values sent u16, seats u8 (2: ours, then the peer's), per seat: seat u8, CRC32 of its applied values u32, values applied u16, applied values matching no change u16, logged n u16 (its script's changes, 768 at most), then n × {fields u8 from this console's pad read at the change's run to the field it was applied (FD: over 252, or 64 runs or more), runs u8 between them}; FF FF a change skipped (merged or dropped), FE FE one never applied |
| END | steps u16, ok u16, results unacked u16, SD bytes written u32, windows u16, SD errors u16, bytes still waiting u32 (what was buffered when END's body was made: the last window's SDW record, END's own STEP record, and any RESULT never granted a window, such as an aborted step's stale one. END's own window writes it with the END record and END's RESULT, so its SDDONE bytes are exactly waiting + 25 + END's RESULT records; the helper's checker holds END to that. Rehearsal 2, O3: A 212 + 25 + 68 = 305 B, B 68 + 25 + 68 = 161 B, as the windows said) |
| EXIT | no RESULT: ACK with flag 02, the SD window, then BYE and the front |

**LAB_SDDONE's `commands`** counts every Satiator call in the window: the knock, info, stat, mkdir, open, seek, each
buffer write and its file write (two calls a write), close. A window starts writing only while 3/4 of it is left and
writes whole records, at most 8 × 2 KB; a write that fails is cut back off the file.

**Record payloads:** HEAD ver u8 (1), session u32, IDENT's body. STEP: LAB_STEP's body as received (session first),
then the S-stamp of its receipt. RESULT: the type byte 0x29 and LAB_RESULT's body, one record per part. BULK: probe u8,
part u16, kind u8, then kind 1 (S5 per-run log): first run u32, then per run {check byte's field low 16, frt, applied
field low 16, up packet's field low 16, frt} (FFFF FFFF: no up packet that run); kind 2 (S5 hashes, part FFFF): period
u16, then CRC32 u32 each. SDW: LAB_SDDONE's body after the session. NOTE: what u8 (1 call lost, 2 redial, 3 helper
silent, 4 B abort, 5 result unacked, 6 BULK dropped, 7 RESET seen in S5, 8 EXIT), arg u32, S-stamp. END: END's body.

**#20 step 2 (R18-R20):** the stress log (2 × 768 × 2 B) and the code for R18-R20 took 7 KB: the record buffer went
from 255 KB to 248 KB, and RAM ends at 0x0606F87C (1,924 B left).

**Memory (release build, before #20 step 2):** image 73,105 B at 0x06010000 (73,221 B since rehearsal 2), RAM ends at 0x0606FE70: the 255 KB record buffer, 32 KB of
blobs, and the lab's state fit under 0x06070000 (the Makefile refuses a build that does not). R16 and R17 fit by
keeping 640 timing samples (1,280 B, was 768) and logging S5's runs in BULKs of 120 (was 150); the polled field wait
(irq 0) took 32 B more, leaving 8 B. The rehearsal 1 fixes (N1-N3, N6, N7, N11, N12) took 508 B more; the record
buffer went from 256 KB to 255 KB to make room, and 524 B are left. Rehearsal 2's fixes (N3's polled edge after
labclk_next_field, O4's summary lines) took 124 B more: RAM ends at 0x0606FE70, 400 B left.
