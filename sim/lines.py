"""Line models: one direction of one leg (a Saturn's modem leg, or the internet path between two helpers) as a
timeline of per-packet one-way delays, with loss, a rate cap and in-order delivery where the leg is a serial line.

A Trace is the timeline as measured or generated: packet send times and their one-way delays (lost: no delay).
A Line is a Trace resampled onto the simulator's fixed grid (GRID_HZ, sample and hold, looped when the run is longer
than the trace), plus the leg's rate cap and ordering. File format: README.md, "Trace files"."""

import math
from array import array

import numpy as np

GRID_HZ = 60.0                  # the line timeline's sample rate: one slot per (nominal) field
MODEM_BPS = 14400
MODEM_RATE = MODEM_BPS / 10.0   # bytes/s on an 8N1 line: 1440, a byte every 0.69 ms (design.md, lockstep)
LOST = -1.0

FORMAT = "simtrace 1"
META_KEYS = ("leg", "dir", "rate_Bps", "order", "base", "rtt_min_ms", "drops", "source")


class Trace:
    """Packet send times t (s, ascending) and one-way delays (s; nan: lost), with metadata:
    leg (modem | internet), dir, rate_Bps (serialisation cap, or None), order (fifo | free),
    base (absolute | variation: delay is the variation over the direction's own minimum, and rtt_min_ms is the
    modem leg's round-trip minimum, split half each way and labelled uncalibrated), drops [(at_s, len_s)]: a dropped
    call (every packet in it lost, and the seat's console leaves the session)."""

    def __init__(self, t, delay, meta=None):
        self.t = np.asarray(t, dtype=np.float64)
        self.delay = np.asarray(delay, dtype=np.float64)
        if self.t.shape != self.delay.shape or self.t.ndim != 1 or len(self.t) == 0:
            raise ValueError("a trace needs matching, non-empty t and delay")
        if np.any(np.diff(self.t) < 0):
            raise ValueError("trace times must ascend")
        self.meta = dict(meta or {})
        self.meta.setdefault("order", "fifo" if self.meta.get("leg") == "modem" else "free")
        self.meta.setdefault("base", "absolute")
        self.meta.setdefault("drops", [])

    def absolute(self):
        """One-way delays in seconds: a variation trace gets half the round-trip minimum added (uncalibrated split)."""
        if self.meta.get("base") == "variation":
            rtt_min = float(self.meta.get("rtt_min_ms") or 0.0) / 1000.0
            return self.delay + rtt_min / 2.0
        return self.delay

    def span(self):
        """Seconds the trace covers before it loops: its length plus one median packet spacing."""
        if len(self.t) == 1:
            return 1.0 / GRID_HZ
        return float(self.t[-1] - self.t[0] + np.median(np.diff(self.t)))

    def resample(self, n, hz=GRID_HZ):
        """n grid slots of delay (s; nan lost): each slot takes the latest packet sent at or before it (looped)."""
        d = self.absolute()
        g = (np.arange(n) / hz) % self.span() + self.t[0]
        i = np.searchsorted(self.t, g, side="right") - 1
        i[i < 0] = 0
        return d[i]

    def loss(self):
        return float(np.mean(np.isnan(self.delay)))


def write_trace(path, trace):
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write("# %s\n" % FORMAT)
        for k in META_KEYS:
            v = trace.meta.get(k)
            if v is None or v == []:
                continue
            if k == "drops":
                v = ";".join("%.3f+%.3f" % (a, b) for a, b in v)
            f.write("# %s: %s\n" % (k, v))
        f.write("t_ms,delay_ms\n")
        for t, d in zip(trace.t, trace.delay):
            f.write("%.3f,%s\n" % (t * 1000.0, "" if math.isnan(d) else "%.3f" % (d * 1000.0)))


def read_trace(path):
    meta, ts, ds, seen_format, header = {}, [], [], False, False
    with open(path, encoding="ascii") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                body = line[1:].strip()
                if body == FORMAT:
                    seen_format = True
                elif ":" in body:
                    k, v = (x.strip() for x in body.split(":", 1))
                    meta[k] = v
                continue
            if not header:
                if line.replace(" ", "") != "t_ms,delay_ms":
                    raise ValueError("%s: expected the header t_ms,delay_ms" % path)
                header = True
                continue
            a, _, b = line.partition(",")
            ts.append(float(a) / 1000.0)
            ds.append(float(b) / 1000.0 if b.strip() else float("nan"))
    if not seen_format:
        raise ValueError("%s: not a %s file" % (path, FORMAT))
    if "rate_Bps" in meta:
        meta["rate_Bps"] = None if meta["rate_Bps"] in ("", "none") else float(meta["rate_Bps"])
    if "rtt_min_ms" in meta:
        meta["rtt_min_ms"] = float(meta["rtt_min_ms"])
    drops = []
    for part in (meta.pop("drops", "") or "").split(";"):
        if part.strip():
            a, b = part.split("+")
            drops.append((float(a), float(b)))
    meta["drops"] = drops
    return Trace(ts, ds, meta)


