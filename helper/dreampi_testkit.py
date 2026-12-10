#!/usr/bin/env python
"""The tester kit's DreamPi wrapper (helper/lab/sbtest.sh runs it). DreamPi's own dreampi.py runs unchanged; in memory
only, dial code 7926 is routed to the kit's helper (netlink_config.ini is never read for it or written), and a 7926
call is answered by dreampi_answer.py (with dreampi_lab.py's setups when a lab control file is live). Every other code
(Dreamcast, classic NetLink and XBAND, the homebrew 1994xx servers) is left exactly as DreamPi handles it.
  python dreampi_testkit.py [dreampi.py's arguments]     the kit unit's command
  python dreampi_testkit.py --check                      0 if DreamPi's netlink.py has what the kit patches, else 3
Env: SB_DREAMPI, SB_TESTKIT_HOST (127.0.0.1), SB_TESTKIT_PORT (20011), SB_LAB_CTL / SB_LAB_OUT / SB_LAB_UID.
SB_ANSWER_CODES is ignored: the kit's code is 7926 and nothing else.
Python 2.7 (DreamPi's python) and 3."""

import inspect
import logging
import os
import sys

import dreampi_answer
import dreampi_lab

CODE = "7926"
NAME = "sbtest"
dreampi_answer.CODES = set([CODE])          # whatever SB_ANSWER_CODES says: only 7926 is ever answered our way
log = logging.getLogger("dreampi")
HERE = os.path.dirname(os.path.abspath(__file__))


def _args(fn):
    fn = getattr(fn, "__func__", fn)
    spec = inspect.getfullargspec(fn) if hasattr(inspect, "getfullargspec") else inspect.getargspec(fn)
    return spec.args, spec.varargs or getattr(spec, "varkw", getattr(spec, "keywords", None))


def _uses_servers(cls, name):
    try:
        src = inspect.getsource(getattr(cls, name))
    except (IOError, OSError, TypeError):
        return False
    return "servers" in src


def check(mod):
    """None if netlink has what the kit patches, as the kit patches it; else why not (the kit then refuses)."""
    why = dreampi_lab.check(mod)
    if why:
        return why
    cls = mod.Netlink
    for name in ("read_config", "check_number", "netlink_server"):
        if getattr(cls, name, None) is None:
            return "netlink.Netlink has no %s" % name
    try:
        args, more = _args(cls.read_config)
    except TypeError:
        return "netlink.Netlink.read_config is not a plain method"
    if args != ["self"] or more:
        return "netlink.Netlink.read_config takes (%s), not (self)" % ", ".join(args)
    for name in ("check_number", "netlink_server"):
        if not _uses_servers(cls, name):
            return "netlink.Netlink.%s does not look up servers" % name
    return None


def route(mod, host, port):
    """Netlink.read_config, then servers[7926] = the kit's helper. In memory only; the config file is not touched."""
    cls = mod.Netlink
    orig = cls.read_config
    entry = {"host": host, "port": str(port), "handler": "transparent", "name": NAME}

    def read_config(self):
        r = orig(self)
        servers = getattr(self, "servers", None)
        if servers is None:
            servers = self.servers = {}
        old = servers.get(CODE)
        servers[CODE] = dict(entry)
        if old:
            log.info("sbtest: %s -> %s:%s (memory only; the config's %s:%s is not used while the kit runs)", CODE,
                     host, port, old.get("host"), old.get("port"))
        else:
            log.info("sbtest: %s -> %s:%s (memory only)", CODE, host, port)
        return r

    cls.read_config = read_config
    return True


def patch(mod, host, port, ctl_path=None, out_path=None):
    """dreampi_answer's answer, dreampi_lab's setups and the 7926 route, for 7926 only. False, with netlink left
    unchanged, if netlink lacks what the kit patches."""
    if check(mod) is not None:
        return False
    mod._sb_answer = dreampi_answer.patch(mod)
    dreampi_lab.patch_lab(mod, ctl_path or dreampi_lab.CTL, out_path or dreampi_lab.OUT)
    return route(mod, host, port)


def _patch_once(mod, host, port):
    if getattr(mod, "_sb_testkit", None):
        return True
    mod._sb_testkit = patch(mod, host, port)
    return mod._sb_testkit


def _where():
    return os.environ.get("SB_TESTKIT_HOST", "127.0.0.1"), int(os.environ.get("SB_TESTKIT_PORT", "20011"))


def _refuse(why):
    sys.stderr.write("sbtest: %s; DreamPi is unchanged\n" % why)
    sys.stderr.flush()
    os._exit(3)


def _patch(m):
    why = check(m)
    if why:
        _refuse(why)
    host, port = _where()
    return patch(m, host, port)


def main(argv):
    if argv == ["--check"]:
        sys.path.insert(0, os.path.dirname(os.path.realpath(dreampi_answer.DREAMPI)))
        import types
        sys.modules.setdefault("dreampi", types.ModuleType("dreampi"))  # netlink imports it: never run DreamPi here
        import netlink
        why = check(netlink)
        if why:
            _refuse(why)
        sys.stdout.write("sbtest: DreamPi's netlink.py can be patched\n")
        return 0
    dreampi_answer.run(argv, "_sb_testkit", _patch, here=HERE)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
