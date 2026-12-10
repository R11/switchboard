"""Calibration profiles from real sessions (sim/calib/*.json, each with its provenance) and the scenarios they make."""

import copy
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


def scenario(n_players, name="0ff11ef", modem_rtt_ms=None, modem_rate_Bps=None):
    """n_players consoles on these two homes' measured lines (A, B) and the synthetic third home (C), in turn;
    every helper on the measured access, A-B on the measured internet path, C beside them on a synthetic one.
    modem_rtt_ms: a faster (or slower) modem leg, every home's base moved by the same amount so A's median round trip
    is this (R11 #20 06:56Z: the UART at divisor 4, 28.8k DTE, took it from 121 to 84 ms); the jitter, the spikes and
    the line's 1440 B/s are kept, assumptions. modem_rate_Bps: the bytes' rate into the Saturn's UART instead (2880:
    divisor 4's 28.8k DTE, or a V.34 28.8k line; a burst after a spike then arrives twice as fast)."""
    p = load(name)
    homes = ("A", "B", "C")
    tag = ""
    if modem_rtt_ms is not None or modem_rate_Bps is not None:
        shift = 0.0
        if modem_rtt_ms is not None:
            tag += "-rtt%g" % modem_rtt_ms
            shift = (modem_rtt_ms - p["modem"]["A"]["rtt_ms"]["p50"]) / 2.0
        if modem_rate_Bps is not None:
            tag += "-%gBps" % modem_rate_Bps
        for h in homes:
            m = copy.deepcopy(S.MODEM["%s-%s" % (p["name"], h)])
            m["base_ms"] = m["base_ms"] + shift
            if modem_rate_Bps is not None:
                m["rate_Bps"] = float(modem_rate_Bps)
            S.MODEM["%s-%s%s" % (p["name"], h, tag)] = m
    r = p["sim"]["region_ms"]
    table = {("A", "A"): r["ab"], ("B", "B"): r["ab"], ("C", "C"): r["ab"], ("A", "B"): r["ab"],
             ("A", "C"): r["ac"], ("B", "C"): r["bc"]}
    return S.Scenario("%s-%dp%s" % (p["name"], n_players, tag),
                      "%d players on S0FF11EF's lines (+ a synthetic home)%s" % (
                          n_players, " (modem %s)" % tag[1:] if tag else ""),
                      lambda c, rng: "%s-%s%s" % (p["name"], homes[c % 3], tag), lambda c, rng: "%s-home" % p["name"],
                      region=lambda c: homes[c % 3], region_table=table)
