"""rig/beetle_probe.py (worker_probe.py, no cartridge) for rig/simtime.py, plus {"modem_set": {attr: value}}: the call's
UART state a switchboard front stage would have left (divisor, DCD), set on the modem model directly; and each reply's
"hz", the CPU clock the modem's ticks count."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = Path(os.environ.get("PROBE_SRC", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/netlink/scripts/"
                                       "link-probe/worker_probe.py"))
ANCHOR = "   if b'jit' in v[i].key:opts[v[i].key]=b'disabled'\n"
CART = "   if v[i].key==b'beetle_saturn_cart':opts[v[i].key]=b'None'\n"
SET_AT = "  if 'rx_capacity' in q:\n"
SET = "  for k,v in q.get('modem_set',{}).items():setattr(modem,k,v)\n"
HZ_AT = "  result['frame']=modem.frame\n"
HZ = "  result['hz']=modem.hz\n"

code = SRC.read_text()
if code.count(ANCHOR) != 1 or code.count(SET_AT) != 1 or code.count(HZ_AT) != 1:
    sys.exit("simprobe: %s changed; cannot add its lines safely" % SRC)
code = code.replace(ANCHOR, ANCHOR + CART).replace(SET_AT, SET + SET_AT).replace(HZ_AT, HZ_AT + HZ)
sys.argv[0] = str(SRC)
exec(compile(code, str(SRC), "exec"), {"__name__": "__main__", "__file__": str(SRC)})
