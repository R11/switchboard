"""python -m sim matrix | run | trace | twin  (python -m sim <command> -h for each)"""

import argparse
import dataclasses
import json
import sys
import time

from . import LABEL_NOTE, lines, run, scenarios, twin
from .session import Config


def _cfg(a):
    kw = dict(seats=a.seats, watchers=a.watchers, minutes=a.minutes, width=a.width, reads_per_field=a.reads,
              edge_q=a.edge_q, edge_k=a.edge_k, edge_repair=a.edge_repair, edge_wire=a.edge_wire, pause_ms=a.pause_ms, hold_every_s=a.hold_every,
              host_delay_cap=a.delay_cap, fifo_window_fields=a.fifo_window, read2_at=a.read2_at,
              read2_usable=not a.read2_queue_only)
    if a.pads:
        kw["pads_file"] = a.pads
    return dataclasses.replace(Config(), **kw)


def _common(p):
    p.add_argument("--seats", type=int, default=10)
    p.add_argument("--watchers", type=int, default=2)
    p.add_argument("--minutes", type=float, default=Config.minutes, help="each session's length")
    p.add_argument("--width", type=int, default=1, choices=(1, 2), help="bytes per pad")
    p.add_argument("--reads", type=int, default=1, choices=(1, 2), help="FIFO reads a field")
    p.add_argument("--fifo-window", type=float, default=0.0,
                   help="the helper's FIFO window in fields (0: 1.5 over the reads; claude/read2 ships 1.35)")
    p.add_argument("--read2-at", type=float, default=Config.read2_at,
                   help="the second read's place, a share of the field (VBlank edges: 0.148; mid-field timer: 0.5)")
    p.add_argument("--read2-queue-only", action="store_true",
                   help="the second read only fills the queue (ls_read2): the budget's read wait stays a field")
    p.add_argument("--edge-q", type=float, default=Config.edge_q, help="edge budgets' quantile")
    p.add_argument("--edge-k", type=int, default=Config.edge_k, help="frames each down packet repeats")
    p.add_argument("--edge-repair", choices=("repeat", "loss"), default=Config.edge_repair,
                   help="fixed edge_k repeats, or resend only what the hook reports missing")
    p.add_argument("--edge-wire", default=Config.edge_wire, choices=("change", "ls1"),
                   help="edge down stream: the change coding, or today's bundles")
    p.add_argument("--hold-every", type=float, default=Config.hold_every_s, help="pacing: at most a hold this often")
    p.add_argument("--pause-ms", type=float, default=Config.pause_ms)
    p.add_argument("--delay-cap", type=int, default=0, help="today's model: the delay never rises past this (0: the hooks' limit)")
    p.add_argument("--pads", help="a recorded pad stream (simpads 1)")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sim", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("matrix", help="every scenario x every model; a comparison table and JSON")
    _common(m)
    m.add_argument("--seeds", type=int, default=3)
    m.add_argument("--first-seed", type=int, default=1)
    m.add_argument("--scenarios", help="comma-separated (default: all)")
    m.add_argument("--variants", default=",".join(run.VARIANTS))
    m.add_argument("--jobs", type=int, default=1, help="processes (default 1)")
    m.add_argument("--no-watcher-check", action="store_true")
    m.add_argument("--json")
    m.add_argument("--table")
    r = sub.add_parser("run", help="one model on one scenario and seed")
    _common(r)
    r.add_argument("--scenario", default="home-mix")
    r.add_argument("--model", default="edge", choices=sorted(run.MODELS))
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--edge-delay", type=int, default=0)
    t = sub.add_parser("trace", help="write a synthetic trace file (simtrace 1)")
    t.add_argument("--modem", help="a modem profile: " + ", ".join(scenarios.MODEM))
    t.add_argument("--access", help="an internet path: ACCESS+ACCESS@MS (" + ", ".join(scenarios.ACCESS) + ")")
    t.add_argument("--dir", default="down")
    t.add_argument("--minutes", type=float, default=5.0)
    t.add_argument("--seed", type=int, default=1)
    t.add_argument("--out", required=True)
    w = sub.add_parser("twin", help="a simulated session's summary against a real one's")
    w.add_argument("--sim", required=True, help="a run's JSON (python -m sim run --json)")
    w.add_argument("--real", required=True, help="the real session's fields (JSON keyed by sim.twin.FIELDS)")
    r.add_argument("--json")
    a = ap.parse_args(argv)

    if a.cmd == "matrix":
        cfg = _cfg(a)
        seeds = list(range(a.first_seed, a.first_seed + a.seeds))
        names = a.scenarios.split(",") if a.scenarios else None
        t0 = time.time()
        res = run.matrix(cfg, seeds, names, a.variants.split(","), a.jobs, not a.no_watcher_check,
                         progress=lambda rs: print("  %s seed %d: %s" % (rs[0]["scenario"], rs[0]["seed"], ", ".join(
                             "%s %.1fs" % (x["variant"], x["wall_s"]) for x in rs)), file=sys.stderr))
        agg = run.aggregate(res)
        tab = run.table(agg, cfg, seeds)
        print(tab)
        wall = time.time() - t0
        ph = sum(x["player_hours"] for x in res)
        print("%.0f simulated player-minutes in %.0f s: %.0f player-minutes a second" % (ph * 60, wall,
                                                                                         ph * 60 / wall))
        if a.table:
            with open(a.table, "w", encoding="utf-8") as f:
                f.write(tab)
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump({"label": run.LABEL, "note": LABEL_NOTE, "config": dataclasses.asdict(cfg),
                           "seeds": seeds, "aggregate": agg, "runs": res}, f, indent=1, default=str)
    elif a.cmd == "run":
        cfg = _cfg(a)
        res = run.run_one(scenarios.by_name(a.scenario), cfg, a.seed, a.model, a.edge_delay)
        res["label"] = run.LABEL
        print(json.dumps(res, indent=1, default=str))
        if a.json:
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(res, f, indent=1, default=str)
    elif a.cmd == "trace":
        if bool(a.modem) == bool(a.access):
            ap.error("give --modem or --access")
        if a.modem:
            p = scenarios._modem(a.modem, a.dir)
        else:
            acc, _, ms = a.access.partition("@")
            x, _, y = acc.partition("+")
            p = scenarios._path(x, y or x, float(ms or 0))
        lines.write_trace(a.out, lines.synth(p, a.minutes * 60.0, a.seed))
    elif a.cmd == "twin":
        with open(a.sim, encoding="utf-8") as f:
            sim = json.load(f)
        res = twin.twin_check(sim, twin.RealSummary.from_json(a.real))
        print(twin.report(res))
        return 0 if res["ok"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
