"""Pieces both models share: the game's sync points, the pads a console sends, and the per-leg baselines that
stall attribution compares against."""

import bisect

from . import lines as L
from . import wire
from .pads import SYNC

LS_QUIET_S = 1.5            # helper LS_QUIET_S: a Saturn silent this long is gone (its seat plays an idle pad)
STALL_REPEAT_S = 0.48       # a v2/v3 hook repeats its stall packet every ~0.5 s (16 x ~30 ms of A-bus polls)


class Syncs:
    """The game's sync points (a round end and its load), the same frame on every console because every console
    plays the same inputs. F[k]: the frame after which consoles load; g[k]: the frame whose pads are all at the sync
    pad (the game leaves its wait there). Runs F[k]+1 .. g[k] send the sync pad; the next sync point comes
    rounds[k+1] frames after g[k]."""

    def __init__(self, rounds):
        self.rounds = rounds
        self.F = [rounds[0]]
        self.g = []

    def in_wait(self, n):
        if n <= self.F[0]:
            return False
        k = bisect.bisect_left(self.F, n) - 1     # the last F[k] < n
        if k < 0:
            return False
        return k >= len(self.g) or n <= self.g[k]

    def open_k(self):
        """The sync point waiting for its release, if its F has been set."""
        k = len(self.g)
        return k if k < len(self.F) else None

    def release(self, frame):
        k = len(self.g)
        self.g.append(frame)
        if k + 1 < len(self.rounds):
            self.F.append(frame + self.rounds[k + 1])


def sent_pad(sess, syncs, c, n):
    """What console c's run n sends: the sync pad while its game waits at a sync point, else its player's pad (a
    watcher: no pad)."""
    if syncs.in_wait(n):
        return SYNC[sess.cfg.width]
    if c < sess.cfg.seats:
        return sess.pads.pad(c, n)
    return 0


def row_bytes(row, width):
    if width == 1:
        return bytes(row)
    return b"".join(p.to_bytes(width, "big") for p in row)


def up_ser(width):
    return wire.UP_PACKET[width] / L.MODEM_RATE


def med(line, t1, add=0.0):
    return line.quantile(0.5, 0.0, t1) + add
