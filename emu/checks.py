"""sbemu.ini and the checks `sbemu.py setup` runs on it. A check is (level, area, message), level ok|warn|error."""

import configparser
import hashlib
import importlib.util
import os
import re
import socket
import sys
import time
from pathlib import Path

import procs

HERE = Path(__file__).resolve().parent
SECTION = "sbemu"
# the Beetle Saturn core's suggested firmware (core-source/README.md)
BIOS = {"mpr-17933.bin": "3240872c70984b6cbfda1586cab68dbe", "sega_101.bin": "85ec9ca47d8f6807718151cbcca8b964"}
BIOS_SIZE = 512 * 1024
PORT_NAMES = ("dlink", "pad", "udp", "page", "call")
DEFAULT_PORTS = "7792,7793,20012,7927,20011"
DEFAULT_LINE = "14400,15"
PATH_KEYS = ("sd", "bios", "core", "worker", "bridge", "probe", "helper", "data", "python", "dll_dir", "dlink")


def core_name():
    if os.name == "nt":
        return Path("bin") / "mednafen_saturn_libretro.dll"
    return Path("core-source") / ("mednafen_saturn_libretro.dylib" if sys.platform == "darwin"
                                  else "mednafen_saturn_libretro.so")


def defaults(cfg):
    """Fill what setup may leave out; paths derive from the worker (the kit's beetle-modem folder)."""
    w = Path(cfg["worker"]) if cfg.get("worker") else None
    out = dict(cfg)
    out.setdefault("name", "SATURN")
    out.setdefault("ports", DEFAULT_PORTS)
    out.setdefault("line", DEFAULT_LINE)
    out.setdefault("helper", str(HERE.parent / "helper" / "sbhelper.py"))
    out.setdefault("python", sys.executable)
    out.setdefault("helper_args", "")
    if w:
        out.setdefault("core", str(w / core_name()))
        out.setdefault("bridge", str(w.parent / "bridge"))
        out.setdefault("probe", str(w.parent / "scripts" / "link-probe" / "worker_probe.py"))
    return out


def load(path):
    """The config as a dict of strings, paths absolute (relative ones are from the ini's folder)."""
    cp = configparser.ConfigParser(interpolation=None)
    if not cp.read(path):
        raise SystemExit("%s: no such config (run: sbemu.py setup)" % path)
    base = Path(path).resolve().parent
    cfg = dict(cp[SECTION]) if cp.has_section(SECTION) else {}
    for k in PATH_KEYS:
        if cfg.get(k):
            cfg[k] = abspath(cfg[k], base)
    cfg.setdefault("data", str(base / "sbemu-data"))
    return defaults(cfg)


def abspath(p, base="."):
    """Absolute, symlinks kept: a venv's python is a symlink and only works by its own path."""
    return os.path.normpath(os.path.join(str(base), os.path.expanduser(str(p))))


def save(path, cfg):
    cp = configparser.ConfigParser(interpolation=None)
    cp[SECTION] = {k: str(v) for k, v in cfg.items() if v is not None}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        cp.write(f)


def ports(cfg):
    """{name: port} from 'dlink,pad,udp,page[,call]'."""
    ns = [int(x) for x in str(cfg["ports"]).split(",")]
    if len(ns) == 4:
        ns.append(20011)
    if len(ns) != 5:
        raise ValueError("ports: dlink,pad,udp,page[,call]")
    return dict(zip(PORT_NAMES, ns))


def line(cfg):
    """'BPS,MS' or None (line model off)."""
    v = str(cfg.get("line", DEFAULT_LINE)).strip().lower()
    return None if v in ("off", "none", "0", "") else v


def find(folder, name):
    """folder/name in any letter case (an SD card's names), or None."""
    try:
        for p in Path(folder).iterdir():
            if p.name.lower() == name.lower():
                return p
    except OSError:
        pass
    return None


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def check_bios(folder):
    if not folder or not Path(folder).is_dir():
        return [("error", "bios", "%s: not a folder (the folder holding mpr-17933.bin and/or sega_101.bin)" % (folder or "(not set)"))]
    out, found = [], []
    for name, want in BIOS.items():
        p = Path(folder) / name
        if not p.is_file():
            continue
        got = md5(p)
        if got == want:
            found.append(name)
            out.append(("ok", "bios", "%s (MD5 %s)" % (name, got)))
        else:
            out.append(("error", "bios", "%s: MD5 %s, expected %s: a bad or different dump" % (name, got, want)))
    if not found and not out:
        for p in sorted(Path(folder).iterdir()):
            if p.is_file() and p.stat().st_size == BIOS_SIZE:
                h = md5(p)
                for name, want in BIOS.items():
                    if h == want:
                        out.append(("error", "bios", "%s is %s: rename it to %s" % (p.name, name, name)))
        if not out:
            out.append(("error", "bios", "%s: no mpr-17933.bin or sega_101.bin" % folder))
    elif found == ["sega_101.bin"]:
        out.append(("warn", "bios", "no mpr-17933.bin: US and European discs need it"))
    return out


