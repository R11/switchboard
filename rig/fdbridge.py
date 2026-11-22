#!/usr/bin/env python3
"""bridge.py from the beetle-modem rig plus {"peek":[[name,hexaddr,n]]} and register status."""
import os, subprocess, sys, time, queue, json
RIG = os.environ.get("RIG") or subprocess.check_output(["/usr/bin/python3", os.path.join(os.path.dirname(os.path.abspath(__file__)), "kit.py")], text=True).strip()
sys.path.insert(0, RIG)
import bridge  # noqa: E402

class FD(bridge.Bridge):
    watch = None
    watch_hit = None

    def step(self, frames=1, buttons=(), shot=None):
        r = super().step(frames, buttons, shot)
        if self.watch:
            w = self.watch
            q = self.w.ask({"frames": 0, "peek": [["_w", w["addr"], 4]] + w.get("peek", [])})
            v = int(q["mem"]["_w"], 16)
            if w.get("min", v) <= v <= w.get("max", v):
                self.watch_hit = dict(mem=q["mem"], regs=q.get("regs"), cpu=q.get("cpu"), frame=q.get("frame"), t=time.time())
                self.say("watch hit %08x at frame %s" % (v, q.get("frame")))
                self.watch = None
        return r

    def run(self, port):
        import threading
        threading.Thread(target=self.control_server, args=(port,), daemon=True).start()
        self.say("running; control on 127.0.0.1:%d; output %s" % (port, self.out))
        next_t = time.time()
        while True:
            try:
                req, done, box = self.ctl.get_nowait()
            except queue.Empty:
                req = None
            if req is None:
                self.step(1)
            elif "watch" in req or req.get("watchresult"):
                if "watch" in req:
                    self.watch, self.watch_hit = req["watch"], None
                box.update(hit=self.watch_hit, armed=bool(self.watch))
                done.set(); continue
            elif "peek" in req or req.get("regs"):
                r = self.w.ask({"frames": 0, "peek": req.get("peek", [])})
                box.update(mem=r.get("mem"), regs=r.get("regs"), cpu=r.get("cpu"), frame=r.get("frame"),
                           state=self.state, status={k: v for k, v in r.items() if k not in ("mem", "boundaries", "events", "registers", "cpu")})
                done.set(); continue
            elif req.get("status"):
                box.update(state=self.state, clock=self.clock, commands=self.commands[-10:])
                done.set(); continue
            else:
                n = int(req.get("frames", 1))
                for i in range(n):
                    shot = req.get("shot") if i == n - 1 else None
                    self.step(1, req.get("buttons", []), shot)
                    next_t += 1 / bridge.FPS
                    time.sleep(max(0, next_t - time.time()))
                box.update(state=self.state, shot=str(self.w.dir / req["shot"]) if req.get("shot") else None,
                           commands=self.commands[-10:])
                done.set(); continue
            next_t += 1 / bridge.FPS
            time.sleep(max(0, next_t - time.time()))
            if time.time() - next_t > 1:
                next_t = time.time()

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cue"); ap.add_argument("--role", default="wait")
    ap.add_argument("--control", type=int, default=7788); ap.add_argument("--force-dial")
    a = ap.parse_args()
    FD(a).run(a.control)
