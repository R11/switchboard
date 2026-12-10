"""The scenario matrix (#20: all good lines, a typical home mix, one bad player, a transcontinental group, and a
pathological set). Every number here is SYNTHETIC, chosen to be plausible, not measured: lab mode's traces replace
them (a scenario can name trace files per leg instead of profiles)."""

import copy

import numpy as np

from . import lines as L

MODEM = {       # one way, each direction of a Saturn <-> DreamPi call (14400, 8N1), base = RTT / 2
    "good": {"base_ms": 42, "jitter_ms": 2, "jitter_corr": 0.95,
             "spikes": {"per_min": 0.3, "ms": [60, 150], "len_ms": [100, 300]}},
    "home": {"base_ms": 48, "jitter_ms": 4, "jitter_corr": 0.95,
             "spikes": {"per_min": 1.0, "ms": [80, 250], "len_ms": [150, 500]}},
    "bad": {"base_ms": 58, "jitter_ms": 9, "jitter_corr": 0.95,
            "spikes": {"per_min": 4.0, "ms": [150, 450], "len_ms": [200, 1000]},
            "loss": {"p": 0.002, "burst": 3}},
    # R11's Beetle rehearsal (#20, 2026-12-05 05:53Z): a Mac Beetle on a 14400-modelled line of ~106 ms round trip
    # beside a MiSTer on the same LAN; "direct": that MiSTer's own leg, next to nothing
    "mac106": {"base_ms": 53, "jitter_ms": 4, "jitter_corr": 0.95,
               "spikes": {"per_min": 1.0, "ms": [60, 150], "len_ms": [100, 300]}},
    "direct": {"base_ms": 3, "jitter_ms": 0.5, "jitter_corr": 0.5},
    "noisy": {"base_ms": 45, "jitter_ms": 4, "jitter_corr": 0.95,        # error control off: bytes corrupted in bursts
              "loss": {"p": 0.01, "burst": 8}},
}

ACCESS = {      # one helper's internet access, added to the path between regions
    "fiber": {"base_ms": 2, "jitter_ms": 0.5, "loss": {"p": 0.0002, "burst": 1}},
    "cable": {"base_ms": 6, "jitter_ms": 2, "spikes": {"per_min": 0.5, "ms": [20, 60], "len_ms": [50, 200]},
              "loss": {"p": 0.001, "burst": 1}},
    "wifi": {"base_ms": 8, "jitter_ms": 4, "spikes": {"per_min": 2.0, "ms": [30, 120], "len_ms": [50, 300]},
             "loss": {"p": 0.003, "burst": 2}, "reorder": {"p": 0.002, "ms": 10}},
    "starlink": {"base_ms": 25, "jitter_ms": 6, "periodic": {"every_s": 15, "ms": 40, "len_ms": 100, "loss": 0.3},
                 "loss": {"p": 0.003, "burst": 3}},
    "bloat": {"base_ms": 8, "jitter_ms": 3, "spikes": {"per_min": 0.5, "ms": [200, 500], "len_ms": [1000, 3000]},
              "loss": {"p": 0.001, "burst": 1}},
}

REGION_MS = {   # one way between regions (the path's floor)
    ("e", "e"): 8, ("w", "w"): 8, ("eu", "eu"): 8, ("e", "w"): 35, ("e", "eu"): 45, ("w", "eu"): 70,
}


def region_ms(a, b, table=None):
    t = table or REGION_MS
    return t.get((a, b), t.get((b, a), REGION_MS.get((a, b), REGION_MS.get((b, a), 40))))


# The agreed geography case (#20, 19:03Z): 2 consoles on the US East Coast, 1 Central, 1 West. One way between
# cities = half the published average round trip, WonderNetwork's city-to-city pings (wondernetwork.com/pings,
# read 2026-12-04; data centre to data centre, so each home's access is added on top as in every scenario):
# New York-Boston 7.9, New York-Chicago 17.8, Boston-Chicago 19.6, New York-Los Angeles 66.4, Boston-Los Angeles
# 65.8, Chicago-Los Angeles 53.7 ms. SYNTHETIC: replaced by RIPE Atlas timelines later.
CITY_RTT_MS = {("nyc", "bos"): 7.9, ("nyc", "chi"): 17.8, ("bos", "chi"): 19.6, ("nyc", "lax"): 66.4,
               ("bos", "lax"): 65.8, ("chi", "lax"): 53.7}
CITY_MS = {k: v / 2.0 for k, v in CITY_RTT_MS.items()}
CITY_MS.update({(c, c): 4.0 for c in ("nyc", "bos", "chi", "lax")})
US_GEO = ("nyc", "bos", "chi", "lax")


def _modem(name, direction):
    p = copy.deepcopy(MODEM[name])
    p.update(leg="modem", dir=direction, rate_Bps=p.get("rate_Bps", L.MODEM_RATE), order="fifo")
    return p


