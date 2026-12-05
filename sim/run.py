"""Runs: one model on one scenario and seed, the scenario matrix for every variant, the aggregate and its table."""

import array
import dataclasses
import math
import time

from . import scenarios as SC
from .edge_model import EdgeModel
from .host_model import HostFloorModel, HostLoopModel, HostLoopWaitModel, HostModel, HostPaceModel
from .session import Config, Session

MODELS = {"host": HostModel, "host+loop": HostLoopModel, "host+loop/wait": HostLoopWaitModel,
          "host+loop+pace": HostPaceModel, "host+loop+floor": HostFloorModel, "edge": EdgeModel}
VARIANTS = ("host", "edge", "edge@host")    # edge@host: edge-decided at today's model's mean delay (same seed)
# host+loop: today's, the ask timed over the whole loop; edge@loop: edge-decided at host+loop's mean delay;
# edge+pp: edge-decided with each seat's own delay (delays.py); edge+pp/med: the same with the median modem budgets.
# host+loop/wait: host+loop with a sync point still waiting for every watcher (before aether-watcher-detach).
# host+loop+pace: host+loop with the helper's pace-setter rule (main 85ae3a0); host+loop+floor: aether-lower-rule.
ORDER = ("host", "host+loop", "host+loop/wait", "host+loop+pace", "host+loop+floor", "edge", "edge@host", "edge@loop", "edge+pp", "edge+pp/med")
LABEL = "synthetic, not measured"


class Broken(AssertionError):
    """A run broke an invariant that holds by construction (a desync, a frame played before its inputs)."""


def run_one(scenario, cfg, seed, model, edge_delay=0, keep=None):
    """One model's summary. keep: a list the model is appended to (its players' trace, for the watcher check)."""
    c = dataclasses.replace(cfg, edge_delay=edge_delay) if edge_delay else cfg
    t = time.perf_counter()
    m = MODELS[model](Session(c, scenario, seed))
    if keep is not None:
        m.keep_players = True
        keep.append(m)
    r = m.run()
    r.update(scenario=scenario.name, seed=seed, minutes=c.minutes, seats=c.seats, watchers=c.watchers,
             wall_s=round(time.perf_counter() - t, 3))
    if r["W6_desyncs"] or r["invariant_violations"]:
        raise Broken("%s/%s seed %d: %d desyncs, %d violations" % (scenario.name, model, seed, r["W6_desyncs"],
                                                                   r["invariant_violations"]))
    return r


def players_differ(a, b):
    """Seconds of the largest difference between two runs' player run times, and whether their decided streams
    are identical (traces from EdgeModel.players_trace)."""
    worst = 0.0
    for x, y in zip(a[0], b[0]):
        x, y = array.array("d", x), array.array("d", y)
        if len(x) != len(y):
            return math.inf, False
        for p, q in zip(x, y):
            if abs(p - q) > worst:
                worst = abs(p - q)
    return worst, a[1] == b[1]


def watcher_effect(scenario, cfg, seed, with_watchers=None):
    """Edge-decided, W4: every player's run times and decided frames with the watchers in and with none."""
    if with_watchers is None:
        e = EdgeModel(Session(cfg, scenario, seed), keep_players=True)
        e.run()
        with_watchers = e.players_trace
    e = EdgeModel(Session(dataclasses.replace(cfg, watchers=0), scenario, seed), keep_players=True)
    e.run()
    return players_differ(with_watchers, e.players_trace)