def check_sd(sd):
    if not sd or not Path(sd).is_dir():
        return [("error", "sd", "%s: not a folder (the Satiator SD card's copy)" % (sd or "(not set)"))]
    out = []
    iso = find(sd, "autoboot.iso")
    out.append(("ok", "sd", "autoboot.iso") if iso and iso.is_file() else
               ("error", "sd", "no autoboot.iso (Aether's) in %s" % sd))
    ae = find(sd, "aether")
    out.append(("ok", "sd", "aether/") if ae and ae.is_dir() else ("error", "sd", "no aether/ folder in %s" % sd))
    games = [g for g in (find(sd, "AetherOnlineGames"), find(sd, "online")) if g and g.is_dir()]
    if not games:
        out.append(("error", "sd", "no AetherOnlineGames/ or online/ folder in %s (mkonline.py makes AetherOnlineGames/)" % sd))
    for g in games:
        cues = disc_cues(g)
        n = len(cues)
        out.append(("ok" if n else "warn", "sd", "%s/: %d disc%s" % (g.name, n, "" if n == 1 else "s")))
        for cue in cues:                # one broken disc stops Beetle loading the whole list
            for t in cue_files(cue):
                if not (cue.parent / t).is_file():
                    out.append(("error", "sd", "%s: its file %s is missing" % (cue.relative_to(sd), t)))
    return out


def cue_files(cue):
    """The FILE names a .cue sheet names."""
    out = []
    for ln in Path(cue).read_text(errors="replace").splitlines():
        m = re.match(r'\s*FILE\s+(?:"([^"]+)"|(\S+))', ln, re.I)
        if m:
            out.append(m.group(1) or m.group(2))
    return out


def disc_cues(folder):
    """The first .cue of each disc folder under `folder`, by folder name."""
    out = []
    for d in sorted(Path(folder).iterdir()):
        cues = sorted(d.glob("*.cue")) if d.is_dir() else []
        if cues:
            out.append(cues[0])
    return out


def port_free(port, udp=False, lan=None):
    """No server on 127.0.0.1, 0.0.0.0 or `lan` (this computer's LAN address) holds the port."""
    lans = (lan,) if lan else ()
    if not udp:
        for host in ("127.0.0.1",) + lans:
            try:
                socket.create_connection((host, port), timeout=0.5).close()
                return False
            except OSError:
                pass
    for host in ("127.0.0.1", "0.0.0.0") + lans:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM)
        if not udp and os.name == "posix":          # as the servers bind: a closed one's TIME_WAIT is no tenant
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if os.name == "nt":             # else Windows lets this bind beside a server on one address
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((host, port))
        except OSError:
            return False
        finally:
            s.close()
    return True


def check_ports(cfg):
    try:
        ps = ports(cfg)
    except ValueError as e:
        return [("error", "ports", str(e))]
    if len(set(ps.values())) != len(ps):
        return [("error", "ports", "two uses of one port: %s" % cfg["ports"])]
    out, lan = [], lan_address(cfg)
    for name, port in ps.items():
        free = port_free(port, udp=name == "udp", lan=lan)
        out.append(("ok", "ports", "%s %d free" % (name, port)) if free else
                   ("error", "ports", "%s %d is in use (another sbemu? set ports = ... in sbemu.ini)" % (name, port)))
    return out


def check_files(cfg):
    out = []
    for key, what, must in (("worker", "the kit's beetle-modem folder", "modem.py"),
                            ("bridge", "the daemon's bridge folder", "at_modem.py"),
                            ("probe", "worker_probe.py", None), ("helper", "sbhelper.py", None),
                            ("core", "the NetLink Beetle core", None)):
        if not cfg.get(key):
            out.append(("error", key, "not set (setup --%s)" % key))
            continue
        p = Path(cfg[key])
        ok = (p / must).is_file() if must else p.is_file()
        out.append(("ok", key, str(p)) if ok else ("error", key, "%s: %s" % (p, "not " + what if p.exists() else
                                                                             "missing (%s)" % what)))
    return out


