#!/usr/bin/env python3
"""One virtual pad for a whole MiSTer bench: Saturn_NetLink's pad.py device, fed from a FIFO, so MiSTer keeps it as
player 1 between commands (a pad.py per command is a new device each time).

  on the MiSTer:  python3 /tmp/padd.py /tmp/padfifo &       (pad.py beside it)
  then:           echo 'press a' > /tmp/padfifo             (pad.py script lines: press X | hold X SECS | wait SECS)
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pad  # noqa: E402


def main():
    path = sys.argv[1]
    if not os.path.exists(path):
        os.mkfifo(path)
    p = pad.Pad()
    time.sleep(1.5)
    while True:
        with open(path) as f:
            for line in f:
                w = line.split()
                if not w:
                    continue
                if w[0] == "press":
                    p.hold(w[1:], 0.12)
                    time.sleep(0.15)
                elif w[0] == "hold":
                    p.hold([w[1]], float(w[2]))
                elif w[0] == "wait":
                    time.sleep(float(w[1]))
                elif w[0] == "quit":
                    return


if __name__ == "__main__":
    main()
