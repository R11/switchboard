# XBAND OS to game hand-over: the contract (Die Hard Arcade XBAND H7)

Binaries: H7 Track 01 (md5 11e8643b0b4f05ddc0f5e170d8e1f33a). Addresses are
H7's; the boot chain files (IP, `0`=LOADER.BIN, FLD_KNL.BIN) are byte-identical
to Sega's 1996 XBAND developer release (`reference/.../NETLINK/H2H/library`),
whose XBLIB.DOC/XBANDLIB.H define the library side.

## Boot chain

| step | code | loads / does |
|---|---|---|
| BIOS | system-area IP | `0` (LOADER) to 0x00280000 |
| LOADER | 0x00280548 | `XBAND/XBAND.BIN` to 0x06006000, `jsr 0x06006002` (r4 = arg). No modem: runs the game locally (record type 0) |
| XBAND OS | 0x06027904 | call, peer exchange, then builds the record and launches |
| launcher | 0x060A34EC | IP to 0x06002000, FLD_KNL to 0x00200000, enters the game IP |
| game IP + FLD_KNL | | first file of the game directory (`RALLY/0`) to 0x06009000, jump |
| H7 attach stub | 0x06009000 | reads the record, relocates driver and game, `jmp 0x06004000` |

## What XBAND OS leaves (0x06027904, 0x060A34EC)

1. `GAMEINFO/XBLIBNET.BIN` loaded at 0x06002F00 (dispatch table at 0x06002F80).
2. Session record, the first 0x80 bytes of the library (memset 0, then copied):

| off | size | value (stock run, both peers) | read by |
|---|---|---|---|
| 0x00 | 4 | random seed (0x000000C8 on both) | XBGetRandomSeed only; H7 does not call it |
| 0x04 | 4 | GameID from GAMEINFO (0x00010004) | XBNetworkGameOver results |
| 0x08-0x18 | | 0 | |
| 0x1C | 4 | master: ptr to dial command `ATS91=15S92=15DT#123#\r`; slave: 0 | driver redial after carrier loss |
| 0x20 | 4 | 0x06002F30, local name | XBLocalPlayerName |
| 0x24 | 4 | ptr to remote name, after local name | XBRemotePlayerName |
| 0x28 | 1 | 2 = network game | XBInitXBAND return; stub requires 2 |
| 0x29 | 1 | 1 = local is master (dialler), 0 = slave | XBLocalIsMaster; stub requires 0 or 1 |
| 0x2A | 1 | 1 = hang up in XBReadyToExit | |
| 0x2B | 1 | 4 = redial attempts | driver |
| 0x2C | 4 | ptr to the role's modem init line (`AT...X1\r`; wait: `AT...X3DT#023#\r`) | driver re-answer |
| 0x30 | | local name, NUL, remote name, NUL (`New Player`) | |

   XBAND OS keeps the two command strings in its low-RAM heap
   (0x002E2D0F-0x002E2FA5); they survive FLD_KNL and the game load.
3. Dispatch entries 1..5 (until the first zero entry) overwritten with entry 0,
   so the XOS-simulation calls do nothing.
4. SYS_CHGSCUIM(and 0xFFFFFFFF, or 0xFFFF): every SCU source masked. SR = 0xF0.
   Slot 0x06000300 cleared for vectors 0x40, 0x41, 0x42, 0x4D; slot 0x06000310
   cleared for 4..31.
5. The UART is NOT retired: at record time IER=0D, LCR=13, MCR=0B, call
   online (A-Bus masked at the SCU, so no interrupt is taken).
6. Launch: game IP file to 0x06002000; IP[0..0xFF] to 0x06000C00;
   IP[0xE0..0xFF] to 0x060002A0; 0x06000CCC=1, 0x06000CCD=XBMAP track,
   0x06000CCE=(u16) directory FID of the game dir (7 = `RALLY`, its index in
   root-directory record order counting `.` and `..`); FLD_KNL.BIN to
   0x00200000; `*(u32*)0x06002270 = 0x00200000`; r15 = 0x06002000;
   `jsr 0x06002100`.

## What the H7 patch reads at attach (stub 0x06009000)

- Copies 0x06002F00..0x06002F7F to scratch; halts unless +0x28 == 2 and
  +0x29 <= 1.
- +0x1C and +0x2C: if non-zero, must point into 0x06000000-0x060FFFFF or
  0x00200000-0x002FFFFF at a NUL-terminated string shorter than 0x80; copied to
  0x060D2600 / 0x060D2680 and the pointers rewritten. Otherwise it halts.
- Copies the 0x80-byte record over the head of its own relocated XBLIBNET at
  0x060CF900 and relocates +0x1C..+0x2C pointers that point into
  0x06002F00..0x060050AF (the two name pointers).
- Nothing else from XBAND OS: the rest of the live XBLIB at 0x06002F00 is
  overwritten by the stub's own copy. Slave stack word 0x060002AC is forced to
  0x06001000.
- The driver (`XBInitXBAND`) re-initialises the UART itself: IER 0, FIFO
  reset, 14400 bps, MCR 03. It needs the call online, nothing more from the UART.
- The patch's adapter reads only +0x28 and +0x29 directly. No caller of
  XBGetRandomSeed or the name accessors exists in the adapter.

## What the ~30 s exchange is

Between the two XBAND OS instances it is PPP (LCP 0xC021, IPCP 0x8021) and
then TCP/IP. It produces the remote name, the seed and the versus screen. The
H7 patch needs none of it: role comes from who dialled, and the game's own
NEGOTIATING (a/b/c... echo, 11-byte peer test) runs on the raw link after the
driver's UART reset. A replacement needs only a carrier and the record.

Interop with a stock XBAND OS peer therefore means speaking that PPP/TCP
exchange; a front door that skips it cannot launch a stock peer's game.

## Per-title versus generic

Generic (from GAMEINFO/XBMAP on any XBAND disc): library file, GameID, IP file,
game directory and its FID, track, record layout, launch sequence.
Measured: the same front-door binary launched Last Bronx XBAND H9 IP1
(same RALLY / fid 7 layout) into a synchronised fight on a Beetle pair with
only the route numbers changed (#120# / #020#).
Per-title: the attach stub's checks (H7: +0x28 == 2, +0x29 <= 1, pointer
ranges), the route numbers (Die Hard: dial #123#, wait #023#), and whether the
game uses the seed or names.
