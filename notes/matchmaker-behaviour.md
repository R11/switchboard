# saturn.dreampipe.net matchmaker: observed behaviour

Measured 2026-11-18 against the live `match_service.php`, with netlink.py's key and User-Agent, in room
`-1` only, from TEST-NET client IPs (192.0.2.x, 198.51.100.x). Script: `rig/mm_probe.py`. Every identity
was timed out and status-checked afterwards; all came back `match not found`.

## Summary

**What the server is.** Each room holds a FIFO queue of waiters, but a client IP has only one entry across
all rooms (see *Rooms* below): a `wait` in any room moves it there. `match` pops the oldest entry, hands its ip:port to the caller and leaves a sticky `matched` record (the caller's ip:port)
on the waiter's IP. Nothing else: no list, no per-port identity, no record for the matcher.

| Question | Answer |
|---|---|
| Order when several wait | Oldest `wait` first, every time (5 rounds, 2 with IP/port order reversed against arrival order). 20 simultaneous waiters all came back in arrival order, then `match not found`. |
| Matched waiter still in the pool? | No. `match` removes it; a second matcher gets the next waiter or nothing. |
| Re-`wait` after being matched | Works at once. It clears the `matched` record and puts the IP at the back of the queue; the next matcher gets it. |
| Re-`wait` while already waiting | Refreshes, never duplicates: one entry, moved to the back of the queue, port replaced by the latest one sent. |
| `matched` record lifetime | Sticky: still there 150 s later, not consumed by `status`. Cleared only by `wait` or `timeout`. |
| Waiter lifetime, never renewed | Expires between 752 and 902 s, consistent with a 15-minute limit. Single waiters were findable at 60, 130, 200, 330 and 600 s and gone at 1800 s; in a staggered run, ages 153-752 s came back and 902-1352 s did not. Not refreshed by anything but a new `wait`. |
| Same public IP, two ports | Only one is findable: the second `wait` overwrites the first (the latest port wins). `status` and `timeout` carry no port, so they cannot tell the two apart either. |
| Same public IP, two rooms | One entry for the IP across all rooms. A `wait` in room B removes the IP's waiting entry in room A, and also wipes an unread `matched` record there. `status`, `timeout` and `match` are room-scoped and leave the other room alone. |
| `match` with nobody waiting | `{"status":"match not found"}`. Neither `match` nor `status` registers the caller. |
| Can `match` return the caller itself? | Yes. A waiting IP that calls `match` while it is the oldest entry gets its own address (any port), and becomes `matched` to itself. |
| Two `match` calls at once, one waiter | Exactly one gets it, the other gets `match not found`; 3 of 3 races, both requests sent within 1 ms. |
| `timeout` | Removes the waiting entry and any `matched` record; replies `{"status":"cleared"}` even for an IP it never saw. `status` afterwards is clean. |
| Room spelling | `-01` is `invalid input`: gameID must be exactly two characters. |
| Stock rooms 04, 09, 20-26, 35 | `status` for all 205 probe IPs in all ten rooms: `match not found` (2050 requests). `match` was never sent to a stock room, since it would take a real player's waiter. |

**For an always-findable lobby that stays compatible with stock games.**

- Room `-1` is safe: no dial string reaches it, and nothing done there showed up in a stock room.
- "Findable" means "in the queue", and one `match` takes you out. A member stays findable only by
  re-`wait`ing after every match. Re-`wait` wipes the `matched` record, so the member must read `status`
  first, then `wait`. Between the match and the re-`wait` the member is invisible for one `status` poll.
- The matchmaker can introduce a newcomer to one member per `match`, always the longest-waiting one. It
  cannot list a room. A newcomer could enumerate by calling `match` repeatedly (each call pops the next
  member, and each member learns the newcomer from `status`). That churns the whole queue for every arrival
  and grows with the room size. The design that scales to 20 links: the matchmaker introduces a newcomer to
  any one member, and the member list travels in-band over the peer links.
- A member never expires while it re-`wait`s within 15 minutes (every 5 minutes leaves margin); each
  re-`wait` also sends it to the back of the queue, which spreads newcomers across the members.
- One identity per public IP, across all rooms. Two consoles behind one home router cannot both be findable
  through the matchmaker; the second has to be reached in-band or on the LAN. A lobby `wait` in `-1` also
  takes the household out of any stock room it is waiting in (see *Rooms*).
- A member that is waiting must not `match` without a `timeout` first: if it is the oldest entry it gets
  itself (the helper's AUTO mode already times out before it joins).
- Entries outlive their owner for up to about 15 minutes. A crashed helper leaves a ghost at the head of the
  queue, and the next newcomer gets it. Each `match` pops the ghost it was handed, so ghosts clear one per
  arrival. A candidate is only a candidate until HELLO succeeds, and a newcomer should `match` again when a
  candidate does not answer.
- Load: 20 members polling `status` once a second is 20 requests/s against a community server, for a room
  that is usually idle. netlink.py polls every 3 s.

**Per room or global:** measured in *Rooms* below. The entry is global per IP; only `wait` reaches across
rooms.

**Where our code disagrees with the server** (report only; nothing changed):

- `helper/tests/test_e2e.py` `Matchmaker` keeps one waiter per room (a dict keyed by room), pops `matched`
  on `status`, and answers `no opponent` / `waiting` where the server says
  `match not found`. The helper only tests for `found opponent`, `matched` and `waiting for a match`, so it
  is unaffected today, but the fake cannot model a lobby with more than one waiter.
- `sbhelper.py` `_find_run` calls `status` on exit to "consume a match the peer's HELLO beat us to";
  `status` consumes nothing. The following `timeout` does the clearing.
- Replies start with `\r\n` before the JSON. `json.loads` tolerates it.

## Rooms: is one entry per IP per room, or across rooms?

Measured 2026-11-18 13:57 and 13:58 EST, in rooms `-1` and `-2` only (both are two characters and no dial
string reaches either), from 192.0.2.221-242. Run with `rig/mm_probe.py rooms`. Steps 0-5 ran twice with
identical replies; step 6 was added for the second run. Every identity was timed out in both rooms and
status-checked in both afterwards: all clean. All 22 IPs then got `match not found` from `status` in all ten
stock rooms (220 requests). No `wait` or `match` was sent to a stock room.

**Answer: global per IP for waiting, per room for everything else.** The results fit one row per client IP
holding (room, port, state). `wait` upserts that row by IP alone. `match`, `status` and `timeout` select by
(room, IP).

| Step | What happened | Result |
|---|---|---|
| 0 | Y waits in -2; M matches in -1, then in -2 | -1: `match not found`. -2: Y. The queues are separate rooms. |
| 1 | X waits in -1 (port 41001), then in -2 (port 41002) | -1: `match not found`. -2: X:41002. The -2 wait took X out of -1. |
| 2 | The same in reverse order | -2: `match not found`. -1: X:41002. Whichever wait came last wins. |
| 3 | X waits in -1; Y waits in -2; X `match`es in -2 | X gets Y (not itself). X's -1 entry survives: a matcher in -1 then gets X:42001. Y is `matched` in -2 only; X has no record in either room. |
| 4 | X waits in -1; X `timeout`s in -2 | `cleared`, but X is still findable in -1. `timeout` is room-scoped. |
| 5 | X waits in -1, then -2; Z matches X in -2 | X `status`: -1 `match not found`, -2 `matched` to Z. A -1 matcher gets nobody. The record shows only in the room it happened in. |
| 6 | Z matches X in -2; X waits in -1 before reading -2 | X's -2 `matched` record is gone (`match not found`). The -1 wait wiped an unread match in another room. A -1 matcher then gets X:45011. |

**How stock netlink.py uses the matchmaker** (vendored copy in Saturn_NetLink, `netlink/bridge/vendor/netlink.py`).
A stock waiter (`#0NN#`) `wait`s in room NN once and polls `status` about once a second for up to 120 s.
It re-`wait`s only if STUN reports a new address. It `timeout`s when it gives up or connects over TCP. A
stock caller sends one `match` in room NN.

**What this means for the lobby helper on the same public IP.**

- **A lobby `wait` in `-1` breaks a stock wait from that IP.** It moves the household's entry out of room NN.
  The stock waiter never re-registers, so for the rest of its 120 s every caller gets `match not found`.
  If a caller has already matched it and the waiter has not polled yet (up to about 1 s), the `matched`
  record is wiped too: the caller connects to a waiter that never hears the RING.
- **A stock `wait` silently removes the lobby entry.** The helper cannot see this from the matchmaker:
  `status` in `-1` says `match not found` both while waiting and after the move. It has to learn it from
  the daemon.
- **Harmless across rooms:** a stock `match` (calling), any `status`, any `timeout`. A lobby `match` or
  `timeout` in `-1` does not touch a stock row in NN, and the reverse also holds. A lobby match never
  shows up in a stock-room `status`, so it cannot make a stock waiter RING.
- **What the helper must do:** never send `wait` in `-1` while the local Saturn is in a stock session
  (the daemon is dialling or waiting on `#0NN#`, or connected), and never in the ~1 s before that state
  becomes visible to the helper. When a stock session starts, send `timeout` in `-1`. That is safe for the
  stock row, and it stops lobby newcomers being handed a member whose modem is busy (a stock *call* does not
  move the lobby entry, so without it the member stays findable). When the stock session ends, `wait` in
  `-1` again to rejoin.
- **Remaining risk this cannot fix:** a second device on the same public IP (a DreamPi or PC NetLink in the
  same house) that the helper cannot see. Any lobby `wait` that lands during that device's 120 s stock
  wait breaks it, and nothing in the API shows a waiting row in another room. Exposure is the number of
  lobby re-`wait`s, so the helper should re-`wait` only when it must (after its own match, and once per
  ~5-10 minutes for the 15-minute expiry), never on a timer measured in seconds.

```
# start rooms 2026-11-18 13:58:33 EST   (second run; cleanup lines omitted, all cleared/clean)
# rooms0: are the queues separate at all?
   0.00  wait    -2  192.0.2.221:40001  Y wait -2                               -> {"status":"waiting for a match"}
   0.66  match   -1  192.0.2.222:40002  M match -1                              -> {"status":"match not found"}
   1.28  match   -2  192.0.2.222:40002  M match -2                              -> {"status":"found opponent","opponent ip_address":["192000002221",40001]}
# rooms1: X waits in -1 (port 1), then in -2 (port 2)
   6.78  wait    -1  192.0.2.226:41001  X wait -1 port 41001                    -> {"status":"waiting for a match"}
   7.40  wait    -2  192.0.2.226:41002  X wait -2 port 41002                    -> {"status":"waiting for a match"}
   8.01  status  -1  192.0.2.226        X status -1                             -> {"status":"match not found","opponent ip_address":"None"}
   8.62  status  -2  192.0.2.226        X status -2                             -> {"status":"match not found","opponent ip_address":"None"}
   9.23  match   -1  192.0.2.227:40101  M1 match -1 (X still there?)            -> {"status":"match not found"}
   9.84  match   -2  192.0.2.228:40201  M2 match -2                             -> {"status":"found opponent","opponent ip_address":["192000002226",41002]}
  10.46  status  -1  192.0.2.226        X status -1 after both                  -> {"status":"match not found","opponent ip_address":"None"}
  11.08  status  -2  192.0.2.226        X status -2 after both                  -> {"status":"matched","opponent ip_address":["192000002228",40201]}
# rooms2: X waits in -2 (port 1), then in -1 (port 2)
  19.05  wait    -2  192.0.2.229:41001  X wait -2 port 41001                    -> {"status":"waiting for a match"}
  19.67  wait    -1  192.0.2.229:41002  X wait -1 port 41002                    -> {"status":"waiting for a match"}
  20.28  status  -2  192.0.2.229        X status -2                             -> {"status":"match not found","opponent ip_address":"None"}
  20.89  status  -1  192.0.2.229        X status -1                             -> {"status":"match not found","opponent ip_address":"None"}
  21.51  match   -2  192.0.2.230:40102  M1 match -2 (X still there?)            -> {"status":"match not found"}
  22.14  match   -1  192.0.2.231:40202  M2 match -1                             -> {"status":"found opponent","opponent ip_address":["192000002229",41002]}
  22.76  status  -2  192.0.2.229        X status -2 after both                  -> {"status":"match not found","opponent ip_address":"None"}
  23.39  status  -1  192.0.2.229        X status -1 after both                  -> {"status":"matched","opponent ip_address":["192000002231",40202]}
# rooms3: X waits in -1; Y waits in -2; X matches in -2
  31.37  wait    -1  192.0.2.232:42001  X wait -1                               -> {"status":"waiting for a match"}
  31.96  wait    -2  192.0.2.233:42002  Y wait -2                               -> {"status":"waiting for a match"}
  32.57  match   -2  192.0.2.232:42011  X match -2 port 42011                   -> {"status":"found opponent","opponent ip_address":["192000002233",42002]}
  33.19  status  -1  192.0.2.232        X status -1                             -> {"status":"match not found","opponent ip_address":"None"}
  33.80  status  -2  192.0.2.232        X status -2                             -> {"status":"match not found","opponent ip_address":"None"}
  34.43  status  -1  192.0.2.233        Y status -1                             -> {"status":"match not found","opponent ip_address":"None"}
  35.04  status  -2  192.0.2.233        Y status -2                             -> {"status":"matched","opponent ip_address":["192000002232",42011]}
  35.66  match   -1  192.0.2.234:42003  M match -1 (X's -1 entry survived?)     -> {"status":"found opponent","opponent ip_address":["192000002232",42001]}
# rooms4: X waits in -1; X times out in -2
  43.65  wait    -1  192.0.2.235:43001  X wait -1                               -> {"status":"waiting for a match"}
  44.26  timeout -2  192.0.2.235        X timeout -2                            -> {"status":"cleared"}
  44.87  status  -1  192.0.2.235        X status -1                             -> {"status":"match not found","opponent ip_address":"None"}
  45.48  match   -1  192.0.2.236:43002  M match -1 (X survived a -2 timeout?)   -> {"status":"found opponent","opponent ip_address":["192000002235",43001]}
# rooms5: X waits in -1 and -2; Z matches X in -2; X's status in each room
  50.98  wait    -1  192.0.2.237:44001  X wait -1 port 44001                    -> {"status":"waiting for a match"}
  51.60  wait    -2  192.0.2.237:44011  X wait -2 port 44011                    -> {"status":"waiting for a match"}
  52.21  match   -2  192.0.2.238:44002  Z match -2                              -> {"status":"found opponent","opponent ip_address":["192000002237",44011]}
  52.82  status  -1  192.0.2.237        X status -1                             -> {"status":"match not found","opponent ip_address":"None"}
  53.44  status  -2  192.0.2.237        X status -2                             -> {"status":"matched","opponent ip_address":["192000002238",44002]}
  54.05  match   -1  192.0.2.239:44003  M match -1 (X still waiting in -1?)     -> {"status":"match not found"}
  54.67  status  -1  192.0.2.237        X status -1 after M                     -> {"status":"match not found","opponent ip_address":"None"}
  55.29  status  -2  192.0.2.237        X status -2 after M                     -> {"status":"matched","opponent ip_address":["192000002238",44002]}
# rooms6: Z matches X in -2; X waits in -1 before reading -2
  63.21  wait    -2  192.0.2.240:45001  X wait -2                               -> {"status":"waiting for a match"}
  63.82  match   -2  192.0.2.241:45002  Z match -2                              -> {"status":"found opponent","opponent ip_address":["192000002240",45001]}
  64.44  wait    -1  192.0.2.240:45011  X wait -1, -2 record unread             -> {"status":"waiting for a match"}
  65.05  status  -2  192.0.2.240        X status -2 (still matched to Z?)       -> {"status":"match not found","opponent ip_address":"None"}
  65.70  status  -1  192.0.2.240        X status -1                             -> {"status":"match not found","opponent ip_address":"None"}
  66.32  match   -1  192.0.2.242:45003  M match -1                              -> {"status":"found opponent","opponent ip_address":["192000002240",45011]}
  66.94  status  -2  192.0.2.240        X status -2 after M                     -> {"status":"match not found","opponent ip_address":"None"}
```

All 445 requests in these runs (both `rooms` runs plus the stock check) were HTTP 200 and took 87-228 ms, median 108 ms.

## Raw evidence

Times are seconds from the start of each run. Cleanup lines are omitted: every `timeout` answered
`{"status":"cleared"}` and every check after it answered `{"status":"match not found","opponent
ip_address":"None"}`. All replies were HTTP 200 (the race requests were logged without the code; their bodies parsed). 466
requests took 82-945 ms, median 106 ms.

```
# start empty 2026-11-18 10:18:30 EST
   0.00  match   192.0.2.101:36101     E match, empty room  -> {"status":"match not found"}
# E got None
   1.45  status  192.0.2.101           E status after its own empty match  -> {"status":"match not found","opponent ip_address":"None"}
   2.05  match   192.0.2.102:36102     F match (finds E if match registered E)  -> {"status":"match not found"}
# F got None
   2.66  status  192.0.2.103           G status, never registered  -> {"status":"match not found","opponent ip_address":"None"}
   3.29  match   192.0.2.104:36104     H match (finds G if status registered G)  -> {"status":"match not found"}
# H got None
# start rewait 2026-11-18 10:18:44 EST
   0.00  wait    192.0.2.11:31001      A wait  -> {"status":"waiting for a match"}
   0.60  status  192.0.2.11            A status before  -> {"status":"match not found","opponent ip_address":"None"}
   1.20  match   192.0.2.12:31002      B match  -> {"status":"found opponent","opponent ip_address":["192000002011",31001]}
# B got 192.0.2.11:31001
   1.82  status  192.0.2.11            A status after B  -> {"status":"matched","opponent ip_address":["192000002012",31002]}
   2.43  status  192.0.2.11            A status again (is matched sticky?)  -> {"status":"matched","opponent ip_address":["192000002012",31002]}
   3.06  wait    192.0.2.11:31001      A re-wait  -> {"status":"waiting for a match"}
   3.67  status  192.0.2.11            A status after re-wait (did wait clear matched?)  -> {"status":"match not found","opponent ip_address":"None"}
   4.27  match   192.0.2.13:31003      C match  -> {"status":"found opponent","opponent ip_address":["192000002011",31001]}
# C got 192.0.2.11:31001
   4.91  status  192.0.2.11            A status after C  -> {"status":"matched","opponent ip_address":["192000002013",31003]}
   5.53  match   192.0.2.12:31002      B match again  -> {"status":"match not found"}
# B (second) got None
# start order 2026-11-18 10:18:59 EST
# round 0: waiters A=192.0.2.20 B=192.0.2.21 C=192.0.2.22
   0.00  wait    192.0.2.20:32000      r0 A wait  -> {"status":"waiting for a match"}
   1.12  wait    192.0.2.21:32001      r0 B wait  -> {"status":"waiting for a match"}
   2.26  wait    192.0.2.22:32002      r0 C wait  -> {"status":"waiting for a match"}
   3.38  match   192.0.2.25:32005      r0 D match  -> {"status":"found opponent","opponent ip_address":["192000002020",32000]}
# r0 D got 192.0.2.20:32000
   3.99  match   192.0.2.26:32006      r0 E match  -> {"status":"found opponent","opponent ip_address":["192000002021",32001]}
# r0 E got 192.0.2.21:32001
   4.62  match   192.0.2.27:32007      r0 F match  -> {"status":"found opponent","opponent ip_address":["192000002022",32002]}
# r0 F got 192.0.2.22:32002
   5.24  match   192.0.2.28:32008      r0 G match  -> {"status":"match not found"}
# r0 G got None
   5.87  status  192.0.2.20            r0 A status  -> {"status":"matched","opponent ip_address":["192000002025",32005]}
   6.48  status  192.0.2.21            r0 B status  -> {"status":"matched","opponent ip_address":["192000002026",32006]}
   7.10  status  192.0.2.22            r0 C status  -> {"status":"matched","opponent ip_address":["192000002027",32007]}
# round 1: waiters A=192.0.2.30 B=192.0.2.31 C=192.0.2.32
  16.24  wait    192.0.2.30:32010      r1 A wait  -> {"status":"waiting for a match"}
  17.36  wait    192.0.2.31:32011      r1 B wait  -> {"status":"waiting for a match"}
  18.47  wait    192.0.2.32:32012      r1 C wait  -> {"status":"waiting for a match"}
  19.59  match   192.0.2.35:32015      r1 D match  -> {"status":"found opponent","opponent ip_address":["192000002030",32010]}
# r1 D got 192.0.2.30:32010
  20.20  match   192.0.2.36:32016      r1 E match  -> {"status":"found opponent","opponent ip_address":["192000002031",32011]}
# r1 E got 192.0.2.31:32011
  20.83  match   192.0.2.37:32017      r1 F match  -> {"status":"found opponent","opponent ip_address":["192000002032",32012]}
# r1 F got 192.0.2.32:32012
  21.46  match   192.0.2.38:32018      r1 G match  -> {"status":"match not found"}
# r1 G got None
  22.07  status  192.0.2.30            r1 A status  -> {"status":"matched","opponent ip_address":["192000002035",32015]}
  22.69  status  192.0.2.31            r1 B status  -> {"status":"matched","opponent ip_address":["192000002036",32016]}
  23.30  status  192.0.2.32            r1 C status  -> {"status":"matched","opponent ip_address":["192000002037",32017]}
# round 2: waiters A=192.0.2.40 B=192.0.2.41 C=192.0.2.42
  32.44  wait    192.0.2.40:32020      r2 A wait  -> {"status":"waiting for a match"}
  33.56  wait    192.0.2.41:32021      r2 B wait  -> {"status":"waiting for a match"}
  34.67  wait    192.0.2.42:32022      r2 C wait  -> {"status":"waiting for a match"}
  35.79  match   192.0.2.45:32025      r2 D match  -> {"status":"found opponent","opponent ip_address":["192000002040",32020]}
# r2 D got 192.0.2.40:32020
  36.40  match   192.0.2.46:32026      r2 E match  -> {"status":"found opponent","opponent ip_address":["192000002041",32021]}
# r2 E got 192.0.2.41:32021
  37.02  match   192.0.2.47:32027      r2 F match  -> {"status":"found opponent","opponent ip_address":["192000002042",32022]}
# r2 F got 192.0.2.42:32022
  37.66  match   192.0.2.48:32028      r2 G match  -> {"status":"match not found"}
# r2 G got None
  38.26  status  192.0.2.40            r2 A status  -> {"status":"matched","opponent ip_address":["192000002045",32025]}
  38.89  status  192.0.2.41            r2 B status  -> {"status":"matched","opponent ip_address":["192000002046",32026]}
  39.50  status  192.0.2.42            r2 C status  -> {"status":"matched","opponent ip_address":["192000002047",32027]}
# start order-rev 2026-11-18 10:19:59 EST
# round 0: waiters A=192.0.2.22 B=192.0.2.21 C=192.0.2.20
   0.00  wait    192.0.2.22:32002      r0 A wait  -> {"status":"waiting for a match"}
   1.11  wait    192.0.2.21:32001      r0 B wait  -> {"status":"waiting for a match"}
   2.22  wait    192.0.2.20:32000      r0 C wait  -> {"status":"waiting for a match"}
   3.33  match   192.0.2.25:32005      r0 D match  -> {"status":"found opponent","opponent ip_address":["192000002022",32002]}
# r0 D got 192.0.2.22:32002
   3.95  match   192.0.2.26:32006      r0 E match  -> {"status":"found opponent","opponent ip_address":["192000002021",32001]}
# r0 E got 192.0.2.21:32001
   4.56  match   192.0.2.27:32007      r0 F match  -> {"status":"found opponent","opponent ip_address":["192000002020",32000]}
# r0 F got 192.0.2.20:32000
   5.18  match   192.0.2.28:32008      r0 G match  -> {"status":"match not found"}
# r0 G got None
   5.81  status  192.0.2.22            r0 A status  -> {"status":"matched","opponent ip_address":["192000002025",32005]}
   6.44  status  192.0.2.21            r0 B status  -> {"status":"matched","opponent ip_address":["192000002026",32006]}
   7.05  status  192.0.2.20            r0 C status  -> {"status":"matched","opponent ip_address":["192000002027",32007]}
# round 1: waiters A=192.0.2.32 B=192.0.2.31 C=192.0.2.30
  16.25  wait    192.0.2.32:32012      r1 A wait  -> {"status":"waiting for a match"}
  17.37  wait    192.0.2.31:32011      r1 B wait  -> {"status":"waiting for a match"}
  18.49  wait    192.0.2.30:32010      r1 C wait  -> {"status":"waiting for a match"}
  19.60  match   192.0.2.35:32015      r1 D match  -> {"status":"found opponent","opponent ip_address":["192000002032",32012]}
# r1 D got 192.0.2.32:32012
  20.21  match   192.0.2.36:32016      r1 E match  -> {"status":"found opponent","opponent ip_address":["192000002031",32011]}
# r1 E got 192.0.2.31:32011
  20.83  match   192.0.2.37:32017      r1 F match  -> {"status":"found opponent","opponent ip_address":["192000002030",32010]}
# r1 F got 192.0.2.30:32010
  21.44  match   192.0.2.38:32018      r1 G match  -> {"status":"match not found"}
# r1 G got None
  22.05  status  192.0.2.32            r1 A status  -> {"status":"matched","opponent ip_address":["192000002035",32015]}
  22.66  status  192.0.2.31            r1 B status  -> {"status":"matched","opponent ip_address":["192000002036",32016]}
  23.28  status  192.0.2.30            r1 C status  -> {"status":"matched","opponent ip_address":["192000002037",32017]}
# start dup 2026-11-18 10:20:31 EST
   0.00  wait    192.0.2.91:34001      A wait  -> {"status":"waiting for a match"}
   0.59  wait    192.0.2.91:34001      A wait again, same port  -> {"status":"waiting for a match"}
   1.19  match   192.0.2.92:34002      M1 match  -> {"status":"found opponent","opponent ip_address":["192000002091",34001]}
# M1 got 192.0.2.91:34001
   1.81  match   192.0.2.93:34003      M2 match (a duplicate would answer here)  -> {"status":"match not found"}
# M2 got None
   2.43  wait    192.0.2.91:34001      A wait port 34001  -> {"status":"waiting for a match"}
   3.05  wait    192.0.2.91:34011      A wait port 34011 (same IP, new port)  -> {"status":"waiting for a match"}
   3.68  match   192.0.2.94:34004      M3 match  -> {"status":"found opponent","opponent ip_address":["192000002091",34011]}
# M3 got 192.0.2.91:34011 (newest port wins = overwrite)
   4.29  match   192.0.2.93:34003      M2 match again  -> {"status":"match not found"}
# M2 again got None
   4.91  timeout 192.0.2.91            A timeout  -> {"status":"cleared"}
   5.51  wait    192.0.2.91:34001      A wait (first in queue)  -> {"status":"waiting for a match"}
   6.63  wait    192.0.2.95:34005      B wait (second)  -> {"status":"waiting for a match"}
   7.74  wait    192.0.2.91:34001      A wait again (to the back, or keeps its place?)  -> {"status":"waiting for a match"}
   8.34  match   192.0.2.92:34002      M1 match  -> {"status":"found opponent","opponent ip_address":["192000002095",34005]}
# M1 got 192.0.2.95:34005 (B = re-wait requeues at the back)
# start sameip 2026-11-18 10:20:52 EST
   0.00  wait    198.51.100.7:35001    X wait  -> {"status":"waiting for a match"}
   0.61  wait    198.51.100.7:35002    Y wait (same IP)  -> {"status":"waiting for a match"}
   1.21  match   198.51.100.21:35101   M1 match  -> {"status":"found opponent","opponent ip_address":["198051100007",35002]}
# M1 got 198.51.100.7:35002
   1.81  status  198.51.100.7          shared-IP status  -> {"status":"matched","opponent ip_address":["198051100021",35101]}
   2.42  match   198.51.100.22:35102   M2 match  -> {"status":"match not found"}
# M2 got None
# start race 2026-11-18 10:20:59 EST
   0.00  wait    192.0.2.110:37000     race0 W wait  -> {"status":"waiting for a match"}
   0.71  match   192.0.2.130:37200     race0 Q match  -> {"status":"found opponent","opponent ip_address":["192000002110",37000]}
   0.70  match   192.0.2.120:37100     race0 P match  -> {"status":"match not found"}
# race0 P got None, Q got 192.0.2.110:37000
   0.82  status  192.0.2.110           race0 W status  -> {"status":"matched","opponent ip_address":["192000002130",37200]}
   5.60  wait    192.0.2.111:37001     race1 W wait  -> {"status":"waiting for a match"}
   6.30  match   192.0.2.131:37201     race1 Q match  -> {"status":"found opponent","opponent ip_address":["192000002111",37001]}
   6.30  match   192.0.2.121:37101     race1 P match  -> {"status":"match not found"}
# race1 P got None, Q got 192.0.2.111:37001
   6.42  status  192.0.2.111           race1 W status  -> {"status":"matched","opponent ip_address":["192000002131",37201]}
  11.20  wait    192.0.2.112:37002     race2 W wait  -> {"status":"waiting for a match"}
  11.91  match   192.0.2.132:37202     race2 Q match  -> {"status":"found opponent","opponent ip_address":["192000002112",37002]}
  11.91  match   192.0.2.122:37102     race2 P match  -> {"status":"match not found"}
# race2 P got None, Q got 192.0.2.112:37002
  12.02  status  192.0.2.112           race2 W status  -> {"status":"matched","opponent ip_address":["192000002132",37202]}
# start misc 2026-11-18 10:21:26 EST
   0.00  wait    192.0.2.141:38001     A wait  -> {"status":"waiting for a match"}
   0.61  match   192.0.2.142:38002     B match  -> {"status":"found opponent","opponent ip_address":["192000002141",38001]}
   1.22  timeout 192.0.2.141           A timeout while matched  -> {"status":"cleared"}
   1.85  status  192.0.2.141           A status after timeout (clean?)  -> {"status":"match not found","opponent ip_address":"None"}
   2.46  match   192.0.2.143:38003     C match after A timeout  -> {"status":"match not found"}
# C got None
   3.07  wait    192.0.2.144:38004     D wait  -> {"status":"waiting for a match"}
   3.68  match   192.0.2.145:38005     E match  -> {"status":"found opponent","opponent ip_address":["192000002144",38004]}
   4.30  status  192.0.2.144           D status (matched)  -> {"status":"matched","opponent ip_address":["192000002145",38005]}
 154.39  status  192.0.2.144           D status 150s later, never acknowledged (does matched expire?)  -> {"status":"matched","opponent ip_address":["192000002145",38005]}
 155.07  status  192.0.2.142           B status: does the matcher also get a record?  -> {"status":"match not found","opponent ip_address":"None"}
 155.69  status  192.0.2.145           E status: does the matcher also get a record?  -> {"status":"match not found","opponent ip_address":"None"}
 156.31  wait    192.0.2.146:38006    room=-01  F wait room -01  -> {"status":"invalid input"}
 156.93  match   192.0.2.147:38007     G match room -1 (is -01 the same room?)  -> {"status":"match not found"}
# G got None
 157.55  timeout 192.0.2.146          room=-01  F timeout room -01  -> {"status":"invalid input"}
# start lifetime 2026-11-18 10:24:13 EST
   0.00  wait    192.0.2.60:33000      life0 wait (age 60s)  -> {"status":"waiting for a match"}
  60.11  match   192.0.2.80:33100      life0 match after 60s  -> {"status":"found opponent","opponent ip_address":["192000002060",33000]}
# after 60s: 192.0.2.60:33000
  63.24  wait    192.0.2.61:33001      life1 wait (age 130s)  -> {"status":"waiting for a match"}
 193.37  match   192.0.2.81:33101      life1 match after 130s  -> {"status":"found opponent","opponent ip_address":["192000002061",33001]}
# after 130s: 192.0.2.61:33001
 196.52  wait    192.0.2.62:33002      life2 wait (age 200s)  -> {"status":"waiting for a match"}
 396.64  match   192.0.2.82:33102      life2 match after 200s  -> {"status":"found opponent","opponent ip_address":["192000002062",33002]}
# after 200s: 192.0.2.62:33002
 400.41  wait    192.0.2.63:33003      life3 wait (age 330s)  -> {"status":"waiting for a match"}
 730.53  match   192.0.2.83:33103      life3 match after 330s  -> {"status":"found opponent","opponent ip_address":["192000002063",33003]}
# after 330s: 192.0.2.63:33003
 733.78  wait    192.0.2.64:33004      life4 wait (age 600s)  -> {"status":"waiting for a match"}
1333.90  match   192.0.2.84:33104      life4 match after 600s  -> {"status":"found opponent","opponent ip_address":["192000002064",33004]}
# after 600s: 192.0.2.64:33004
# start pool 2026-11-18 10:46:56 EST
   0.00  wait    198.51.100.100:39200  pool W0 wait  -> {"status":"waiting for a match"}
   0.62  wait    198.51.100.101:39201  pool W1 wait  -> {"status":"waiting for a match"}
   1.24  wait    198.51.100.102:39202  pool W2 wait  -> {"status":"waiting for a match"}
   1.87  wait    198.51.100.103:39203  pool W3 wait  -> {"status":"waiting for a match"}
   2.47  wait    198.51.100.104:39204  pool W4 wait  -> {"status":"waiting for a match"}
   3.07  wait    198.51.100.105:39205  pool W5 wait  -> {"status":"waiting for a match"}
   3.69  wait    198.51.100.106:39206  pool W6 wait  -> {"status":"waiting for a match"}
   4.30  wait    198.51.100.107:39207  pool W7 wait  -> {"status":"waiting for a match"}
   4.91  wait    198.51.100.108:39208  pool W8 wait  -> {"status":"waiting for a match"}
   5.53  wait    198.51.100.109:39209  pool W9 wait  -> {"status":"waiting for a match"}
   6.16  wait    198.51.100.110:39210  pool W10 wait  -> {"status":"waiting for a match"}
   6.77  wait    198.51.100.111:39211  pool W11 wait  -> {"status":"waiting for a match"}
   7.39  wait    198.51.100.112:39212  pool W12 wait  -> {"status":"waiting for a match"}
   7.99  wait    198.51.100.113:39213  pool W13 wait  -> {"status":"waiting for a match"}
   8.59  wait    198.51.100.114:39214  pool W14 wait  -> {"status":"waiting for a match"}
   9.21  wait    198.51.100.115:39215  pool W15 wait  -> {"status":"waiting for a match"}
   9.82  wait    198.51.100.116:39216  pool W16 wait  -> {"status":"waiting for a match"}
  10.43  wait    198.51.100.117:39217  pool W17 wait  -> {"status":"waiting for a match"}
  11.04  wait    198.51.100.118:39218  pool W18 wait  -> {"status":"waiting for a match"}
  11.65  wait    198.51.100.119:39219  pool W19 wait  -> {"status":"waiting for a match"}
  12.27  match   198.51.100.150:39300  pool M0 match  -> {"status":"found opponent","opponent ip_address":["198051100100",39200]}
  12.89  match   198.51.100.151:39301  pool M1 match  -> {"status":"found opponent","opponent ip_address":["198051100101",39201]}
  13.49  match   198.51.100.152:39302  pool M2 match  -> {"status":"found opponent","opponent ip_address":["198051100102",39202]}
  14.19  match   198.51.100.153:39303  pool M3 match  -> {"status":"found opponent","opponent ip_address":["198051100103",39203]}
  14.80  match   198.51.100.154:39304  pool M4 match  -> {"status":"found opponent","opponent ip_address":["198051100104",39204]}
  15.42  match   198.51.100.155:39305  pool M5 match  -> {"status":"found opponent","opponent ip_address":["198051100105",39205]}
  16.04  match   198.51.100.156:39306  pool M6 match  -> {"status":"found opponent","opponent ip_address":["198051100106",39206]}
  16.65  match   198.51.100.157:39307  pool M7 match  -> {"status":"found opponent","opponent ip_address":["198051100107",39207]}
  17.27  match   198.51.100.158:39308  pool M8 match  -> {"status":"found opponent","opponent ip_address":["198051100108",39208]}
  17.87  match   198.51.100.159:39309  pool M9 match  -> {"status":"found opponent","opponent ip_address":["198051100109",39209]}
  18.48  match   198.51.100.160:39310  pool M10 match  -> {"status":"found opponent","opponent ip_address":["198051100110",39210]}
  19.10  match   198.51.100.161:39311  pool M11 match  -> {"status":"found opponent","opponent ip_address":["198051100111",39211]}
  19.72  match   198.51.100.162:39312  pool M12 match  -> {"status":"found opponent","opponent ip_address":["198051100112",39212]}
  20.32  match   198.51.100.163:39313  pool M13 match  -> {"status":"found opponent","opponent ip_address":["198051100113",39213]}
  20.93  match   198.51.100.164:39314  pool M14 match  -> {"status":"found opponent","opponent ip_address":["198051100114",39214]}
  21.54  match   198.51.100.165:39315  pool M15 match  -> {"status":"found opponent","opponent ip_address":["198051100115",39215]}
  22.16  match   198.51.100.166:39316  pool M16 match  -> {"status":"found opponent","opponent ip_address":["198051100116",39216]}
  22.78  match   198.51.100.167:39317  pool M17 match  -> {"status":"found opponent","opponent ip_address":["198051100117",39217]}
  23.40  match   198.51.100.168:39318  pool M18 match  -> {"status":"found opponent","opponent ip_address":["198051100118",39218]}
  24.02  match   198.51.100.169:39319  pool M19 match  -> {"status":"found opponent","opponent ip_address":["198051100119",39219]}
  24.64  match   198.51.100.170:39320  pool M20 match  -> {"status":"match not found"}
# pool: all 20 back in arrival order, then nobody
# start lifetime 2026-11-18 10:48:18 EST
   0.00  wait    192.0.2.60:33000      life0 wait (age 1800s)  -> {"status":"waiting for a match"}
1800.14  match   192.0.2.80:33100      life0 match after 1800s  -> {"status":"match not found"}
# after 1800s: None
# start self 2026-11-18 11:18:38 EST
   0.00  wait    198.51.100.171:39401  A wait (only waiter)  -> {"status":"waiting for a match"}
   0.61  match   198.51.100.171:39401  A match, same IP and port  -> {"status":"found opponent","opponent ip_address":["198051100171",39401]}
# A alone got 198.51.100.171:39401
   1.23  status  198.51.100.171        A status  -> {"status":"matched","opponent ip_address":["198051100171",39401]}
   1.84  wait    198.51.100.171:39401  A wait  -> {"status":"waiting for a match"}
   2.45  match   198.51.100.171:39411  A match, same IP, other port  -> {"status":"found opponent","opponent ip_address":["198051100171",39401]}
# A (other port) got 198.51.100.171:39401
   3.08  wait    198.51.100.171:39401  A wait  -> {"status":"waiting for a match"}
   4.19  wait    198.51.100.172:39402  B wait  -> {"status":"waiting for a match"}
   4.80  match   198.51.100.171:39401  A match with A oldest, B behind  -> {"status":"found opponent","opponent ip_address":["198051100171",39401]}
# A with B behind got 198.51.100.171:39401
   5.41  status  198.51.100.172        B status  -> {"status":"match not found","opponent ip_address":"None"}
# start stagger 2026-11-18 11:19:00 EST
   0.00  wait    192.0.2.170:33200     stagger W0 wait  -> {"status":"waiting for a match"}
 150.11  wait    192.0.2.171:33201     stagger W1 wait  -> {"status":"waiting for a match"}
 300.29  wait    192.0.2.172:33202     stagger W2 wait  -> {"status":"waiting for a match"}
 451.18  wait    192.0.2.173:33203     stagger W3 wait  -> {"status":"waiting for a match"}
 602.15  wait    192.0.2.174:33204     stagger W4 wait  -> {"status":"waiting for a match"}
 752.33  wait    192.0.2.175:33205     stagger W5 wait  -> {"status":"waiting for a match"}
 903.21  wait    192.0.2.176:33206     stagger W6 wait  -> {"status":"waiting for a match"}
1053.40  wait    192.0.2.177:33207     stagger W7 wait  -> {"status":"waiting for a match"}
1203.57  wait    192.0.2.178:33208     stagger W8 wait  -> {"status":"waiting for a match"}
1354.40  match   192.0.2.200:33300     stagger M0 match  -> {"status":"found opponent","opponent ip_address":["192000002174",33204]}
# alive: W4, age 752s
1355.08  match   192.0.2.201:33301     stagger M1 match  -> {"status":"found opponent","opponent ip_address":["192000002175",33205]}
# alive: W5, age 602s
1355.69  match   192.0.2.202:33302     stagger M2 match  -> {"status":"found opponent","opponent ip_address":["192000002176",33206]}
# alive: W6, age 452s
1356.29  match   192.0.2.203:33303     stagger M3 match  -> {"status":"found opponent","opponent ip_address":["192000002177",33207]}
# alive: W7, age 303s
1356.92  match   192.0.2.204:33304     stagger M4 match  -> {"status":"found opponent","opponent ip_address":["192000002178",33208]}
# alive: W8, age 153s
1357.53  match   192.0.2.205:33305     stagger M5 match  -> {"status":"match not found"}
# waiters not returned are expired; ages at registration-order index: oldest first
```