class Line:
    """A trace on the grid, as the simulator uses it. send() is a real packet on a serial leg (rate cap, FIFO
    order, the line's state moves on); eff() is a stream that repeats a frame in every packet until it gets through
    (one packet a grid slot), so it gives the first arrival of something first sent at t."""

    def __init__(self, delay_grid, rate=None, fifo=False, hz=GRID_HZ, name="", drops=()):
        d = np.asarray(delay_grid, dtype=np.float64)
        self.n = len(d)
        self.hz = hz
        self.rate = rate
        self.fifo = fifo
        self.name = name
        self.drops = list(drops)
        ok = ~np.isnan(d)
        self.d = array("f", np.where(ok, d, LOST).astype(np.float32).tobytes())
        # first delivery when every grid slot from i on repeats the packet: wait (j - i) slots, then that delay
        idx = np.arange(2 * self.n)
        okk = np.concatenate([ok, ok])
        dd = np.concatenate([d, d])
        nxt = np.where(okk, idx, 4 * self.n)
        nxt = np.minimum.accumulate(nxt[::-1])[::-1][:self.n]
        eff = np.full(self.n, math.inf)
        has = nxt < 2 * self.n
        eff[has] = (nxt[has] - idx[:self.n][has]) / hz + dd[nxt[has]]
        self.e = array("f", eff.astype(np.float32).tobytes())
        self.busy = 0.0
        self.last = 0.0

    @classmethod
    def from_trace(cls, trace, n, name=""):
        return cls(trace.resample(n), rate=trace.meta.get("rate_Bps"), fifo=trace.meta.get("order") == "fifo",
                   name=name, drops=trace.meta.get("drops", ()))

    def slot(self, t):
        return int(t * self.hz) % self.n

    def peek(self, t):
        """The one-way delay of a packet sent at t, or None (lost), with no effect on the line."""
        d = self.d[int(t * self.hz) % self.n]
        return None if d < 0 else d

    def eff(self, t):
        """Seconds from t until something first sent at t and repeated every slot after it arrives (inf: never)."""
        return self.e[int(t * self.hz) % self.n]

    def send(self, t, nbytes):
        """(start, arrival of its last byte or None when lost). A rate-capped line sends one packet at a time; a
        FIFO line never delivers one before the packet sent ahead of it."""
        start = t
        if self.rate:
            if start < self.busy:
                start = self.busy
            self.busy = start + nbytes / self.rate
            end = self.busy
        else:
            end = start
        d = self.d[int(start * self.hz) % self.n]
        if d < 0:
            return start, None
        arr = end + d
        if self.fifo:
            # a serial line hands its bytes on in order and never faster than its rate (a modem's buffer draining
            # after a resend delivers back to back)
            floor = self.last + (nbytes / self.rate if self.rate else 0.0)
            if arr < floor:
                arr = floor
            self.last = arr
        return start, arr

    def _window(self, a, t0, t1):
        """The grid over [t0, t1), less any dropped call and the second before it (a call drop is an event the
        models handle, not the line's behaviour)."""
        i0, i1 = int(t0 * self.hz), self.n if t1 is None else min(self.n, int(t1 * self.hz))
        keep = np.ones(self.n, dtype=bool)
        for at, ln in self.drops:
            keep[max(0, int((at - 1.0) * self.hz)):int((at + ln) * self.hz)] = False
        return a[i0:i1][keep[i0:i1]]

    def quantile(self, q, t0=0.0, t1=None):
        """The q quantile of the one-way delay (lost packets excluded) over [t0, t1) of the grid."""
        w = self._window(np.frombuffer(self.d, dtype=np.float32), t0, t1)
        w = w[w >= 0]
        return float(np.quantile(w, q)) if len(w) else math.inf

    def eff_quantile(self, q, t0=0.0, t1=None):
        """The q quantile of eff() over [t0, t1): delay plus the wait for a repeat to get through."""
        w = self._window(np.frombuffer(self.e, dtype=np.float32), t0, t1)
        w = w[np.isfinite(w)]
        return float(np.quantile(w, q)) if len(w) else math.inf

    def dropped_at(self, t):
        """The dropped call this time falls in, (at, len), or None."""
        for a, n in self.drops:
            if a <= t < a + n:
                return a, n
        return None


