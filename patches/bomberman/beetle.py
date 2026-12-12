#!/usr/bin/env python3
"""In-process Beetle Saturn (the Saturn_NetLink kit's core, no modem) for scripted single-console runs.

  from beetle import Saturn
  s = Saturn("disc.cue", "out/run1", multitap=(True, False))
  s.run(60, {0: ["start"]}); s.shot("a.png"); s.peek(0x0600B400, 16)

Run with the kit's venv python (needs PIL).  Pads are libretro ports: with a tap on port 1, ports 0-5 are its
slots and port 6 is Saturn port 2.
"""

import ctypes as C
import json
import os
from pathlib import Path

from PIL import Image

KIT = Path(os.environ.get("RIG", "/Users/r11/Projects/retro/mister/cores/Saturn_NetLink/.claude/worktrees/"
                                 "receive-calls/netlink/beetle-modem"))
BTN = {"a": 0, "x": 1, "start": 3, "up": 4, "down": 5, "left": 6, "right": 7, "b": 8, "y": 9, "z": 10,
       "c": 11, "l": 12, "r": 13}   # Saturn button -> libretro id (Beetle's input descriptors)


class Var(C.Structure):
    _fields_ = [("key", C.c_char_p), ("value", C.c_char_p)]


class Info(C.Structure):
    _fields_ = [("path", C.c_char_p), ("data", C.c_void_p), ("size", C.c_size_t), ("meta", C.c_char_p)]


class Desc(C.Structure):
    _fields_ = [("port", C.c_uint), ("device", C.c_uint), ("index", C.c_uint), ("id", C.c_uint),
                ("description", C.c_char_p)]


