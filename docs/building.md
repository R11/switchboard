# Building

You need Linux, macOS or WSL2 on Windows ([windows.md](windows.md)), plus Docker, git and Python 3. The SH-2
compiler runs inside a Docker image, so nothing else gets installed on the host.

## 1. The toolchain image (once)

```sh
docker build --platform linux/amd64 -t switchboard-build docker/
echo 'export SB_BUILD_IMAGE=switchboard-build' >> ~/.bashrc && export SB_BUILD_IMAGE=switchboard-build
```

`docker/Dockerfile` builds binutils 2.34, gcc 9.3.0 (C only) and newlib 4.1.0 for `sh-elf` on Ubuntu 22.04,
installed to `/opt/saturn-sdk`. It contains no Sega SDK files. The scripts run `$SB_BUILD_IMAGE`, or
`lobby-saturn-build:latest` when it is unset (the original developer's image, which also carries SGL; do not tag
this one over it). `--platform linux/amd64` runs natively on
an x86-64 PC. On Apple Silicon or ARM Windows it runs under emulation: a cold build took 55 minutes on an Apple
Silicon Mac. A native x86-64 build has not been timed.

## 2. saturn-libs

The build compiles saturn-io (the NetLink modem library) and parts of saturn-base, saturn-app, saturn-vdp1 and
saturn-vdp2 from a saturn-libs checkout. It mounts that checkout read-only and copies nothing from it. Clone it
beside this repo:

```sh
git clone https://github.com/R11/saturn-libs.git ../saturn-libs
```

`build.sh` looks for `../saturn-libs` (or `../../libs`) beside the main checkout. To use one somewhere else, set
`SATURN_LIBS=/path/to/saturn-libs`. Tested with saturn-libs `060f2d3`. See `notes/saturn-io-dependencies.md`
for what is used.

## 3. Build

```sh
./build.sh                                     # switchboard, lobby disc, link test disc
for b in patches/*/build.sh; do "$b"; done     # the six lockstep hooks
```

Outputs:

| File | What |
|---|---|
| `build/switchboard.bin` | the switchboard without its payload (`mkdisc.py` adds it; booted alone it shows NO PAYLOAD) |
| `build/SBLOBBY/SBLOBBY.cue` + `.bin` | the lobby disc |
| `build/SBLINK/SBLINK.cue` + `.bin` | the link test disc |
| `patches/<game>/build/hook.bin`, `hook.sym` | each lockstep hook |

`LOBBY_VERSION` is the version shown in the panel's footer. It defaults to the last commit's date (`yymmdd`)
and is compiled in, so two builds of the same commit are identical.

Then make the game discs with [patch-your-own.md](patch-your-own.md).

## Host tests

These need no Saturn toolchain, only a C compiler and Python 3.

```sh
panel/tests/run.sh                                   # the panel's tests (cc)
cd helper/tests && python3 -m unittest test_sbhelper test_games test_links test_e2e test_web
```

[testing.md](testing.md) covers the rest, including the test rig.