# -- synthetic generators ------------------------------------------------------------------------------------------

def _ar_noise(rng, n, corr):
    """Unit-variance noise correlated slot to slot (an AR(1) process, made by convolution)."""
    e = rng.standard_normal(n)
    if corr <= 0:
        return e
    k = int(min(n, max(1, math.ceil(math.log(1e-3) / math.log(corr)))))
    kern = corr ** np.arange(k)
    x = np.convolve(e, kern)[:n]
    return x / math.sqrt(np.sum(kern ** 2))


def _gilbert(rng, n, p, burst):
    """Bursty loss (Gilbert-Elliott, everything lost in the bad state): mean loss p, mean burst length `burst`."""
    lost = np.zeros(n, dtype=bool)
    if p <= 0:
        return lost
    burst = max(1.0, float(burst))
    good = burst * (1.0 - p) / p
    i, bad = 0, rng.random() < p
    while i < n:
        m = int(rng.geometric(1.0 / (burst if bad else good)))
        if bad:
            lost[i:i + m] = True
        i += m
        bad = not bad
    return lost


def synth(profile, seconds, seed, hz=GRID_HZ):
    """A Trace from a synthetic profile (a dict; README.md, "Synthetic profiles"), one packet per grid slot.

    base_ms, jitter_ms, jitter_corr: a floor plus correlated jitter (never below the floor less 2 sd, nor 0.5 ms).
    spikes: {per_min, ms: [lo, hi], len_ms: [lo, hi]} - a queue that fills at once and drains linearly
            (a V.42 resend, Wi-Fi, bufferbloat).
    loss: {p, burst} - bursty loss.
    periodic: {every_s, ms, len_ms, loss} - e.g. a Starlink handover every 15 s.
    reorder: {p, ms} - a packet held back this much more (internet legs).
    drop: {at_s, len_s} - a dropped call: everything lost, and the console leaves the session.
    leg, dir, rate_Bps, order: copied to the trace's metadata."""
    rng = np.random.default_rng(seed)
    n = int(math.ceil(seconds * hz)) + 1
    base = float(profile.get("base_ms", 20.0))
    sd = float(profile.get("jitter_ms", 0.0))
    d = np.full(n, base)
    if sd > 0:
        d = d + sd * _ar_noise(rng, n, float(profile.get("jitter_corr", 0.9)))
        d = np.maximum(d, max(0.5, base - 2 * sd))
    sp = profile.get("spikes")
    if sp and sp.get("per_min", 0) > 0:
        k = rng.poisson(sp["per_min"] * seconds / 60.0)
        for _ in range(k):
            at = int(rng.integers(0, n))
            ln = max(1, int(rng.uniform(*sp["len_ms"]) / 1000.0 * hz))
            h = rng.uniform(*sp["ms"])
            seg = d[at:at + ln]
            seg += h * (1.0 - np.arange(len(seg)) / ln)
    lost = _gilbert(rng, n, float(profile.get("loss", {}).get("p", 0.0)), profile.get("loss", {}).get("burst", 1))
    per = profile.get("periodic")
    if per:
        every = int(per["every_s"] * hz)
        ln = max(1, int(per["len_ms"] / 1000.0 * hz))
        ph = int(rng.integers(0, max(1, every)))
        for at in range(ph, n, every):
            d[at:at + ln] += per.get("ms", 0.0)
            if per.get("loss", 0.0) > 0:
                lost[at:at + ln] |= rng.random(len(lost[at:at + ln])) < per["loss"]
    ro = profile.get("reorder")
    if ro and ro.get("p", 0) > 0:
        m = rng.random(n) < ro["p"]
        d[m] += ro["ms"]
    drops = []
    dr = profile.get("drop")
    if dr:
        a = int(dr["at_s"] * hz)
        lost[a:a + int(dr["len_s"] * hz)] = True
        drops.append((float(dr["at_s"]), float(dr["len_s"])))
    delay = np.where(lost, np.nan, d / 1000.0)
    meta = {k: profile[k] for k in ("leg", "dir", "rate_Bps", "order") if k in profile}
    meta["drops"] = drops
    meta["source"] = "synthetic seed=%s" % (seed if isinstance(seed, int) else "-".join(map(str, seed)))
    return Trace(np.arange(n) / hz, delay, meta)
