"""The twin check (#20, level 3): a simulated session against the real session it models, metric by metric, before
the simulator's player-hours are trusted. The real side's numbers come from lab mode's logs; until that format is
fixed, RealSummary takes them as a plain JSON object keyed by the data-list ids below."""

import json

# data-list id: (the simulator summary's key path, how the deviation is judged, default tolerance)
#   rel: |sim - real| / max(|real|, floor) <= tol; abs: |sim - real| <= tol; exact: equal
FIELDS = {
    "W1_mean": ("W1_down_bytes_per_field.mean", "rel", 0.15),
    "W1_p99": ("W1_down_bytes_per_field.p99", "abs", 2),
    "W1_max": ("W1_down_bytes_per_field.max", "abs", 2),
    "W2_stalls_per_h": ("W2_stalls_per_h", "rel", 0.5),
    "W3_moved1_per_1000": ("W3_moved1_per_1000", "abs", 1.0),
    "W3_moved_more_per_1000": ("W3_moved_more_per_1000", "abs", 1.0),
    "W4_watcher_delay_s_per_session_h": ("W4_watcher_delay_s_per_session_h", "abs", 0.0),
    "W5_pacing_holds_per_session_h": ("W5_pacing_holds_per_session_h", "rel", 0.5),
    "W6_desyncs": ("W6_desyncs", "exact", 0),
    "W7_stalls_modem_per_h": ("W7_stalls_per_h.modem", "rel", 0.5),
    "W7_stalls_internet_per_h": ("W7_stalls_per_h.internet", "rel", 0.5),
    "delay_frames": ("delay_frames.mean", "abs", 1.0),
    "overruns": ("overruns", "abs", 2),
}
REL_FLOOR = 1.0     # a relative deviation is taken against at least this much (rates near zero)


class RealSummary:
    """A real session's measured numbers, keyed by FIELDS' ids (any subset; the rest are reported missing)."""

    def __init__(self, fields, source=""):
        unknown = sorted(set(fields) - set(FIELDS))
        if unknown:
            raise ValueError("unknown fields: %s" % ", ".join(unknown))
        self.fields, self.source = dict(fields), source

    @classmethod
    def from_json(cls, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return cls(d.get("fields", d), source=path)

    @classmethod
    def from_lab(cls, bundle):
        """From a lab-mode log bundle. Not written yet: lab mode's log format is still being fixed (#20)."""
        raise NotImplementedError("lab mode's log format is not fixed yet (#20): give the real numbers as a JSON "
                                  "object keyed by sim.twin.FIELDS instead")


def _get(d, path):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def twin_check(sim, real, tol=None):
    """{ok, rows: [{id, sim, real, deviation, tolerance, ok}], missing: [ids]}: ok when every field both sides have
    is within its tolerance. sim: a run's summary (sim.run.run_one)."""
    tol = dict(tol or {})
    rows, missing = [], []
    for fid, (path, kind, t0) in FIELDS.items():
        t = tol.get(fid, t0)
        r = real.fields.get(fid)
        s = _get(sim, path)
        if r is None or s is None:
            missing.append(fid)
            continue
        if kind == "exact":
            dev, ok = abs(s - r), s == r
        elif kind == "abs":
            dev = abs(s - r)
            ok = dev <= t
        else:
            dev = abs(s - r) / max(abs(r), REL_FLOOR)
            ok = dev <= t
        rows.append({"id": fid, "sim": s, "real": r, "deviation": dev, "kind": kind, "tolerance": t, "ok": ok})
    return {"ok": all(x["ok"] for x in rows) and bool(rows), "rows": rows, "missing": missing}


def report(result):
    lines = ["%-26s %12s %12s %10s %s" % ("field", "sim", "real", "deviation", "")]
    for x in result["rows"]:
        lines.append("%-26s %12.3f %12.3f %10.3f %s" % (x["id"], x["sim"], x["real"], x["deviation"],
                                                         "ok" if x["ok"] else "OUT (%s %g)" % (x["kind"],
                                                                                              x["tolerance"])))
    if result["missing"]:
        lines.append("missing on one side: " + ", ".join(result["missing"]))
    lines.append("twin: %s" % ("matches" if result["ok"] else "DIFFERS - fix the model before trusting it"))
    return "\n".join(lines)
