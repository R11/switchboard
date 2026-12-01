#!/usr/bin/env python3
"""run.py OUT [CASE...]: boots each probe disc in Beetle with the fake Satiator, an SD card holding online/SBLINK and
online/SBBOMB (with the .desc mkdesc.py writes), and checks the probe's own disc hands over to the target image.

CASE: p<variant>-<target>[-naive|-riglid] as build.sh builds them, e.g. pa-link pb-bomb pa-link-naive (default: every
variant, both targets; ph-*-riglid is ph with a status command a frame in the lid wait, which the fake's lid needs); a suffix makes a control that must fail cleanly (the probe reports the step, nothing hangs): -nosat (no
fake Satiator), -nodesc (the target folder has no .desc); controls need variant a (b-d wait forever by design). MEDIA (env): holds SBLINK/ and SBBOMB/
(default /private/tmp/lobby-media; hard-linked, never written). RIG (env): a beetle-modem kit with the fake Satiator.
The referent for "booted" is the target image itself, read on the host: its IP at 0x06002000 and its 1st read file at
the IP's first-read address, byte for byte. Exit 0 when every case passes."""
import json, os, struct, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RIG = Path(os.environ.get("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/rig-main/"
                                 "netlink/beetle-modem"))
MEDIA = Path(os.environ.get("MEDIA", "/private/tmp/lobby-media"))
RES = 0x002EF000
STEPS = {0x01: "probe running", 0x02: "API mode (knock + MPEG version 2)", 0x03: "chdir + emulate accepted",
         0x04: "lid cycled, CD-ROM mode", 0x20: "auth done", 0x21: "IP in the CD buffer, BIOS boot called",
         0x11: "waiting: 9300 CD-ROM knock", 0x12: "waiting: E000 API knock", 0x13: "waiting: 0100 MPEG version",
         0x14: "waiting: drive stop + idle", 0x15: "waiting: CD block quiesce",
         0xA1: "no answer to the CD-ROM knock", 0xA2: "no EFLS on the API knock", 0xA3: "no answer to 0100",
         0xA8: "MPEG version not 2 (val)",
         0xA4: "chdir failed", 0xA5: "emulate failed", 0xA6: "lid never cycled", 0xA7: "no CD-ROM mode",
         0xE1: "IP read failed (sub: which part)", 0xE2: "IP put failed", 0xE3: "unknown BIOS",
         0xE4: "BIOS boot refused"}
sys.path.insert(0, str(HERE.parent.parent))
from mkdesc import desc  # noqa: E402


def sector(binf, lba, secsize):
    with open(binf, "rb") as f:
        f.seek(lba * secsize + (16 if secsize == 2352 else 0))
        return f.read(2048)


