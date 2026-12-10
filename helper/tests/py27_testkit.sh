#!/bin/sh
# dreampi_testkit.py under Python 2.7 (DreamPi's dreampi.py runs on it), against a copy of DreamPi's own netlink.py:
# the check passes, only 7926 is routed (in memory), and every other code is resolved exactly as before.
#   helper/tests/py27_testkit.sh NETLINK_PY      e.g. after: scp pi@dreampi:/home/pi/dreampi/netlink.py /tmp/nl/
set -eu
NL=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
HELPER=$(cd "$(dirname "$0")/.." && pwd)
exec docker run --rm -i -v "$HELPER:/src:ro" -v "$NL:/dp/netlink.py:ro" python:2.7-slim python -B - <<'EOF'
import ConfigParser, imp, logging, os, shutil, sys, tempfile, types
for name in ("serial", "sh", "ipaddress", "stun", "dreampi"):
    sys.modules[name] = types.ModuleType(name)
sys.modules["configparser"] = ConfigParser          # DreamPi has the backport; 2.7's own has the same API here
req, exc = types.ModuleType("requests"), types.ModuleType("requests.exceptions")


class RequestException(Exception):
    pass


class SSLError(RequestException):
    pass


def get(*a, **k):
    raise RequestException("offline")              # read_config never rewrites the config
exc.RequestException, exc.SSLError, req.exceptions, req.get = RequestException, SSLError, exc, get
sys.modules["requests"], sys.modules["requests.exceptions"] = req, exc

d = tempfile.mkdtemp()
shutil.copy("/dp/netlink.py", d)
with open(os.path.join(d, "netlink_config.ini"), "w") as f:
    f.write("[server:199410]\nhost = homebrew.example\nport = 20410\nhandler = transparent\nname = homebrew\n")
sys.path[:0] = [d, "/src"]
import dreampi_testkit as kit
import netlink
why = kit.check(netlink)
assert why is None, "the kit refuses DreamPi's netlink.py: %s" % why
log = logging.getLogger("dreampi")


class Bare(netlink.Netlink):
    def __init__(self):
        self.servers, self.osName, self.logger = {}, "linux-test", log
        self.mode, self.dial_string, self.ms, self.vpn = "idle", "", None, False
        self.dial_modifier = {"modifier": None, "modified": 0}


stock = Bare()
stock.read_config()
assert "199410" in stock.servers and "7926" not in stock.servers, stock.servers
assert kit.patch(netlink, "127.0.0.1", 20011, ctl_path=os.path.join(d, "c"), out_path=os.path.join(d, "o"))
n = Bare()
n.read_config()
assert set(n.servers) - set(stock.servers) == set(["7926"]), n.servers
assert n.servers["7926"] == {"host": "127.0.0.1", "port": "20011", "handler": "transparent", "name": "sbtest"}
assert n.check_number("7926")["client"] == "netlink_server"
codes = ["199410", "0", "00", "#012#", "#1*2*3*4*1#", "#192*168*1*2#", "#192168001002#", "0352002700", "5551234", ""]
for code in codes:
    a, b = Bare(), Bare()
    a.servers, b.servers = dict(stock.servers), dict(n.servers)
    ra, rb = a.check_number(code), b.check_number(code)
    assert (ra, a.mode, a.dial_string) == (rb, b.mode, b.dial_string), (code, ra, rb)
print("python %d.%d: check OK; 7926 -> 127.0.0.1:20011 in memory; %d other codes unchanged" % (
    sys.version_info[0], sys.version_info[1], len(codes)))
print("OK")
EOF
