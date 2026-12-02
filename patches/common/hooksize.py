#!/usr/bin/env python3
"""Each region of a hook build against its limit, from hook.sym (hook.ld defines the limits and asserts them).

  hooksize.py patches/<game>/build/hook.sym"""

import sys

REGIONS = (("code", "_hook_start", "_hook_end", "_hook_max"), ("bss", "_bss_start", "_bss_end", "_bss_max"),
           ("text2", "_text2", "_text2_end", "_text2_max"), ("tail", "_tail", "_tail_end", "_tail_max"))


def regions(path):
    sym = {}
    for line in open(path):
        w = line.split()
        if len(w) == 3:
            sym[w[2]] = int(w[0], 16)
    return [(name, sym[e] - sym[s], sym[m] - sym[s]) for name, s, e, m in REGIONS if s in sym and m in sym]


if __name__ == "__main__":
    for name, used, room in regions(sys.argv[1]):
        print("%-5s %5d of %5d bytes (%d free)" % (name, used, room, room - used))
