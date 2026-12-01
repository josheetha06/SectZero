"""Draws the SectorZero icon (same design as the favicon): app/sectorzero.ico for Windows and
frontend/icons/*.png for phones (square, because iOS and Android round the corners themselves). Pure Python."""
import struct
import zlib
from pathlib import Path

BLUE, WHITE, RED = (0x1F, 0x4F, 0x7A), (0xFF, 0xFF, 0xFF), (0xE0, 0x7A, 0x70)


def pixel(x, y, n, rounded=True):
    u, v = x * 16 / n, y * 16 / n  # map to the 16x16 favicon grid
    r = n * 0.18  # rounded corners
    for cx, cy in ((r, r), (n - r, r), (r, n - r), (n - r, n - r)):
        if rounded and (x < r if cx == r else x > n - r) and (y < r if cy == r else y > n - r):
            if (x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2 > r * r:
                return (0, 0, 0, 0)
    if 3 <= u < 7 and 3 <= v < 7:
        return (*WHITE, 255)
    if 9 <= u < 13 and 9 <= v < 13:
        return (*RED, 255)
    return (*BLUE, 255)


def png(n, rounded=True):
    rows = b"".join(b"\x00" + b"".join(bytes(pixel(x, y, n, rounded)) for x in range(n)) for y in range(n))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def ico(sizes=(16, 24, 32, 48, 64, 128, 256)):
    images = [png(n) for n in sizes]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset, dirs = 6 + 16 * len(images), b""
    for n, im in zip(sizes, images):
        dirs += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(im), offset)
        offset += len(im)
    return head + dirs + b"".join(images)


if __name__ == "__main__":
    out = Path(__file__).with_name("sectorzero.ico")
    out.write_bytes(ico())
    icons = Path(__file__).resolve().parent.parent / "frontend" / "icons"
    icons.mkdir(exist_ok=True)
    for name, n in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        (icons / name).write_bytes(png(n, rounded=False))
    print(out, icons)
