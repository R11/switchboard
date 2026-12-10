"""One simulated session's conditions, shared by both models so they face identical lines, pads, clocks, loads and
sync points: the same seed gives the same Session, and each model takes fresh Line objects from it."""

import math
from dataclasses import dataclass, field

import numpy as np

from . import lines as L
from . import pads as P

FIELD_HZ = 59.825                   # the Saturn's measured field rate (#20 S0FF11EF: ~1,916 ppm slow of the nominal
                                    # 59.94 Hz on both consoles; sim/calib/0ff11ef.json console.field_hz)
MAX_CONSOLES = 64
T0 = 1.0 / FIELD_HZ


@dataclass
class Config:
    seats: int = 10
    watchers: int = 2
    minutes: float = 20.0
    width: int = 1                      # bytes per pad (1: Saturn Bomberman)
    reads_per_field: int = 1            # the hook reads its FIFO once a field (2: the read-twice option)
    fifo_window_fields: float = 0.0     # the helper's window: no more than FIFO bytes in any this many fields (0: the
                                        # old even split, 1.5 over the reads; R11 claude/read2 ships 1.35 for reads at
                                        # both VBlank edges, LS_FIFO_WIN2_S; a mid-field timer read would take 1.0)
    read2_at: float = 0.5               # the second read's place, a share of the field after the first (VBlank edges:
                                        # 39 lines of 263 on, VBLANK_EDGES)
    read2_usable: bool = True           # the second read's bytes play sooner (the budget's read wait halves); False:
                                        # ls_read2 only fills the queue sooner, the step still takes it at the main read
    ppm: float = 50.0                   # each console's field rate is off by up to this many ppm
    round_s: tuple = (90.0, 150.0)      # play between sync points (a round end and its load)
    load_s: tuple = (0.4, 1.5)          # a player's load at a sync point (Satiator)
    watcher_load_s: tuple = (0.4, 1.5)
    pad_stats: dict = field(default_factory=dict)
    pads_file: str = None               # a recorded pad stream (simpads 1) instead of synthetic presses
    pause_ms: float = 100.0             # a stall episode this long or longer counts as a pause
    warm_s: float = 20.0                # the session's start is not measured (today's delay starts at 4 and climbs)
    boot_s: float = 0.05                # consoles boot within this much of each other
    # edge-decided
    edge_q: float = 0.999               # budgets are this quantile of each leg over the calibration window
    edge_path_q: float = 0.995          # the delay is this quantile of a press's whole path (#20 S0FF11EF, R11 05:17Z)
    edge_seat_delay: bool = False       # each seat its own delay from its own path, each console its own offset
    edge_seat_cap: int = 0              # ... at most this many frames over the median seat's (0: no cap)
    edge_seat_reeval: bool = False      # per-seat: each seat's delay re-evaluated every edge_reeval_s (helper EdgeSeats)
    edge_measure: str = "oracle"        # ... from: "oracle" (the line traces), "waits" (a wait's round trip only: the
                                        # helper's modem leg as claude/edge 43c8517 has it), "lead" (waits plus every
                                        # step's LEAD bracket: the newest bundle held at the step to its packet)
    edge_lead_phase: bool = True        # ... the read's phase still added to the measured budget (as EdgeDelay does)
    edge_path_down: str = "receiver"    # a seat's path budget ends on its worst receiver's down leg, or "own" (its own)
    edge_reeval_s: float = 60.0         # the delay is re-evaluated this often over the last this many seconds (0: fixed)
    calib_s: float = 60.0               # ... the session's first calib_s seconds (no oracle over the whole run)
    modem_budget: str = "median"        # the modem legs' budgets: the median seat's, or "max" (the worst seat's)
    edge_k: int = 2                     # frames each down packet repeats (repair without a go-back)
    edge_repair: str = "repeat"         # "repeat": edge_k fixed repeats; "loss": none, a lost or overrun packet is
                                        # resent when the hook's report shows it missing (R11 05:57Z)
    edge_wire: str = "change"           # "change" (the #20 coding) or "ls1" (today's bundles)
    edge_up_repeat: bool = True         # up packets repeat a change until the console sees it in a bundle
    edge_delay: int = 0                 # 0: from the budgets; else this fixed delay (the deadline's H is kept)
    edge_per_player: bool = False       # each seat its own delay d_i and each console its own offset (delays.py)
    edge_pp_modem: str = "own"          # per-player: each seat's own modem budgets, or "median" (the median seat's
                                        # for every seat, so only the internet legs differ between seats)
    hold_every_s: float = 1.0           # pacing: at most one held frame this often
    watcher_buffer_s: float = 1.5
    watcher_skip_waits: bool = True     # a late watcher skips a sync point's wait frames (LS_FREEZE proof pending)
    # today's host model
    host_delay0: int = 4                # LS_DELAY
    host_delay_cap: int = 0             # 0: what every hook holds (LS_QUEUE2 - 2); else today's delay stops here


VBLANK_EDGES = 39.0 / 263.0           # R11 (#20): ls_read2 at the other VBlank edge, 39 lines after the first read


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
    """Players are consoles 0..seats-1, watchers seats..seats+watchers-1; helper i serves console i. Player 0's
    helper is today's lockstep host."""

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
