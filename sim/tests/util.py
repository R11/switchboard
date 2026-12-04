"""Small, bounded sessions for the tests (a few simulated minutes, single process)."""

import dataclasses
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from sim.session import Config  # noqa: E402


def small(**kw):
    base = dict(seats=4, watchers=1, minutes=2.5, warm_s=5.0, calib_s=30.0, round_s=(40.0, 60.0))
    base.update(kw)
    return dataclasses.replace(Config(), **base)


def load_sbhelper():
    import importlib.util
    path = os.path.join(ROOT, "helper", "sbhelper.py")
    spec = importlib.util.spec_from_file_location("sbhelper_for_sim", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