def _path(acc_a, acc_b, base):
    """One direction of the internet path between two helpers: both accesses plus the regions' floor."""
    a, b = ACCESS[acc_a], ACCESS[acc_b]
    p = {"leg": "internet", "order": "free", "rate_Bps": None,
         "base_ms": base + a["base_ms"] + b["base_ms"],
         "jitter_ms": (a.get("jitter_ms", 0) ** 2 + b.get("jitter_ms", 0) ** 2) ** 0.5, "jitter_corr": 0.8}
    sp = [x["spikes"] for x in (a, b) if "spikes" in x]
    if sp:
        p["spikes"] = {"per_min": sum(s["per_min"] for s in sp), "ms": [min(s["ms"][0] for s in sp),
                       max(s["ms"][1] for s in sp)], "len_ms": [min(s["len_ms"][0] for s in sp),
                                                                max(s["len_ms"][1] for s in sp)]}
    ls = [x["loss"] for x in (a, b) if "loss" in x]
    if ls:
        p["loss"] = {"p": sum(x["p"] for x in ls), "burst": max(x["burst"] for x in ls)}
    for k in ("periodic", "reorder"):
        for x in (a, b):
            if k in x:
                p[k] = copy.deepcopy(x[k])
    return p


class Scenario:
    """modems[c]: each console's modem profile; access[c], region[c]: its helper's internet; drops: {console: (at
    fraction of the session, seconds)}; slow_watchers: watcher indexes (0-based) with a slow drive; files: {("up"|
    "down", c) or ("net", a, b): trace file} to replay measured traces instead."""

    def __init__(self, name, title, modems, access, region=None, drops=None, slow_watchers=(), files=None,
                 region_table=None):
        self.name, self.title = name, title
        self.region_table = region_table
        self.modems, self.access = modems, access
        self.region = region or (lambda c: "e")
        self.drops = drops or {}
        self.slow_watchers = slow_watchers
        self.files = files or {}

    def traces(self, s, rng):
        n, secs = s.n, s.seconds + 120.0
        seed = lambda *k: [s.seed, 4] + list(k)     # noqa: E731 - every trace its own stream
        for w in self.slow_watchers:
            if w < s.cfg.watchers:
                wr = np.random.default_rng([s.seed, 8, w])
                for row in s.loads:
                    row[s.cfg.seats + w] = wr.uniform(4.0, 8.0)
        own = lambda c: np.random.default_rng([s.seed, 5, c])     # noqa: E731 - each console's picks its own
        out = {"up": [], "down": [], "net": [[None] * n for _ in range(n)]}
        for c in range(n):
            m = self.modems(c, own(c))
            for d, key in (("up", 0), ("down", 1)):
                if (d, c) in self.files:
                    out[d].append(L.read_trace(self.files[(d, c)]))
                    continue
                p = _modem(m, d)
                if c in self.drops:
                    frac, ln = self.drops[c]
                    p["drop"] = {"at_s": frac * s.seconds, "len_s": ln}
                out[d].append(L.synth(p, secs, seed(c, key)))
        acc = [self.access(c, np.random.default_rng([s.seed, 9, c])) for c in range(n)]
        reg = [self.region(c) for c in range(n)]
        for a in range(n):
            for b in range(n):
                if a == b:
                    continue
                if ("net", a, b) in self.files:
                    out["net"][a][b] = L.read_trace(self.files[("net", a, b)])
                else:
                    base = region_ms(reg[a], reg[b], self.region_table)
                    out["net"][a][b] = L.synth(_path(acc[a], acc[b], base), secs,
                                               seed(100 + a, b))
        return out


def _mix(good, other, share):
    def pick(c, rng):
        return other if rng.random() < share else good
    return pick


def _home_access(c, rng):
    return "wifi" if rng.random() < 0.4 else "cable"


def matrix():
    """The five scenarios, each the same at every level of #20's test plan."""
    good = Scenario("all-good", "all good lines", lambda c, r: "good", lambda c, r: "fiber")
    home = Scenario("home-mix", "a typical home mix", _mix("good", "home", 0.3), _home_access)

    def one_bad_modem(c, rng):
        m = _mix("good", "home", 0.3)(c, rng)
        return "bad" if c == 3 else m
    bad = Scenario("one-bad", "one bad player (seat 4's modem)", one_bad_modem, _home_access)
    regions = ("e", "w", "eu")
    trans = Scenario("transcontinental", "three regions (US east, US west, Europe)", _mix("good", "home", 0.3),
                     _home_access, region=lambda c: regions[c % 3])

    def path_modem(c, rng):
        m = one_bad_modem(c, rng)
        return "noisy" if c == 5 else m

    def path_access(c, rng):
        a = _home_access(c, rng)
        return {6: "starlink", 7: "bloat"}.get(c, "wifi" if c >= 10 else a)
    patho = Scenario("pathological", "bad modem, burst loss, Starlink, bufferbloat, a dropped call, a slow watcher",
                     path_modem, path_access, drops={2: (0.4, 30.0)}, slow_watchers=(0,))
    return [good, home, bad, trans, patho]


def extra():
    """Scenarios outside the default matrix (name them with --scenarios)."""
    geo = Scenario("us-geo", "2 US East Coast (New York, Boston), 1 Central (Chicago), 1 West (Los Angeles)",
                   _mix("good", "home", 0.3), _home_access, region=lambda c: US_GEO[c % 4], region_table=CITY_MS)
    # R11's 2P A/B (#20, 05:53Z): the MiSTer (player 1) hosts; the Mac Beetle (player 2) is on the modelled modem
    mac = Scenario("mac-mister", "2P: a MiSTer and a Mac Beetle on a ~106 ms 14400-modelled line, one LAN",
                   lambda c, r: "mac106" if c == 1 else "direct", lambda c, r: "fiber",
                   region_table={("e", "e"): 0.5})
    return [geo, mac]


def by_name(name):
    for s in matrix() + extra():
        if s.name == name:
            return s
    raise KeyError("no scenario %r (have: %s)" % (name, ", ".join(s.name for s in matrix() + extra())))
