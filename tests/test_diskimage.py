"""Checks the exported disk image with an independent FAT reader (pyfatfs) plus a raw parser for deleted entries.

pyfatfs and setuptools are test-only dependencies: pip install pyfatfs "setuptools<81"
"""
import os
import struct
import sys
import tempfile
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from pyfatfs.PyFatFS import PyFatFS  # noqa: E402

import diskimage as di  # noqa: E402
from generator import build_case  # noqa: E402

SECTOR = 512


def raw_entries(img: bytes, vol_lba: int):
    """Walk a FAT16 volume by hand and return every directory entry, including deleted ones, with its long name."""
    base = vol_lba * SECTOR
    bpb = img[base:base + 64]
    rsv, nfats, root_n, fat_secs = struct.unpack_from("<H", bpb, 14)[0], bpb[16], struct.unpack_from("<H", bpb, 17)[0], struct.unpack_from("<H", bpb, 22)[0]
    fat_off = base + rsv * SECTOR
    fat = img[fat_off:fat_off + fat_secs * SECTOR]
    root_off = fat_off + nfats * fat_secs * SECTOR
    data_off = root_off + root_n * 32

    def clusters_of(first):
        out, c = [], first
        while 2 <= c < 0xFFF8 and len(out) < 10000:
            out.append(c)
            c = struct.unpack_from("<H", fat, c * 2)[0]
        return out

    def read_cluster(c):
        o = data_off + (c - 2) * SECTOR
        return img[o:o + SECTOR]

    found = []

    def parse(buf, path):
        lfn = []
        for i in range(0, len(buf), 32):
            e = buf[i:i + 32]
            if e[0] == 0:
                break
            if e[11] == 0x0F:
                chars = e[1:11] + e[14:26] + e[28:32]
                lfn.insert(0, chars.decode("utf-16le", "ignore").split("\x00")[0].replace("￿", ""))
                continue
            name = "".join(lfn) or e[:11].decode("latin-1")
            lfn = []
            if e[11] & 0x08:
                continue
            deleted = e[0] == 0xE5
            first, size = struct.unpack_from("<H", e, 26)[0], struct.unpack_from("<I", e, 28)[0]
            found.append({"name": name, "path": path, "deleted": deleted, "dir": bool(e[11] & 0x10), "first": first, "size": size,
                          "fat_first": struct.unpack_from("<H", fat, first * 2)[0] if first >= 2 else None})
            if e[11] & 0x10 and not deleted and e[0] != 0x2E:
                parse(b"".join(read_cluster(c) for c in clusters_of(first)), path + "/" + name)

    parse(img[root_off:data_off], "")
    return found, data_off, read_cluster


def check(seed, difficulty, scenario, adversarial):
    case = build_case(seed, difficulty, scenario, adversarial)
    img, placed, contents = di.build_image_with_layout(case)
    assert len(img) == 16 * 1024 * 1024
    assert img[510:512] == b"\x55\xAA"
    part = img[446:462]
    assert part[4] == 0x04 and struct.unpack_from("<II", part, 8) == (di.PART_LBA, di.PART_SECTORS)
    assert img[462:510] == b"\x00" * 48, "only one partition must be listed (the hidden volume stays hidden)"

    with tempfile.NamedTemporaryFile(delete=False, suffix=".img") as t:
        t.write(img)
        path = t.name
    try:
        # 1. live files: an independent FAT reader finds them at the right path with the exact content
        fs = PyFatFS(path, offset=di.PART_LBA * SECTOR, read_only=True)
        live = [f for f in case.files if f.volume == 1 and f.fate == "active"]
        for f in live:
            p = "/" + "/".join(di._path_parts(f.path) + [f.name])
            assert fs.exists(p), f"missing live file {p}"
            got = fs.readbytes(p)
            assert got == f.content[:len(got)] and len(got) in (len(f.content), min(len(f.content), SECTOR)), p
        stomped = next((f for f in live if f.tampered), None)
        if stomped:
            info = fs.getinfo("/" + "/".join(di._path_parts(stomped.path) + [stomped.name]), namespaces=["details"])
            assert info.created.year == stomped.created.year, "faked created date must be in the FAT entry"
        fs.close()

        # 2. deleted files: entry kept with 0xE5, long name still readable, FAT chain zeroed, data at first cluster
        entries, data_off, read_cluster = raw_entries(img, di.PART_LBA)
        deleted = [f for f in case.files if f.volume == 1 and f.fate == "deleted"]
        for f in deleted:
            e = next((x for x in entries if x["deleted"] and x["name"][1:] == f.name[1:]), None)
            assert e, f"deleted entry for {f.name} not found"
            assert e["fat_first"] == 0, "deleted file's FAT chain must be zeroed"
            assert read_cluster(e["first"])[:16] == f.content[:16], "deleted data must still be at its first cluster"
            n = -(-e["size"] // SECTOR)
            naive = b"".join(read_cluster(e["first"] + i) for i in range(n))[:e["size"]]
            true = b"".join(read_cluster(c) for c in placed[f.id])[:e["size"]]
            surviving = (len(placed[f.id]) - 1) * SECTOR if f.layout == "overwritten" else len(contents[f.id])
            assert true[:surviving] == contents[f.id][:surviving], f"{f.name}: data must be where the layout says"
            if f.layout == "fragmented":
                assert len(placed[f.id]) >= 2 and naive != contents[f.id], "contiguous undelete of a fragmented file must fail"
            elif f.layout == "overwritten":
                assert naive[:SECTOR] == contents[f.id][:SECTOR] and naive != contents[f.id], "only the tail is overwritten"
            else:
                assert naive == contents[f.id], "an intact deleted file must undelete cleanly"

        # 3. wiped entries: data is somewhere in the partition, but no directory entry names it
        partition = img[di.PART_LBA * SECTOR:(di.PART_LBA + di.PART_SECTORS) * SECTOR]
        for f in case.files:
            if f.fate == "orphan" and f.volume == 1:
                assert f.content[:48] in partition, f"orphan {f.name} data missing"
                assert not any(x["name"] == f.name for x in entries), f"orphan {f.name} must have no entry"

        # 4. hidden volume: a complete FAT16 volume after the partition, not in the partition table
        hs = PyFatFS(path, offset=di.HIDDEN_LBA * SECTOR, read_only=True)
        for f in case.files:
            if f.volume == 2:
                assert hs.readbytes("/" + f.name) == f.content
        hs.close()
    finally:
        os.unlink(path)
    print(f"{case.code:12} {scenario:6} ok  live={len(live)} deleted={len(deleted)}")


for sc in ("exfil", "fraud"):
    for d in ("easy", "medium", "hard"):
        for adv in (False, True):
            check(4321, d, sc, adv)
print("disk image OK")