def _one(job):
    name, cfg, seed, variant, check = job
    sc = SC.by_name(name)
    out = []
    host = loop = None
    for v in variant:
        if v == "host":
            host = run_one(sc, cfg, seed, "host")
            host["variant"] = "host"
            out.append(host)
        elif v == "host+loop":
            loop = run_one(sc, cfg, seed, "host+loop")
            loop["variant"] = "host+loop"
            out.append(loop)
        elif v in ("host+loop/wait", "host+loop+pace", "host+loop+floor"):
            r = run_one(sc, cfg, seed, v)
            r["variant"] = v
            out.append(r)
        elif v == "edge@loop":
            if loop is None:
                loop = run_one(sc, cfg, seed, "host+loop")
            d = int(round(loop["delay_frames"]["mean"]))
            r = run_one(sc, cfg, seed, "edge", edge_delay=d)
            r["variant"] = "edge@loop"
            out.append(r)
        elif v in ("edge+pp", "edge+pp/med"):        # /med: the median seat's modem budgets for every seat
            pcfg = dataclasses.replace(cfg, edge_per_player=True,
                                       edge_pp_modem="median" if v.endswith("/med") else "own")
            kept = []
            r = run_one(sc, pcfg, seed, "edge", keep=kept)
            r["variant"] = v
            if check and cfg.watchers:
                worst, same = watcher_effect(sc, pcfg, seed, kept[0].players_trace)
                if worst != 0.0 or not same:
                    raise Broken("%s seed %d: a watcher moved a player by %.6f s (per-player)" % (name, seed, worst))
                r["W4_watcher_delay_s_per_session_h"] = worst
                r["W4_checked_without_watchers"] = True
            out.append(r)
        elif v == "edge":
            kept = []
            r = run_one(sc, cfg, seed, "edge", keep=kept)
            r["variant"] = "edge"
            if check and cfg.watchers:
                worst, same = watcher_effect(sc, cfg, seed, kept[0].players_trace)
                if worst != 0.0 or not same:
                    raise Broken("%s seed %d: a watcher moved a player by %.6f s" % (name, seed, worst))
                r["W4_watcher_delay_s_per_session_h"] = worst
                r["W4_checked_without_watchers"] = True
            out.append(r)
        elif v == "edge@host":
            if host is None:
                host = run_one(sc, cfg, seed, "host")
            d = int(round(host["delay_frames"]["mean"]))
            r = run_one(sc, cfg, seed, "edge", edge_delay=d)
            r["variant"] = "edge@host"
            out.append(r)
    return out


def matrix(cfg, seeds, names=None, variants=VARIANTS, jobs=1, check=True, progress=None):
    names = names or [s.name for s in SC.matrix()]
    for nm in names:
        SC.by_name(nm)      # an unknown scenario fails here, before any worker starts
    work = [(nm, cfg, sd, tuple(variants), check) for nm in names for sd in seeds]
    res = []
    if jobs > 1:
        import multiprocessing
        with multiprocessing.Pool(jobs) as pool:
            for r in pool.imap(_one, work):
                res += r
                if progress:
                    progress(r)
    else:
        for w in work:
            r = _one(w)
            res += r
            if progress:
                progress(r)
    return res


def aggregate(results):
    """Per scenario and variant: rates over all seeds' player-hours, worst cases over all seeds."""
    groups = {}
    for r in results:
        groups.setdefault((r["scenario"], r["variant"]), []).append(r)
    out = []
    for (sc, v), rs in groups.items():
        ph = sum(r["player_hours"] for r in rs) or 1e-9
        wh = sum(r["watcher_hours"] for r in rs) or 1e-9
        sh = sum(r["session_hours"] for r in rs) or 1e-9
        rate = lambda k: sum(r[k] * r["player_hours"] for r in rs) / ph     # noqa: E731
        srate = lambda k: sum(r[k] * r["session_hours"] for r in rs) / sh   # noqa: E731
        sub = lambda k, j: sum(r[k][j] * r["player_hours"] for r in rs) / ph  # noqa: E731
        presses = sum(r["W3_presses"] for r in rs) or 1
        per1000 = lambda k: sum(r[k] * r["W3_presses"] for r in rs) / presses   # noqa: E731
        dl = [r["delay_frames"] for r in rs]
        w1 = [r["W1_down_bytes_per_field"] for r in rs]
        out.append({
            "scenario": sc, "variant": v, "seeds": len(rs), "player_hours": ph, "watcher_hours": wh,
            "pauses_per_10h": rate("pauses_per_10h"),
            "W7_pauses_per_10h": {k: sub("W7_pauses_per_10h", k) for k in ("modem", "internet", "clock")},
            "pauses_from_another_players_line_per_10h": rate("pauses_from_another_players_line_per_10h"),
            "W2_stalls_per_h": rate("W2_stalls_per_h"),
            "W7_stalls_per_h": {k: sub("W7_stalls_per_h", k) for k in ("modem", "internet", "clock")},
            "W3_presses": presses,
            "W3_moved1_per_1000": per1000("W3_moved1_per_1000"),
            "W3_moved_more_per_1000": per1000("W3_moved_more_per_1000"),
            "presses_lost": sum(r["presses_lost"] for r in rs),
            "delay": {"fixed": sorted({x["fixed"] for x in dl if x["fixed"] is not None}) or None,
                      "mean": sum(x["mean"] * r["player_hours"] for x, r in zip(dl, rs)) / ph,
                      "min": min(x["min"] for x in dl), "max": max(x["max"] for x in dl),
                      "bundles_at": _sum_keys(x.get("bundles_at", {}) for x in dl),
                      "stalls_at": _sum_keys(x.get("stalls_at", {}) for x in dl)},
            "W1": {"mean": sum(x["mean"] * r["player_hours"] for x, r in zip(w1, rs)) / ph,
                   "p99": max(x["p99"] for x in w1), "max": max(x["max"] for x in w1),
                   "budget_mean": w1[0]["budget_mean"]},
            "overruns": sum(r["overruns"] for r in rs),
            "session_hours": sh,
            "W4_watcher_delay_s_per_session_h": srate("W4_watcher_delay_s_per_session_h"),
            "W4_watcher_raised_delay_frames": sum(r["W4_watcher_raised_delay_frames"] for r in rs),
            "watchers_detached": sum(r.get("watchers_detached", 0) for r in rs),
            "W5_pacing_holds_per_session_h": srate("W5_pacing_holds_per_session_h"),
            "watcher_stalls_per_h": sum(r["watcher_stalls_per_h"] * r["watcher_hours"] for r in rs) / wh,
            "W6_desyncs": sum(r["W6_desyncs"] for r in rs),
            "dropped_consoles": sum(len(r["dropped_consoles"]) for r in rs),
            "per_seat": {k: [sum(x) for x in zip(*(r["per_seat"][k] for r in rs))] for k in rs[0]["per_seat"]},
            "per_player_delay": [r["edge_per_player"] for r in rs if "edge_per_player" in r] or None,
        })
    order = {s.name: i for i, s in enumerate(SC.matrix() + SC.extra())}
    out.sort(key=lambda a: (order.get(a["scenario"], 99), ORDER.index(a["variant"])
                            if a["variant"] in ORDER else 9))
    return out


