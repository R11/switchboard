#!/usr/bin/env python3
"""Convert a 2048-byte-sector ISO into a MODE1/2352 .bin + .cue (sync, header, EDC, ECC)."""

import os
import sys

ECC_F = [0] * 256
ECC_B = [0] * 256
EDC_LUT = [0] * 256
for i in range(256):
    j = ((i << 1) ^ (0x11D if i & 0x80 else 0)) & 0xFF
    ECC_F[i] = j
    ECC_B[i ^ j] = i
    e = i
    for _ in range(8):
        e = (e >> 1) ^ (0xD8018001 if e & 1 else 0)
    EDC_LUT[i] = e


def edc(data):
    e = 0
    for b in data:
        e = (e >> 8) ^ EDC_LUT[(e ^ b) & 0xFF]
    return e


def ecc_block(sec, src, major_count, minor_count, major_mult, minor_inc, dst):
    size = major_count * minor_count
    for major in range(major_count):
        index = (major >> 1) * major_mult + (major & 1)
        a = b = 0
        for _ in range(minor_count):
            t = sec[src + index]
            index += minor_inc
            if index >= size:
                index -= size
            a ^= t
            b ^= t
            a = ECC_F[a]
        a = ECC_B[ECC_F[a] ^ b]
        sec[dst + major] = a
        sec[dst + major + major_count] = a ^ b


def bcd(v):
    return ((v // 10) << 4) | (v % 10)


def mode1_sector(lba, user):
    sec = bytearray(2352)
    sec[0:12] = b"\x00" + b"\xff" * 10 + b"\x00"
    f = lba + 150
    sec[12:16] = bytes([bcd(f // 4500), bcd((f // 75) % 60), bcd(f % 75), 1])
    sec[16:2064] = user
    sec[2064:2068] = edc(sec[0:2064]).to_bytes(4, "little")
    ecc_block(sec, 12, 86, 24, 2, 86, 0x81C)
    ecc_block(sec, 12, 52, 43, 86, 88, 0x8C8)
    return sec


def main():
    iso, out_bin = sys.argv[1], sys.argv[2]
    data = open(iso, "rb").read()
    if len(data) % 2048:
        data += b"\x00" * (2048 - len(data) % 2048)
    with open(out_bin, "wb") as f:
        for lba in range(len(data) // 2048):
            f.write(mode1_sector(lba, data[lba * 2048:(lba + 1) * 2048]))
    cue = os.path.splitext(out_bin)[0] + ".cue"
    with open(cue, "w") as f:
        f.write('FILE "%s" BINARY\n  TRACK 01 MODE1/2352\n    INDEX 01 00:00:00\n'
                % os.path.basename(out_bin))


if __name__ == "__main__":
    main()
