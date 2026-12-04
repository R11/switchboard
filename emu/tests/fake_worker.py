"""A stand-in for the kit's worker (PROBE for emu/dlink.py): READY, then OK {} to every request until quit or EOF.
Writes its pid and the environment it was given to $SIM_OUTPUT/fake_worker.json."""
import json
import os
import sys
from pathlib import Path

Path(os.environ["SIM_OUTPUT"]).mkdir(parents=True, exist_ok=True)
(Path(os.environ["SIM_OUTPUT"]) / "fake_worker.json").write_text(json.dumps(dict(
    pid=os.getpid(), disc=sys.argv[1], env={k: os.environ.get(k) for k in ("SIM_BIOS", "SIM_CORE", "KIT_RIG")})))
print("READY", flush=True)
for line in sys.stdin:
    if json.loads(line).get("quit"):
        break
    print("OK {}", flush=True)
