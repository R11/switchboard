"""Saturn_NetLink's worker_probe.py (PROBE_SRC, default beside the kit KIT_RIG: ../scripts/link-probe/) with no
cartridge: the cart slot holds the NetLink modem. Adds the one line Saturn_NetLink's copy lacks; refuses to run if the
line it follows has moved."""
import os
import sys
from pathlib import Path

SRC = Path(os.environ.get("PROBE_SRC") or
           Path(os.environ["KIT_RIG"]).parent / "scripts" / "link-probe" / "worker_probe.py")
ANCHOR = "   if b'jit' in v[i].key:opts[v[i].key]=b'disabled'\n"
CART = "   if v[i].key==b'beetle_saturn_cart':opts[v[i].key]=b'None'\n"

code = SRC.read_text()
if CART not in code:
    if code.count(ANCHOR) != 1:
        sys.exit("beetle_probe: %s changed; cannot add the no-cart option safely" % SRC)
    code = code.replace(ANCHOR, ANCHOR + CART)
sys.argv[0] = str(SRC)
exec(compile(code, str(SRC), "exec"), {"__name__": "__main__", "__file__": str(SRC)})
