#!/bin/sh
# dreampi_answer.py under Python 2.7 (DreamPi's dreampi.py runs on it), against a copy of DreamPi's own netlink.py:
#   helper/tests/py27_dreampi.sh NETLINK_PY      e.g. after: scp pi@dreampi:/home/pi/dreampi/netlink.py /tmp/nl/
set -eu
NL=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
HELPER=$(cd "$(dirname "$0")/.." && pwd)
exec docker run --rm -i -v "$HELPER:/src:ro" -v "$NL:/dp/netlink.py:ro" python:2.7-slim python -B - <<'EOF'
import imp, sys, types
for name in ("serial", "requests", "configparser", "sh", "ipaddress", "stun", "dreampi"):
    sys.modules[name] = types.ModuleType(name)
shim = imp.load_source("dreampi_answer", "/src/dreampi_answer.py")


class Clock(object):
    t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


c = Clock()
shim.now, shim.pause = c, c.sleep


class Ser(object):
    def __init__(self, data, at):
        self.data, self.at, self.tx = data, c.t + at, ""

    def read(self, n=1):
        if c.t >= self.at and self.data:
            b, self.data = self.data[:1], self.data[1:]
            return b
        c.t += 0.01
        return ""

    def write(self, d):
        self.tx += d


class Modem(object):
    def __init__(self, ser):
        self._serial = ser

    def query_modem(self, command, timeout=3, response="OK"):
        c.t += timeout
        raise IOError()


sys.path.insert(0, "/dp")
import __builtin__
__builtin__.__import__ = shim._hook
import netlink
assert netlink._sb_answer is True, "DreamPi's netlink.py was not patched"


class Bare(netlink.Netlink):        # DreamPi's Netlink is an old-style class on 2.7; skip its __init__
    def __init__(self):
        pass


def call(code, ser):
    n = Bare()
    n.dial_string, n.modem = code, Modem(ser)
    t0 = c.t
    r = n.modem_answer()
    return r, round(c.t - t0, 1)


results = [call("7926", Ser("\r\nCONNECT\r\n", 13)), call("7926", Ser("\r\nNO CARRIER\r\n", 24.8)),
           call("7926", Ser("", 99)), call("199410", Ser("", 99))]
print("python %d.%d: 7926 connect %s, no carrier %s, silent %s; 199410 (DreamPi's own) %s" % (
    sys.version_info[0], sys.version_info[1], results[0], results[1], results[2], results[3]))
assert results == [(True, 13.0), (False, 24.8), (False, 26.0), (False, 60.0)], results
print("OK")
EOF
