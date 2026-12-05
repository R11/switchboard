# Signature and census tools

Python 3.9 or later, standard library only. They read raw images (a file as it sits in memory, no header) and
print text. They find sites for a person to read; they don't decide anything.

| File | What it does |
|---|---|
| `flirt_scan.py` | names SGL/SBL library functions in an image with FLIRT `.sig` files |
| `flirt_parse.py` | the `.sig` parser `flirt_scan.py` uses |
| `poll_census.py` | lists every call site of the CD library's async-read polls, in every image |
| `vbl_census.py` | lists every site that can install a per-VBL or interrupt callback, in every image |
| `sh2pool.py` | shared by the two census scripts: PC-relative pool literals and GBR-relative accesses |

## The signatures

The scanner needs FLIRT signatures for the Saturn libraries. We used the CWX Saturn pack,
`cwx_saturn_sigs.zip`: six SH3 files dated 2003-11-23 (`sgl20a`, `sgl21`, `sgl300`, `sgl302j`, `sbl60`,
`sbl601`). It isn't in this repository and we don't know of a current download for it; bring your own copy.
Put the `.sig` files in one folder and either pass `--sigs DIR` or set `SATURN_FLIRT_SIGS=DIR`.

FLIRT is Hex-Rays' signature format (from IDA). Any `.sig` file of versions 5 to 10 should parse.

## Usage

```sh
export SATURN_FLIRT_SIGS=/path/to/SH3

# 1. Name the library in the executable (about 20 s for a 350 KB image)
python3 tools/flirt_scan.py 0BOOT.DAT 06010000 -o 0boot.tsv

# 2. Census the executable and every overlay, with the names from step 1
python3 tools/poll_census.py --names 0boot.tsv 0BOOT.DAT@06010000 STAGE1.OVL@06060000 STAGE2.OVL@06060000
python3 tools/vbl_census.py  --names 0boot.tsv 0BOOT.DAT@06010000 STAGE1.OVL@06060000 STAGE2.OVL@06060000
```

`flirt_scan.py` writes one row per name: address, sig, name, module length. Often three SGL sigs name the same
function; the census scripts count it once. If the sigs miss a function you know, give it with `--sym NAME=HEX`.

`poll_census.py` lists each pool word holding `GFS_NwExecOne`, `GFS_NwGetStat`, `GFS_NwIsComplete` or
`GFS_NwExecServer` (or `--func NAME`), with the instructions that load it. A game that polls one of these once per
tick can finish a read on different ticks on two consoles. You still have to read each site and decide whether its
result reaches game logic.

`vbl_census.py` lists four kinds of site:

- `call`: a pool word holding `slIntFunction`, `slSynchFunction` or `INT_SetScuFunc` (or `--func`), with its
  loaders and a guess at the callback passed in r4;
- `bios`: a pool word in 0x06000300-0x06000317, the BIOS interrupt-vector calls (0x06000300 is `SYS_SETUINT`);
- `gbr`: a `mov.x r0,@(disp,GBR)` that writes the callback slot (`--slot`, default 0x14);
- `slot`: a pool word holding the slot's absolute address (`--gbr`, default SGL's 0x060FFC00, plus `--slot`).

Freezing a game while it waits is only safe once every callback these lead to is accounted for.

## Limits

- **No reliable CD-status signature.** The CD block status functions differ between library builds: Winter Heat's
  five CDC functions matched none in Keriotosse's kernel. Find CD status by tracing who reads HIRQ (0x25890008).
- **The frames-per-field writer has a pattern on SGL, not on SBL.** On SGL games it is
  `mov.b r0,@(0x12,gbr)` (Winter Heat 0x0600E820); `vbl_census.py --slot 12` shows such stores. On SBL games
  the game owns the variable (Die Hard 0x0609FC1C), so there is nothing to match.
- **Ranking gives leads only.** A tool that ranks hook candidates from these names (we used one) got 3 Dirty
  Dwarves' top pick wrong. Treat any ranking as a list of places to look.
- The scanner tries 2-byte-aligned offsets only, skips the last 32 bytes of an image and doesn't check a module's
  referenced functions, so expect the odd false hit or miss. It takes about 20 s per executable.
- The census decodes instructions at every 2-byte offset without following control flow. Data words and
  functions that load their own GBR give false `gbr` hits. The r4 guess is a nearby literal load, not data flow.

## Tests

```sh
cd tools/tests && python3 -m unittest test_sigtools
```

They write a tiny `.sig` and synthetic SH-2 images, so they need neither the signature pack nor a game.

## Licence

`flirt_parse.py` is LGPL-3.0: it is the parser from NWMonster's ApplySig (LGPL-3.0), which comes from thebabush's
nampa and radare2, ported to Python 3. The licence text is `LICENSE-LGPL-3.0`, ApplySig's copy. The rest of
`tools/` is Aether's, BSD-3-Clause (see [docs/licences.md](../docs/licences.md)).
