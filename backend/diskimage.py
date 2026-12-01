"""
Export a case as a real raw disk image (.img) for professional forensic tools
(Autopsy, FTK Imager, The Sleuth Kit, X-Ways).

Layout (16 MiB, 512-byte sectors):
  LBA 0              MBR with ONE partition entry
  LBA 2048 ..        FAT16 volume "SECTORZERO"   (the partition)
  LBA 26624 ..       FAT16 volume (hidden)       (NOT in the partition table)

The same case as in the app, written with real FAT16 structures:
  * live files      directory entry + long file name (LFN) + FAT cluster chain
  * deleted files   entries kept with first byte 0xE5 (short and LFN), FAT chain zeroed, data left in place
  * wiped entries   data only, in unallocated clusters, no directory entry
  * fragmented      first part, a live file right after it, the rest elsewhere, so a contiguous undelete fails
  * overwritten     the tail cluster reused by a live file
  * faked dates     written into the real FAT create / modify / access fields
  * hidden volume   a complete FAT16 volume after the end of the partition

Real clusters are 512 bytes (the app uses 64), so files that are fragmented or overwritten in the
case are padded with filler inside the document body to span several clusters.
"""
from __future__ import annotations

import hashlib
import random
import re
import struct
from datetime import datetime

from generator import Case, FileRec

SECTOR = 512
DISK_SECTORS = 32768            # 16 MiB
PART_LBA = 2048
PART_SECTORS = 24576            # 12 MiB
HIDDEN_LBA = PART_LBA + PART_SECTORS
HIDDEN_SECTORS = DISK_SECTORS - HIDDEN_LBA

JUNK = ("cache index temp session buffer token render update sync backup queue shell "
        "thumbnail profile config layout paging registry store journal").split()
FILLER = ("Section {n}. Background notes, meeting references, review comments and revision history "
          "carried over from earlier drafts of this document. ")


# --------------------------------------------------------------------------
# FAT helpers
# --------------------------------------------------------------------------
def fat_date(dt: datetime) -> int:
    return ((max(dt.year, 1980) - 1980) << 9) | (dt.month << 5) | dt.day


