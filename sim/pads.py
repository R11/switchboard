"""Pad streams: the state of each seat's pad at every run of the game's input step, from a recorded file or from
synthetic, human-like press statistics. Pads are active high, as on the wire: one byte R L D U St A C B (Saturn
Bomberman), two bytes R L D U St A C B | R X Y Z L 0 0 0 (Guardian Heroes)."""

import math

import numpy as np

FORMAT = "simpads 1"
SYNC = {1: 0xFF, 2: 0xFFFF}     # a console waiting at a sync point (helper LS_SYNC)
DIRS = (0x80, 0x40, 0x20, 0x10)     # R L D U in the first byte
BUTTONS1 = (0x04, 0x02, 0x01)       # A C B
BUTTONS2 = (0x40, 0x20, 0x10)       # X Y Z in the second byte

DEFAULT_STATS = {
    "dir_per_s": 2.0,           # d-pad presses a second (one direction at a time)
    "dir_hold_frames": 12.0,    # median hold, log-normal
    "btn_per_s": 1.5,           # button presses a second, over the face buttons
    "btn_hold_frames": 5.0,
    "hold_sigma": 0.6,
    "min_hold": 2,              # a press is held at least this many runs
}


class PadStream:
    """Per-seat pad state for runs 0..n-1 (held at the last state past the end)."""

    def __init__(self, seats, width, runs):
        self.width = width
        self.runs = [np.asarray(r, dtype=np.int64) for r in runs]
        if len(self.runs) != seats:
            raise ValueError("need one run list per seat")
        self._lists = [r.tolist() for r in self.runs]

    @property
    def seats(self):
        return len(self.runs)

    def pad(self, seat, run):
        r = self._lists[seat]
        return r[run] if run < len(r) else (r[-1] if r else 0)

    def changes(self, seat):
        """[(run, pad)] where the state changes (run 0 always)."""
        r = self.runs[seat]
        if not len(r):
            return []
        idx = np.concatenate([[0], np.nonzero(np.diff(r))[0] + 1])
        return [(int(i), int(r[i])) for i in idx]


def presses(prev, cur):
    """Bits that went from released to pressed."""
    return cur & ~prev


def _intervals(rng, n, per_s, hold_med, sigma, min_hold, hz):
    """Non-overlapping (start, end) press intervals in runs over n runs."""
    out, t = [], 0.0
    if per_s <= 0:
        return out
    while True:
        t += rng.exponential(hz / per_s)
        s = int(t)
        if s >= n:
            return out
        h = max(min_hold, int(round(hold_med * math.exp(sigma * rng.standard_normal()))))
        out.append((s, min(n, s + h)))
        t = s + h + 1


def synth_pads(seats, runs, seed, width=1, stats=None, hz=59.825):
    """Synthetic human-like pads: d-pad and face-button presses as Poisson starts with log-normal holds."""
    st = dict(DEFAULT_STATS)
    st.update(stats or {})
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(seats):
        a = np.zeros(runs, dtype=np.int64)
        for s, e in _intervals(rng, runs, st["dir_per_s"], st["dir_hold_frames"], st["hold_sigma"], st["min_hold"], hz):
            bit = DIRS[int(rng.integers(0, 4))]
            a[s:e] |= bit << (8 * (width - 1))
        buttons = [(b << (8 * (width - 1))) for b in BUTTONS1]
        if width == 2:
            buttons += list(BUTTONS2)
        for s, e in _intervals(rng, runs, st["btn_per_s"], st["btn_hold_frames"], st["hold_sigma"], st["min_hold"], hz):
            a[s:e] |= buttons[int(rng.integers(0, len(buttons)))]
        out.append(a)
    return PadStream(seats, width, out)


def write_pads(path, stream):
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write("# %s\n# seats: %d\n# width: %d\nseat,run,pad\n" % (FORMAT, stream.seats, stream.width))
        hexw = 2 * stream.width
        for s in range(stream.seats):
            for run, pad in stream.changes(s):
                f.write("%d,%d,%0*X\n" % (s, run, hexw, pad))


def read_pads(path, runs=None):
    """A recorded pad stream (a change list per seat); runs: expand to this many runs (default: the last change + 1)."""
    meta, ch, header, fmt = {}, [], False, False
    with open(path, encoding="ascii") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                body = line[1:].strip()
                fmt = fmt or body == FORMAT
                if ":" in body:
                    k, v = (x.strip() for x in body.split(":", 1))
                    meta[k] = v
                continue
            if not header:
                header = True
                continue
            s, r, p = line.split(",")
            ch.append((int(s), int(r), int(p, 16)))
    if not fmt:
        raise ValueError("%s: not a %s file" % (path, FORMAT))
    seats, width = int(meta["seats"]), int(meta.get("width", 1))
    n = runs or (max(r for _, r, _ in ch) + 1 if ch else 1)
    out = [np.zeros(n, dtype=np.int64) for _ in range(seats)]
    for s, r, p in sorted(ch):
        if r < n:
            out[s][r:] = p
    return PadStream(seats, width, out)
