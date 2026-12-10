#!/bin/sh
# dreampi_answer.py and dreampi_lab.py under Python 2.7 (DreamPi's dreampi.py runs on it), against a copy of DreamPi's
# own netlink.py:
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
lab = imp.load_source("dreampi_lab", "/src/dreampi_lab.py")
why = lab.check(imp.load_source("netlink_unpatched", "/dp/netlink.py"))
assert why is None, "the lab wrapper refuses DreamPi's netlink.py: %s" % why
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
ser = Ser("\r\nOK\r\n\r\nCONNECT\r\n", 0)
r = call("7926", ser)
other = Ser("\r\nOK\r\n", 0)
call("199410", other)
print("python %d.%d: 7926 %s, sent %r; 199410 sent %r" % (sys.version_info[0], sys.version_info[1], r, ser.tx, other.tx))
assert r[0] is True and ser.tx == "AT+MS=V32B\r\nATA\r\n" and other.tx == "", (r, ser.tx, other.tx)

import json, os, tempfile
d = tempfile.mkdtemp()
ctl, out = os.path.join(d, "ctl.json"), os.path.join(d, "out.jsonl")
assert lab.patch_lab(netlink, ctl, out, c, c.sleep), "the lab wrapper did not patch DreamPi's netlink.py"
with open(ctl, "w") as f:
    json.dump(dict(setup="ec_off", answer_at=["AT\\N0"], stats_at=[], deadline=c.t + 600), f)
ser = Ser("\r\nOK\r\n\r\nCONNECT\r\n", 0)
r = call("7926", ser)
print("python %d.%d: lab 7926 %s, sent %r" % (sys.version_info[0], sys.version_info[1], r, ser.tx))
assert r[0] is True and ser.tx == "AT\\N0\r\nATA\r\n", (r, ser.tx)
recs = [json.loads(l) for l in open(out)]
assert [(x["ev"], x.get("result")) for x in recs] == [("answer_at", "OK"), ("answer", None), ("answered", None)], recs
other = Ser("\r\nOK\r\n", 0)
call("199410", other)
assert other.tx == "" and len(open(out).readlines()) == 3, other.tx      # a live setup acts on the codes only
assert [e["lines"] for e in recs if e["ev"] == "answered"] == [["CONNECT"]], recs
print("OK")
EOF