def fat_time(dt: datetime) -> int:
    return (dt.hour << 11) | (dt.minute << 5) | (dt.second // 2)


def lfn_checksum(short11: bytes) -> int:
    s = 0
    for c in short11:
        s = (((s & 1) << 7) + (s >> 1) + c) & 0xFF
    return s


_VALID = re.compile(r"[^A-Z0-9!#$%&'()\-@^_`{}~]")


def short_name(long: str, taken: set[bytes]) -> tuple[bytes, bool]:
    """8.3 name for `long`, unique within a directory. Returns (11 bytes, needs_lfn)."""
    base, ext = (long.rsplit(".", 1) + [""])[:2] if "." in long.strip(".") else (long, "")
    b = _VALID.sub("", base.upper().replace(" ", ""))
    e = _VALID.sub("", ext.upper().replace(" ", ""))[:3]
    exact = long.upper() == long and b == base and e == ext and 0 < len(b) <= 8
    if exact:
        cand = b.ljust(8).encode() + e.ljust(3).encode()
        if cand not in taken:
            taken.add(cand)
            return cand, False
    for i in range(1, 1000):
        tail = f"~{i}"
        cand = (b[: 8 - len(tail)] + tail).ljust(8).encode() + e.ljust(3).encode()
        if cand not in taken:
            taken.add(cand)
            return cand, True
    raise RuntimeError("too many similar names")


def lfn_entries(long: str, checksum: int) -> list[bytes]:
    chars = [ord(c) for c in long]
    if len(chars) % 13:
        chars.append(0)                  # terminator only when the name doesn't fill the last slot
    while len(chars) % 13:
        chars.append(0xFFFF)
    parts = [chars[i:i + 13] for i in range(0, len(chars), 13)]
    out = []
    for i, part in enumerate(parts, 1):
        seq = i | (0x40 if i == len(parts) else 0)
        raw = bytes([seq])
        raw += b"".join(struct.pack("<H", c) for c in part[0:5])
        raw += bytes([0x0F, 0x00, checksum])
        raw += b"".join(struct.pack("<H", c) for c in part[5:11])
        raw += b"\x00\x00"
        raw += b"".join(struct.pack("<H", c) for c in part[11:13])
        out.append(raw)
    return list(reversed(out))   # stored last part first


def dir_entry(short11: bytes, attr: int, cluster: int, size: int,
              created: datetime | None = None, modified: datetime | None = None, accessed: datetime | None = None) -> bytes:
    c, m, a = created or datetime(2026, 1, 1), modified or created or datetime(2026, 1, 1), accessed or modified or datetime(2026, 1, 1)
    return (short11 + bytes([attr, 0, (c.second % 2) * 100])
            + struct.pack("<HHHH", fat_time(c), fat_date(c), fat_date(a), 0)
            + struct.pack("<HHHI", fat_time(m), fat_date(m), cluster, size))


# --------------------------------------------------------------------------
# A FAT16 volume
# --------------------------------------------------------------------------
class Fat16:
    def __init__(self, total_sectors: int, hidden_sectors: int, label: str, rng: random.Random):
        self.total, self.hidden, self.rng = total_sectors, hidden_sectors, rng
        self.label = label.upper()[:11].ljust(11).encode()
        self.reserved, self.nfats, self.root_entries = 1, 2, 512
        self.root_secs = self.root_entries * 32 // SECTOR
        fat_secs = 1
        while True:
            clusters = self.total - self.reserved - self.root_secs - self.nfats * fat_secs
            need = -(-(clusters + 2) * 2 // SECTOR)
            if need <= fat_secs:
                break
            fat_secs = need
        self.fat_secs, self.clusters = fat_secs, clusters
        assert 4085 <= clusters < 65525, "not a FAT16-sized volume"
        self.fat = [0] * (clusters + 2)
        self.fat[0], self.fat[1] = 0xFFF8, 0xFFFF
        self.data = bytearray(clusters * SECTOR)
        self.used: set[int] = set()     # clusters holding data (live or deleted)

    # clusters are numbered from 2
    def write(self, clusters: list[int], content: bytes):
        for i, c in enumerate(clusters):
            chunk = content[i * SECTOR:(i + 1) * SECTOR].ljust(SECTOR, b"\x00")
            self.data[(c - 2) * SECTOR:(c - 1) * SECTOR] = chunk
            self.used.add(c)

    def chain(self, clusters: list[int]):
        for a, b in zip(clusters, clusters[1:]):
            self.fat[a] = b
        self.fat[clusters[-1]] = 0xFFFF

    def free_run(self, n: int, lo: int = 2, hi: int | None = None, avoid: set[int] | None = None) -> list[int]:
        hi = hi or self.clusters + 2
        avoid = avoid or set()
        for _ in range(4000):
            s = self.rng.randint(lo, hi - n)
            run = list(range(s, s + n))
            if not any(c in self.used or c in avoid for c in run):
                return run
        raise RuntimeError("volume full")

    def boot_sector(self) -> bytes:
        bpb = bytearray(SECTOR)
        bpb[0:3] = b"\xEB\x3C\x90"
        bpb[3:11] = b"SECTZERO"
        struct.pack_into("<HBHBHHBHHHII", bpb, 11, SECTOR, 1, self.reserved, self.nfats, self.root_entries,
                         self.total if self.total < 65536 else 0, 0xF8, self.fat_secs, 63, 255, self.hidden,
                         self.total if self.total >= 65536 else 0)
        bpb[36], bpb[38] = 0x80, 0x29
        struct.pack_into("<I", bpb, 39, self.rng.getrandbits(32))
        bpb[43:54] = self.label
        bpb[54:62] = b"FAT16   "
        bpb[510:512] = b"\x55\xAA"
        return bytes(bpb)

    def render(self, root_entries: list[bytes]) -> bytes:
        root = b"".join(root_entries).ljust(self.root_secs * SECTOR, b"\x00")
        assert len(root) == self.root_secs * SECTOR, "root directory overflow"
        fat = b"".join(struct.pack("<H", v) for v in self.fat).ljust(self.fat_secs * SECTOR, b"\x00")
        vol = self.boot_sector() + b"\x00" * (SECTOR * (self.reserved - 1)) + fat * self.nfats + root + bytes(self.data)
        assert len(vol) == self.total * SECTOR
        return vol


# --------------------------------------------------------------------------
# Content helpers
# --------------------------------------------------------------------------
def enlarge(content: bytes, min_size: int, rng: random.Random) -> bytes:
    """Pad a document inside its body so it spans several 512-byte clusters (signatures stay intact)."""
    if len(content) >= min_size:
        return content
    need = min_size - len(content)
    words = "".join(FILLER.format(n=i + 1) for i in range(need // len(FILLER) + 2)).encode()[:need]
    for marker in (b"\n---\ndocProps", b"\nendstream"):
        i = content.find(marker)
        if i >= 0:
            return content[:i] + b"\n" + words + content[i:]
    if content.startswith(b"\xFF\xD8\xFF") and content.endswith(b"\xFF\xD9"):
        pixels = bytes(rng.choice(range(0x20, 0xFE)) for _ in range(need))
        return content[:-2] + pixels + b"\xFF\xD9"
    return content                     # plain text and logs keep their exact content


def ncl(size: int) -> int:
    return max(1, -(-size // SECTOR))


# --------------------------------------------------------------------------
# Directory tree
# --------------------------------------------------------------------------
class Node:
    def __init__(self, name: str, parent: "Node | None"):
        self.name, self.parent = name, parent
        self.dirs: dict[str, Node] = {}
        self.files: list[tuple[FileRec, bytes]] = []
        self.clusters: list[int] = []
        self.taken: set[bytes] = set()
        self.created: datetime | None = None

    def child(self, name: str) -> "Node":
        if name.lower() not in self.dirs:
            self.dirs[name.lower()] = Node(name, self)
        return self.dirs[name.lower()]

    def n_entries(self) -> int:
        n = 0 if self.parent is None else 2                   # "." and ".."
        for d in self.dirs.values():
            n += 1 + -(-len(d.name) // 13)
        for f, _ in self.files:
            n += 1 + -(-len(f.name) // 13)
        return n


def _path_parts(path: str) -> list[str]:
    p = re.sub(r"^[A-Za-z]:", "", path).strip("\\/")
    return [x for x in re.split(r"[\\/]+", p) if x]


def _populate(vol: Fat16, files: list[FileRec], contents: dict[str, bytes], placed: dict[str, list[int]]):
    """Place file data (respecting pre-placed clusters), build directories, and return root entries."""
    root = Node("", None)
    for f in files:
        if f.fate == "orphan":
            continue
        node = root
        for part in _path_parts(f.path):
            node = node.child(part)
            node.created = min(node.created or f.created, f.created)
        node.files.append((f, contents[f.id]))

    # directories first, near the start of the volume like a freshly formatted disk
    def alloc_dirs(node: Node):
        for d in node.dirs.values():
            d.clusters = vol.free_run(ncl(d.n_entries() * 32), lo=2, hi=400)
            vol.used.update(d.clusters)
            alloc_dirs(d)
    alloc_dirs(root)

    # data for files not placed yet
    for f in files:
        if f.id in placed:
            continue
        data = contents[f.id]
        placed[f.id] = vol.free_run(ncl(len(data)))
        vol.write(placed[f.id], data)

    # FAT chains: live files and directories only (deleted chains are zeroed, orphans have none)
    def chains(node: Node):
        for d in node.dirs.values():
            vol.chain(d.clusters)
            chains(d)
        for f, _ in node.files:
            if f.fate == "active" and placed[f.id]:
                vol.chain(placed[f.id])
    chains(root)

    def entries_for(node: Node) -> list[bytes]:
        out = []
        if node.parent is not None:
            t = node.created or datetime(2026, 1, 1)
            parent_cl = node.parent.clusters[0] if node.parent.parent is not None else 0
            out.append(dir_entry(b".          ", 0x10, node.clusters[0], 0, t, t, t))
            out.append(dir_entry(b"..         ", 0x10, parent_cl, 0, t, t, t))
        for d in node.dirs.values():
            s11, _ = short_name(d.name, node.taken)
            out += lfn_entries(d.name, lfn_checksum(s11))
            t = d.created or datetime(2026, 1, 1)
            out.append(dir_entry(s11, 0x10, d.clusters[0], 0, t, t, t))
        for f, data in node.files:
            s11, needs = short_name(f.name, node.taken)
            ents = (lfn_entries(f.name, lfn_checksum(s11)) if needs else [])
            ents.append(dir_entry(s11, 0x20 | (0x02 if f.hidden else 0), placed[f.id][0], len(data),
                                  f.created, f.modified, f.accessed))
            if f.fate == "deleted":
                ents = [b"\xE5" + e[1:] for e in ents]
            out += ents
        return out

    def write_dirs(node: Node):
        for d in node.dirs.values():
            vol.write(d.clusters, b"".join(entries_for(d)))
            write_dirs(d)
    write_dirs(root)
    return entries_for(root)


def _residue(vol: Fat16, rng: random.Random):
    """Old data in never-used clusters: mostly zeros, some junk text."""
    for c in range(2, vol.clusters + 2):
        if c not in vol.used and rng.random() < 0.08:
            junk = " ".join(rng.choice(JUNK) for _ in range(80)).encode()[:SECTOR]
            vol.data[(c - 2) * SECTOR:(c - 2) * SECTOR + len(junk)] = junk


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------
def _companions(case: Case) -> tuple[dict[str, FileRec], dict[str, FileRec]]:
    """In the app layout, find the live file that sits after each fragment, and the file that overwrote each tail."""
    live = [f for f in case.files if f.fate == "active" and f.volume == 1]
    blockers, overwriters = {}, {}
    for f in case.files:
        if f.layout == "fragmented" and f.fate != "active":
            gaps = [i for i in range(1, len(f.clusters)) if f.clusters[i] != f.clusters[i - 1] + 1]
            if gaps:
                nxt = f.clusters[gaps[0] - 1] + 1
                b = next((x for x in live if x.clusters and x.clusters[0] == nxt), None)
                if b:
                    blockers[f.id] = b
        if f.layout == "overwritten":
            w = next((x for x in live if set(x.clusters) & set(f.clusters)), None)
            if w:
                overwriters[f.id] = w
    return blockers, overwriters


def build_image(case: Case) -> bytes:
    return build_image_with_layout(case)[0]


def build_image_with_layout(case: Case) -> tuple[bytes, dict[str, list[int]], dict[str, bytes]]:
    """The image plus, for checking, where each file's data went (partition clusters) and what was written."""
    rng = random.Random(f"img-{case.code}")
    main_files = [f for f in case.files if f.volume == 1]
    hidden_files = [f for f in case.files if f.volume == 2]
    blockers, overwriters = _companions(case)

    contents = {f.id: f.content for f in case.files}
    for fid in list(blockers) + list(overwriters):
        f = case.file(fid)
        contents[fid] = enlarge(f.content, 3 * SECTOR + 150, rng)

    vol = Fat16(PART_SECTORS, PART_LBA, "SECTORZERO", rng)
    placed: dict[str, list[int]] = {}
    lo = 450  # leave the first clusters for directories

    # fragmented: part 1, then a live file, then part 2 somewhere else
    for fid, b in blockers.items():
        data = contents[fid]
        n = ncl(len(data))
        k = max(1, n // 2)
        run = vol.free_run(k + 1, lo=lo)
        frag1, bcl = run[:k], run[k]
        frag2 = vol.free_run(n - k, lo=lo, avoid=set(range(run[0] - 3, run[-1] + 4)))
        vol.write(frag1, data[: k * SECTOR])
        vol.write(frag2, data[k * SECTOR:])
        placed[fid] = frag1 + frag2
        placed[b.id] = [bcl] + (vol.free_run(ncl(len(contents[b.id])) - 1, lo=lo) if ncl(len(contents[b.id])) > 1 else [])
        vol.write(placed[b.id], contents[b.id])
    # plain fragmentation (e.g. a small log) without a companion is laid out contiguously

    # overwritten: the last cluster is reused by a live file
    for fid, w in overwriters.items():
        data = contents[fid]
        run = vol.free_run(ncl(len(data)), lo=lo)
        vol.write(run, data)
        placed[fid] = run
        wdata = contents[w.id][:SECTOR]
        contents[w.id] = wdata
        placed[w.id] = [run[-1]]
        vol.write([run[-1]], wdata)

    # orphans (directory entry wiped): data only
    for f in main_files:
        if f.fate == "orphan" and f.id not in placed:
            data = contents[f.id]
            n = ncl(len(data))
            if f.layout == "fragmented" and n >= 2:
                k = n // 2
                a = vol.free_run(k, lo=lo)
                b = vol.free_run(n - k, lo=lo, avoid=set(range(a[0] - 3, a[-1] + 4)))
                placed[f.id] = a + b
            else:
                placed[f.id] = vol.free_run(n, lo=lo)
            vol.write(placed[f.id], data)

    root = [dir_entry(vol.label, 0x08, 0, 0, case.base_time, case.base_time, case.base_time)]
    root += _populate(vol, main_files, contents, placed)
    _residue(vol, rng)
    partition = vol.render(root)

    hvol = Fat16(HIDDEN_SECTORS, HIDDEN_LBA, case.hvol_label, rng)
    hplaced: dict[str, list[int]] = {}
    hroot = [dir_entry(hvol.label, 0x08, 0, 0, case.base_time, case.base_time, case.base_time)]
    hroot += _populate(hvol, hidden_files, contents, hplaced)
    hidden = hvol.render(hroot)

    mbr = bytearray(SECTOR)
    struct.pack_into("<I", mbr, 440, rng.getrandbits(32))
    entry = bytes([0x00, 0xFE, 0xFF, 0xFF, 0x04, 0xFE, 0xFF, 0xFF]) + struct.pack("<II", PART_LBA, PART_SECTORS)
    mbr[446:462] = entry
    mbr[510:512] = b"\x55\xAA"

    img = bytes(mbr) + b"\x00" * ((PART_LBA - 1) * SECTOR) + partition + hidden
    assert len(img) == DISK_SECTORS * SECTOR
    return img, placed, contents


def image_info(img: bytes, case: Case) -> dict:
    return {
        "filename": f"{case.code}.img",
        "size": len(img),
        "sha256": hashlib.sha256(img).hexdigest(),
        "sector_size": SECTOR,
        "partition": {"start_sector": PART_LBA, "sectors": PART_SECTORS, "type": "FAT16 (0x04)", "label": "SECTORZERO"},
        "hidden": {"start_sector": HIDDEN_LBA, "sectors": HIDDEN_SECTORS, "note": "not listed in the partition table"},
    }