def first_read(disc):
    """(IP, first-read address, the 1st read file's bytes): the first file in the root directory, as the BIOS loads."""
    cue = next(disc.glob("*.cue")).read_text()
    binf = disc / cue.split('"')[1]
    ip = sector(binf, 0, 2352)
    pvd = sector(binf, 16, 2352)
    root_lba, root_len = struct.unpack_from("<I", pvd, 156 + 2)[0], struct.unpack_from("<I", pvd, 156 + 10)[0]
    d = b"".join(sector(binf, root_lba + i, 2352) for i in range((root_len + 2047) // 2048))
    off = 0
    while off < len(d):
        n = d[off]
        if n == 0:
            off = (off // 2048 + 1) * 2048
            continue
        name = d[off + 33:off + 33 + d[off + 32]]
        if name not in (b"\x00", b"\x01") and not d[off + 25] & 2:
            lba, size = struct.unpack_from("<I", d, off + 2)[0], struct.unpack_from("<I", d, off + 10)[0]
            data = b"".join(sector(binf, lba + i, 2352) for i in range((size + 2047) // 2048))[:size]
            return ip, struct.unpack_from(">I", ip, 0xF0)[0], name.decode(), data
        off += n
    raise SystemExit("no file in %s" % binf)


class Worker:
    def __init__(self, cue, out, sd):
        out.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, SIM_BIOS=str(RIG / "local/bios"), SIM_OUTPUT=str(out), SIM_ROLE="sat", SIM_CACHE="full",
                   SIM_CORE=str(RIG / "core-source/mednafen_saturn_libretro.dylib"))
        env.pop("SS_SATIATOR_DIR", None)
        if sd:
            env["SS_SATIATOR_DIR"] = str(sd)
        self.stderr = out / "stderr.log"
        self.p = subprocess.Popen([str(RIG / ".venv/bin/python"), str(RIG / "worker.py"), str(cue)], cwd=RIG, env=env,
                                  text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(self.stderr, "w"))
        for line in self.p.stdout:
            if line.startswith("READY"):
                break

    def ask(self, q):
        self.p.stdin.write(json.dumps(q) + "\n")
        self.p.stdin.flush()
        for line in self.p.stdout:
            if line.startswith("OK "):
                return json.loads(line[3:])
            if line.startswith("ERROR"):
                return {"error": line.strip()}
        raise SystemExit("worker exited")

    def peek(self, addr, n):
        return bytes.fromhex(self.ask({"frames": 0, "peek": [["m", "%08X" % addr, n]]})["mem"]["m"])

    def quit(self):
        try:
            self.p.stdin.write('{"quit": true}\n')
            self.p.stdin.close()
            self.p.wait(timeout=30)
        except Exception:
            self.p.kill()


def run_case(case, out):
    parts = case.split("-")
    target = {"link": "SBLINK", "bomb": "SBBOMB"}[parts[1]]
    naive = len(parts) > 2 and parts[2] in ("naive", "riglid")
    build = "-".join(parts[:3 if naive else 2])
    ctl = parts[3 if naive else 2] if len(parts) > (3 if naive else 2) else ""
    control = {"nosat": (0xA1, 0xA2, 0xA3), "nodesc": (0xA5,)}.get(ctl)
    cdir = out / case
    sd = cdir / "sd"
    for t in ("SBLINK", "SBBOMB"):
        g = sd / "online" / t
        g.mkdir(parents=True)
        for f in (MEDIA / t).iterdir():
            if f.suffix.lower() != ".desc":
                os.link(f, g / f.name)
        if not (control and case.endswith("nodesc")):
            (g / "out.desc").write_bytes(desc(g / (t + ".cue")))
    ip, addr, fname, fdata = first_read(MEDIA / target)
    disc = HERE / "build" / build / "disc" / (build.replace("-", "").upper() + ".cue")
    w = Worker(disc, cdir, None if control and case.endswith("nosat") else sd)
    log, last, frame, ok, w_idle, w_auth, w_sub = [], None, 0, False, None, None, 0
    try:
        while frame < 3600:
            r = w.ask({"frames": 1 if last and last[0] in (0x04, 0x20, 0x21) else 20, "peek": [["res", "%08X" % RES, 72], ["ip", "06002000", 16],
                                             ["fr", "%08X" % addr, 64]]})
            frame = r["frame"]
            res = bytes.fromhex(r["mem"]["res"])
            magic, st, val, calls, polls = struct.unpack_from(">IIiII", res)
            lo, hi = struct.unpack_from(">II", res, 36)
            cur = (st, val, calls, lo, hi) if magic == 0x534C4E43 else ("gone",)
            if magic == 0x534C4E43 and st in (0x02, 0x03, 0x04):
                w_idle = res[54:56]
            if magic == 0x534C4E43 and (st in (0x20, 0x21) or st >= 0xE0):
                w_auth, w_sub = struct.unpack_from(">iI", res, 60)
            if cur != last:
                log.append((frame, cur, polls))
                last = cur
            if bytes.fromhex(r["mem"]["ip"]) == ip[:16] and bytes.fromhex(r["mem"]["fr"]) == fdata[:64]:
                # the 1st read is in place: keep running, then compare the whole file once the target has started
                w.ask({"frames": 300, "shot": "target.png"})
                full = w.peek(addr, len(fdata))
                diff = [i for i in range(len(fdata)) if full[i] != fdata[i]]
                # the running target rewrites its own data; its code (up to the first difference) must be intact
                ok = not diff or diff[0] >= 0x1000
                log.append((frame + 300, ("1st read %s at %08X: %d of %d bytes match, first difference at +0x%X" %
                                          (fname, addr, len(fdata) - len(diff), len(fdata),
                                           diff[0] if diff else len(fdata)),), 0))
                break
            if magic == 0x534C4E43 and st >= 0xA1:
                w.ask({"frames": 1, "shot": "fail.png"})
                reg = struct.unpack_from(">HHHHH", bytes.fromhex(w.ask({"frames": 0, "peek": [["r", "%08X" % (RES + 44), 16]]})["mem"]["r"]))
                log.append((frame, ("HIRQ %04X CR %04X %04X %04X %04X at the failed command" % reg,), 0))
                if control:
                    # the probe must still be running its own code: its step block stays put for 10 s
                    r2 = w.ask({"frames": 600, "peek": [["res", "%08X" % RES, 36]]})
                    ok = st in control and bytes.fromhex(r2["mem"]["res"])[:8] == res[:8]
                break
        else:
            w.ask({"frames": 1, "shot": "timeout.png"})
    finally:
        w.quit()
    if w_auth is not None:
        print("  step 20's authentication / BIOS init result %d; failure sub-step %d" % (w_auth, w_sub))
    if case.startswith("pc"):
        print("  drive idle after %s GET_STATUS polls" % (struct.unpack(">H", w_idle)[0] if w_idle else "?"))
    sat = [ln for ln in w.stderr.read_text(errors="replace").splitlines() if ln.startswith("[satiator]")]
    print("%s %s (target %s, %d frames)" % ("PASS" if ok else "FAIL", case, target, frame), flush=True)
    for fr, cur, polls in log:
        if cur[0] == "gone" or isinstance(cur[0], str):
            print("  frame %5d  %s" % (fr, cur[0] if cur[0] != "gone" else "probe's result block overwritten"))
        else:
            print("  frame %5d  step %02X %-40s val %d boot calls %d lid polls %d%s" %
                  (fr, cur[0], STEPS.get(cur[0], "?"), cur[1], cur[2], polls,
                   "  canary changed %08X-%08X" % (cur[3], cur[4] + 3) if cur[3] else ""))
    for ln in sat:
        print("  " + ln)
    return ok


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    out = Path(sys.argv[1]).resolve()
    cases = sys.argv[2:] or ["p%s-%s" % (v, t) for t in ("link", "bomb") for v in "abcdefgh"] + ["pa-link-naive", "pa-bomb-naive"]
    return 0 if all([run_case(c, out) for c in cases]) else 1


if __name__ == "__main__":
    sys.exit(main())