def _sum_keys(dicts):
    out = {}
    for d in dicts:
        for k, v in d.items():
            out[int(k)] = out.get(int(k), 0) + v
    return dict(sorted(out.items()))


def _f(x, nd=1):
    return "%.*f" % (nd, x)


def table(agg, cfg, seeds):
    head = ("| scenario | model | pauses / 10 player-h: all (modem, internet, clock) | from another player's line "
            "| stalls / player-h | presses moved per 1000: 1 frame, >1 | presses lost | delay, frames "
            "| into each Saturn, B/field: mean, p99, max | overruns | watcher-caused player delay, s per session-h "
            "| pacing holds per session-h | watcher stalls / watcher-h | desyncs |")
    rows = [head, "|" + "---|" * 14]
    for a in agg:
        w7 = a["W7_pauses_per_10h"]
        d = a["delay"]
        delay = ("%s fixed" % "/".join(str(x) for x in d["fixed"])) if d["fixed"] else \
            "%s avg (%d-%d)" % (_f(d["mean"]), d["min"], d["max"])
        w4 = a["W4_watcher_delay_s_per_session_h"]
        rows.append("| %s | %s | %s (%s, %s, %s) | %s | %s | %s, %s | %d | %s | %s, %d, %d (budget %s) | %d | %s%s "
                    "| %s | %s | %d |" % (
                        a["scenario"], a["variant"], _f(a["pauses_per_10h"]), _f(w7["modem"]), _f(w7["internet"]),
                        _f(w7["clock"]), _f(a["pauses_from_another_players_line_per_10h"]),
                        _f(a["W2_stalls_per_h"]), _f(a["W3_moved1_per_1000"], 2),
                        _f(a["W3_moved_more_per_1000"], 2), a["presses_lost"], delay, _f(a["W1"]["mean"]),
                        a["W1"]["p99"], a["W1"]["max"], _f(a["W1"]["budget_mean"]), a["overruns"], _f(w4, 2),
                        " (+%d frames raised)" % a["W4_watcher_raised_delay_frames"]
                        if a["W4_watcher_raised_delay_frames"] else "",
                        _f(a["W5_pacing_holds_per_session_h"]), _f(a["watcher_stalls_per_h"]), a["W6_desyncs"]))
    hours = sum(a["player_hours"] for a in agg)
    note = ("**%s.** %d seats + %d watchers, %g min x %d seeds per scenario (%.1f player-hours in all), "
            "%d-byte pads, FIFO read %s a field. A pause is a wait of %g ms or more." % (
                LABEL.capitalize(), cfg.seats, cfg.watchers, cfg.minutes, len(seeds), hours, cfg.width,
                "once" if cfg.reads_per_field == 1 else "twice", cfg.pause_ms))
    return note + "\n\n" + "\n".join(rows) + "\n"


def default_config(**kw):
    return dataclasses.replace(Config(), **kw)
