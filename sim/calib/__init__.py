"""Calibration profiles from real sessions (sim/calib/*.json, each with its provenance) and the scenarios they make."""

import json
import os

from .. import scenarios as S

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name="0ff11ef"):
    with open(os.path.join(HERE, name + ".json"), encoding="utf-8") as f:
        p = json.load(f)
    sim = p["sim"]
    for home in ("A", "B", "C"):
        S.MODEM["%s-%s" % (p["name"], home)] = {k: v for k, v in sim["modem_" + home].items() if k != "note"}
    S.ACCESS["%s-home" % p["name"]] = sim["access"]
    return p


def scenario(n_players, name="0ff11ef"):
    """n_players consoles on these two homes' measured lines (A, B) and the synthetic third home (C), in turn;
    every helper on the measured access, A-B on the measured internet path, C beside them on a synthetic one."""
    p = load(name)
    homes = ("A", "B", "C")
    r = p["sim"]["region_ms"]
    table = {("A", "A"): r["ab"], ("B", "B"): r["ab"], ("C", "C"): r["ab"], ("A", "B"): r["ab"],
             ("A", "C"): r["ac"], ("B", "C"): r["bc"]}
    return S.Scenario("%s-%dp" % (p["name"], n_players), "%d players on S0FF11EF's lines (+ a synthetic home)" % n_players,
                      lambda c, rng: "%s-%s" % (p["name"], homes[c % 3]), lambda c, rng: "%s-home" % p["name"],
                      region=lambda c: homes[c % 3], region_table=table)
