"""One simulated session's conditions, shared by both models: the same seed gives the same Session."""

import math
from dataclasses import dataclass, field

import numpy as np

from . import lines as L
from . import pads as P

FIELD_HZ = 59.825                   # the Saturn's measured field rate
MAX_CONSOLES = 64
T0 = 1.0 / FIELD_HZ


@dataclass
class Config:
    seats: int = 10
    watchers: int = 2
    minutes: float = 20.0
    width: int = 1                      # bytes per pad (1: Saturn Bomberman)
    reads_per_field: int = 1            # the hook reads its FIFO once a field (2: the read-twice option)
    fifo_window_fields: float = 0.0     # no more than FIFO bytes in any this many fields (0: 1.5 over the reads)
    read2_at: float = 0.5               # the second read's place, a share of the field after the first
    read2_usable: bool = True           # the second read's bytes play sooner (False: only the queue fills sooner)
    ppm: float = 50.0                   # each console's field rate is off by up to this many ppm
    round_s: tuple = (90.0, 150.0)      # play between sync points (a round end and its load)
    load_s: tuple = (0.4, 1.5)          # a player's load at a sync point (Satiator)
    watcher_load_s: tuple = (0.4, 1.5)
    pad_stats: dict = field(default_factory=dict)
    pads_file: str = None               # a recorded pad stream (simpads 1) instead of synthetic presses
    pause_ms: float = 100.0             # a stall episode this long or longer counts as a pause
    warm_s: float = 20.0
    boot_s: float = 0.05
    edge_q: float = 0.999               # budgets are this quantile of each leg over the calibration window
    edge_path_q: float = 0.995
    edge_seat_delay: bool = False       # each seat its own delay from its own path, each console its own offset
    edge_seat_cap: int = 0              # ... at most this many frames over the median seat's (0: no cap)
    edge_seat_reeval: bool = False      # per-seat: each seat's delay re-evaluated every edge_reeval_s
    edge_measure: str = "oracle"        # budget from "oracle" (line traces), "waits" or "lead"
    edge_lead_phase: bool = True
    edge_path_down: str = "receiver"    # a seat's path ends on its worst receiver's down leg, or "own"
    edge_reeval_s: float = 60.0
    calib_s: float = 60.0               # ... the session's first calib_s seconds (no oracle over the whole run)
    modem_budget: str = "median"        # the modem legs' budgets: the median seat's, or "max"
    edge_k: int = 2                     # frames each down packet repeats (repair without a go-back)
    edge_repair: str = "repeat"         # "repeat": edge_k fixed repeats; "loss": a missing packet is resent
    edge_wire: str = "change"           # "change" coding or "ls1" (today's bundles)
    edge_up_repeat: bool = True         # up packets repeat a change until the console sees it in a bundle
    edge_delay: int = 0                 # 0: from the budgets; else this fixed delay (the deadline's H is kept)
    edge_per_player: bool = False       # each seat its own delay and each console its own offset (delays.py)
    edge_pp_modem: str = "own"          # per-player: each seat's own modem budgets, or "median"
    hold_every_s: float = 1.0           # pacing: at most one held frame this often
    watcher_buffer_s: float = 1.5
    watcher_skip_waits: bool = True
    host_delay0: int = 4                # LS_DELAY
    host_delay_cap: int = 0             # 0: what every hook holds; else today's delay stops here


VBLANK_EDGES = 39.0 / 263.0


def read_offsets(cfg):
    """Where in each field the hook reads its FIFO, as shares of the field after the first read."""
    if cfg.reads_per_field == 1:
        return (0.0,)
    return (0.0, float(cfg.read2_at))


def read_gap(cfg):
    """The longest time between two reads, in fields."""
    o = read_offsets(cfg) + (1.0,)
    return max(b - a for a, b in zip(o, o[1:]))


def fifo_window(cfg):
    """The helper's window in fields: no more than FIFO bytes in any window this long."""
    return cfg.fifo_window_fields or 1.5 / cfg.reads_per_field


class Session:
    """Players are consoles 0..seats-1, watchers the rest; helper i serves console i, player 0's hosts."""

    def __init__(self, cfg, scenario, seed):
        self.cfg, self.scenario, self.seed = cfg, scenario, seed
        self.n = cfg.seats + cfg.watchers
        self.seconds = cfg.minutes * 60.0
        self.slots = int(math.ceil((self.seconds + 120.0) * L.GRID_HZ))
        rng = np.random.default_rng([seed, 1])
        # per-console draws come from fixed-size streams: a console's values do not depend on how many others there are
        self.ppm = rng.uniform(-cfg.ppm, cfg.ppm, MAX_CONSOLES)[:self.n]
        self.period = [T0 / (1.0 + p * 1e-6) for p in self.ppm]
        self.boot = rng.uniform(0.0, cfg.boot_s, MAX_CONSOLES)[:self.n].tolist()
        self.frames = int(self.seconds * FIELD_HZ)
        runs = self.frames + 4000
        if cfg.pads_file:
            self.pads = P.read_pads(cfg.pads_file, runs)
            if self.pads.seats < cfg.seats:
                raise ValueError("the pad file has %d seats, the session %d" % (self.pads.seats, cfg.seats))
        else:
            self.pads = P.synth_pads(cfg.seats, runs, [seed, 2], cfg.width, cfg.pad_stats, FIELD_HZ)
        # sync points: play lengths in frames, and every console's load at each
        k = int(self.seconds / max(1.0, cfg.round_s[0])) + 2
        self.rounds = [int(rng.uniform(*cfg.round_s) * FIELD_HZ) for _ in range(k)]
        pl = np.random.default_rng([seed, 6]).uniform(*cfg.load_s, (k, MAX_CONSOLES))
        wl = np.random.default_rng([seed, 7]).uniform(*cfg.watcher_load_s, (k, MAX_CONSOLES))
        self.loads = [pl[i, :cfg.seats].tolist() + wl[i, :cfg.watchers].tolist() for i in range(k)]
        self.traces = scenario.traces(self, np.random.default_rng([seed, 3]))
        drops = [self.traces["up"][c].meta.get("drops") or self.traces["down"][c].meta.get("drops") or []
                 for c in range(self.n)]
        self.drop_at = [min(a for a, _ in d) if d else math.inf for d in drops]

    def lines(self):
        """Fresh Line objects: up[c], down[c] (console c's modem leg), net[a][b] (helper a to helper b)."""
        n, s = self.n, self.slots
        up = [L.Line.from_trace(self.traces["up"][c], s, "up%d" % c) for c in range(n)]
        down = [L.Line.from_trace(self.traces["down"][c], s, "down%d" % c) for c in range(n)]
        net = [[None if a == b else L.Line.from_trace(self.traces["net"][a][b], s, "net%d>%d" % (a, b))
                for b in range(n)] for a in range(n)]
        return up, down, net

    def is_player(self, c):
        return c < self.cfg.seats