class Saturn:
    def __init__(self, cue, out, multitap=(False, False), cache="full", pads=12):
        self.out = Path(out)
        self.out.mkdir(parents=True, exist_ok=True)
        self.core = core = C.CDLL(str(KIT / "core-source/mednafen_saturn_libretro.dylib"))
        self.strings = [str(self.out).encode(), str((KIT / "local/bios").resolve()).encode()]
        self.opts = {}
        self.forced = {b"beetle_saturn_multitap_port1": b"enabled" if multitap[0] else b"disabled",
                       b"beetle_saturn_multitap_port2": b"enabled" if multitap[1] else b"disabled",
                       b"beetle_saturn_cpucache_emumode": cache.encode(), b"beetle_saturn_cart": b"None"}
        self.frame = None
        self.fmt = 1
        self.pads = {}
        self.labels = []
        self.count = 0
        self._cbs = self._make_callbacks()
        for n, cb in zip(("environment", "video_refresh", "audio_sample", "audio_sample_batch", "input_poll",
                          "input_state"), self._cbs):
            getattr(core, "retro_set_" + n)(cb)
        core.retro_load_game.argtypes = [C.POINTER(Info)]
        core.retro_load_game.restype = C.c_bool
        core.retro_get_memory_data.argtypes = [C.c_uint]
        core.retro_get_memory_data.restype = C.c_void_p
        core.retro_get_memory_size.argtypes = [C.c_uint]
        core.retro_get_memory_size.restype = C.c_size_t
        core.retro_serialize_size.restype = C.c_size_t
        core.retro_serialize.argtypes = [C.c_void_p, C.c_size_t]
        core.retro_serialize.restype = C.c_bool
        core.retro_unserialize.argtypes = [C.c_void_p, C.c_size_t]
        core.retro_unserialize.restype = C.c_bool
        core.retro_init()
        info = Info(str(Path(cue).resolve()).encode(), None, 0, None)
        assert core.retro_load_game(C.byref(info)), "load failed"
        for p in range(12):
            core.retro_set_controller_port_device(p, 1 if p < pads else 0)
        self.ram = core.retro_get_memory_data(2)
        (self.out / "core-options.json").write_text(json.dumps({k.decode(): v.decode() for k, v in self.opts.items()},
                                                               indent=1))

    def _make_callbacks(self):
        me = self

        @C.CFUNCTYPE(C.c_bool, C.c_uint, C.c_void_p)
        def env(cmd, data):
            if cmd in (9, 31, 30):
                C.cast(data, C.POINTER(C.c_char_p))[0] = me.strings[1 if cmd == 9 else 0]
                return True
            if cmd == 10:
                me.fmt = C.cast(data, C.POINTER(C.c_int))[0]
                return True
            if cmd == 15:
                v = C.cast(data, C.POINTER(Var)).contents
                v.value = me.opts.get(v.key)
                return v.value is not None
            if cmd == 16:
                v = C.cast(data, C.POINTER(Var))
                i = 0
                while v[i].key:
                    me.opts[v[i].key] = v[i].value.split(b"; ", 1)[-1].split(b"|")[0]
                    if b"jit" in v[i].key:
                        me.opts[v[i].key] = b"disabled"
                    i += 1
                me.opts.update(me.forced)
                return True
            if cmd == 17:
                C.cast(data, C.POINTER(C.c_bool))[0] = False
                return True
            if cmd == 3:
                C.cast(data, C.POINTER(C.c_bool))[0] = True
                return True
            if cmd == 11:
                v = C.cast(data, C.POINTER(Desc))
                i = 0
                me.labels = []
                while v[i].description:
                    me.labels.append([v[i].port, v[i].id, v[i].description.decode()])
                    i += 1
                return True
            return cmd in (18, 35, 37)

        @C.CFUNCTYPE(None, C.c_void_p, C.c_uint, C.c_uint, C.c_size_t)
        def video(p, w, h, pitch):
            if p:
                me.frame = (C.string_at(p, h * pitch), w, h, pitch, me.fmt)

        @C.CFUNCTYPE(None, C.c_int16, C.c_int16)
        def audio(a, b):
            pass

        @C.CFUNCTYPE(C.c_size_t, C.c_void_p, C.c_size_t)
        def batch(p, n):
            return n

        @C.CFUNCTYPE(None)
        def poll():
            pass

        @C.CFUNCTYPE(C.c_int16, C.c_uint, C.c_uint, C.c_uint, C.c_uint)
        def inp(port, device, index, key):
            return int(key in me.pads.get(port, ()))

        return env, video, audio, batch, poll, inp

    def run(self, frames, pads=None):
        """Step frames with pads {port: [button names]} held."""
        self.pads = {p: {BTN[b] for b in bs} for p, bs in (pads or {}).items()}
        for _ in range(frames):
            self.core.retro_run()
            self.count += 1
        self.pads = {}

    def press(self, port, *buttons, hold=4, after=20):
        self.run(hold, {port: buttons})
        self.run(after)

    def _addr(self, a):
        return self.ram + ((0x100000 + ((a - 0x6000000) ^ 1)) if a >= 0x6000000 else ((a - 0x200000) ^ 1))

    def peek(self, addr, n):
        return bytes(C.c_ubyte.from_address(self._addr(addr + i)).value for i in range(n))

    def poke(self, addr, data):
        for i, v in enumerate(data):
            C.c_ubyte.from_address(self._addr(addr + i)).value = v

    def high(self):
        """Work RAM High as big-endian guest bytes."""
        raw = C.string_at(self.ram + 0x100000, 0x100000)
        b = bytearray(raw)
        b[0::2], b[1::2] = raw[1::2], raw[0::2]
        return bytes(b)

    def bup(self):
        """The internal backup RAM, 32 KB of logical bytes."""
        return C.string_at(self.core.retro_get_memory_data(0), self.core.retro_get_memory_size(0))

    def set_bup(self, data):
        assert len(data) == self.core.retro_get_memory_size(0)
        C.memmove(self.core.retro_get_memory_data(0), data, len(data))

    def shot(self, name):
        b, w, h, pitch, pf = self.frame
        im = Image.frombytes("RGB", (w, h), b, "raw", "BGRX" if pf == 1 else "BGR;16", pitch)
        im.save(self.out / name)
        return self.out / name

    def save(self, name):
        n = self.core.retro_serialize_size()
        b = C.create_string_buffer(n)
        assert self.core.retro_serialize(b, n)
        (self.out / name).write_bytes(b.raw)

    def load(self, path):
        b = Path(path).read_bytes()
        assert self.core.retro_unserialize(C.c_char_p(b), len(b))
