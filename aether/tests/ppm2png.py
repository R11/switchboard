"""ppm2png.py IN.ppm OUT.png: a P6 PPM to a PNG at twice its size (the size Aether's screenshots are), stdlib only."""
import struct
import sys
import zlib


def main(src, dst):
    data = open(src, "rb").read()
    head = data.split(b"\n", 3)
    w, h = map(int, head[1].split())
    px = head[3]
    rows = []
    for y in range(h):
        line = px[3 * w * y:3 * w * (y + 1)]
        wide = b"".join(line[3 * x:3 * x + 3] * 2 for x in range(w))
        rows.append(b"\0" + wide)
        rows.append(b"\0" + wide)

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2 * w, 2 * h, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
    open(dst, "wb").write(png)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