def check_line(cfg):
    v = line(cfg)
    if v is None:
        return [("warn", "line", "line model off: the link is faster than a real modem's")]
    try:
        bps, _, ms = v.partition(",")
        assert float(bps) > 0 and float(ms or 0) >= 0
    except (ValueError, AssertionError):
        return [("error", "line", "%s: not BPS,MS (e.g. %s) or off" % (v, DEFAULT_LINE))]
    return [("ok", "line", "%s bps, %s ms one way" % (bps, ms or 0))]


def check_runtime(cfg):
    """The core loads and has the modem hook; the Python runs the worker (Pillow)."""
    out = []
    ok, msg = procs.python_ok(cfg["python"], "import PIL")
    out.append(("ok", "python", "%s with Pillow" % cfg["python"]) if ok else
               ("error", "python", "%s cannot import PIL: %s -m pip install pillow" % (cfg["python"], cfg["python"])))
    if Path(cfg.get("core") or "").is_file():
        code = ("import ctypes,os,sys\nd=os.environ.get('SIM_DLL_DIR')\n"
                "if d and os.name=='nt':os.add_dll_directory(d)\n"
                "ctypes.CDLL(sys.argv[1]).retro_winter_link_set_callback")
        env = dict(os.environ, SIM_DLL_DIR=cfg.get("dll_dir") or "")
        ok, msg = procs.python_ok(cfg["python"], code, [cfg["core"]], env=env)
        out.append(("ok", "core", "loads, has the NetLink modem hook") if ok else
                   ("error", "core", "%s does not load as the NetLink Beetle core: %s" % (cfg["core"], msg[-200:])))
    return out


def helper_module(path):
    """sbhelper.py imported from the configured path (its STUN and name rules are reused, not copied)."""
    spec = importlib.util.spec_from_file_location("sbhelper_for_sbemu", str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lan_address(cfg):
    """This computer's home-network address by the helper's rule, or None."""
    try:
        return helper_module(cfg["helper"]).lan_address()
    except Exception:
        return None


def check_name(cfg, sb):
    ok = sb.NAME_RE.fullmatch(cfg.get("name", ""))
    return [("ok", "name", cfg["name"]) if ok else
            ("error", "name", "%r: 1-12 of A-Z 0-9 space . ! ? _ -" % cfg.get("name"))]


def stun_probe(sb, server=None, port=0, wait=3.0):
    """Our public address as the helper's STUN server sees it from `port`, or None."""
    host, sport = server or sb.DEFAULT_STUN
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("0.0.0.0", port))
        s.settimeout(0.5)
        txid = os.urandom(12)
        addr = (socket.gethostbyname(host), int(sport))
        end = time.monotonic() + wait
        while time.monotonic() < end:
            s.sendto(sb.stun_request(txid), addr)
            try:
                got = sb.stun_parse(s.recvfrom(512)[0])
            except socket.timeout:
                continue
            if got and got[0] == txid:
                return got[1]
    except OSError:
        return None
    finally:
        s.close()
    return None


def check_all(cfg, deep=True, stun=None):
    out = check_bios(cfg.get("bios")) + check_sd(cfg.get("sd")) + check_ports(cfg) + check_files(cfg) + check_line(cfg)
    sb = None
    if Path(cfg.get("helper") or "").is_file():
        try:
            sb = helper_module(cfg["helper"])
        except Exception as e:
            out.append(("error", "helper", "%s does not import: %s" % (cfg["helper"], e)))
    if sb:
        out += check_name(cfg, sb)
    if deep:
        out += check_runtime(cfg)
    if stun and sb:
        out.append(check_stun(cfg, sb, None if stun is True else stun))
    return out


def check_stun(cfg, sb, server=None):
    """server: 'HOST:PORT', default the helper's. Probed from the helper's UDP port when it is free."""
    host, _, sport = (server or "").rpartition(":")
    try:
        udp = ports(cfg)["udp"]
    except ValueError:
        udp = 0
    got = stun_probe(sb, (host, int(sport)) if server else None, udp if port_free(udp, udp=True) else 0)
    if not got:
        return ("warn", "stun", "no STUN answer: offline, or UDP blocked")
    return ("ok", "stun", "the internet sees this computer as %s (UDP %d seen as %d)" % (got[0], udp, got[1]))
