"""
SectorZero synthetic case generator.

Builds a small simulated FAT-style disk image for every case:
  * a boot sector + directory region + data region inside a partition
  * an unpartitioned tail that holds a hidden volume
  * active, deleted, fragmented, partially-overwritten and orphaned files
  * files with tampered (time-stomped) timestamps
  * logs whose lines encode the true incident timeline

Everything is generated from a seed, so a case code always rebuilds the
same disk. No real files or real evidence are ever read or touched.
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

CLUSTER_SIZE = 64
TOTAL_CLUSTERS = 384
PARTITION_END = 320          # partition table covers clusters [0, 320)
BOOT_CLUSTERS = range(0, 2)
DIR_CLUSTERS = range(2, 6)
DATA_START = 6
HVOL_START = PARTITION_END   # hidden volume header lives here
TS = "%Y-%m-%d %H:%M:%S"

EVENT_TYPES = [
    "LOGON", "LOGOFF", "FILE_CREATED", "FILE_MODIFIED", "FILE_ACCESSED",
    "FILE_COPIED", "FILE_DELETED", "USB_CONNECTED", "USB_DISCONNECTED",
    "WEB_SEARCH", "WEB_VISIT", "CLOUD_UPLOAD", "PROGRAM_RUN", "TIMESTAMP_ALTERED", "LOG_CLEARED",
]

DIFFICULTIES = ("easy", "medium", "hard")


def fmt(t: datetime) -> str:
    return t.strftime(TS)


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------
@dataclass
class FileRec:
    id: str
    name: str
    path: str
    content: bytes
    created: datetime
    modified: datetime
    accessed: datetime
    volume: int = 1              # 1 = SYSTEM partition, 2 = hidden volume
    fate: str = "active"         # active | deleted | orphan
    hidden: bool = False         # hidden attribute
    relevant: bool = False       # part of the incident (ground truth)
    layout: str = "contiguous"   # contiguous | fragmented | overwritten
    kind: str = "file"
    clusters: list[int] = field(default_factory=list)
    recoverable: list[int] = field(default_factory=list)  # indexes into clusters that survived
    tampered: dict | None = None  # {"field": "created"/"modified", "true": datetime}
    planted: bool = False        # fabricated by the suspect to mislead (adversarial mode)

    @property
    def size(self) -> int:
        return len(self.content)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass
class TruthEvent:
    time: datetime
    type: str
    subject: str
    aliases: list[str]
    source: str
    description: str


@dataclass
class Case:
    code: str
    seed: int
    difficulty: str
    scenario: str
    title: str
    brief: list[str]
    objectives: list[str]
    suspect: dict
    narrative: list[str]
    hints: list[str]
    files: list[FileRec]
    events: list[TruthEvent]
    disk: bytearray
    fat: list[int]               # 0 = free, >0 = allocated (owner index + 1)
    owner: list[str | None]      # entry id currently allocated to cluster (FAT view)
    hvol_label: str
    base_time: datetime
    adversarial: bool = False

    def file(self, fid: str) -> FileRec | None:
        return next((f for f in self.files if f.id == fid), None)

    def cluster_bytes(self, c: int) -> bytes:
        return bytes(self.disk[c * CLUSTER_SIZE:(c + 1) * CLUSTER_SIZE])


# --------------------------------------------------------------------------
# Content builders (simulated formats with realistic signatures)
# --------------------------------------------------------------------------
def docx(body: str, author: str, last_by: str, created: datetime, modified: datetime) -> bytes:
    core = (
        "docProps/core.xml\n"
        f"<dc:creator>{author}</dc:creator>\n"
        f"<cp:lastModifiedBy>{last_by}</cp:lastModifiedBy>\n"
        f"<dcterms:created>{created.strftime('%Y-%m-%dT%H:%M:%SZ')}</dcterms:created>\n"
        f"<dcterms:modified>{modified.strftime('%Y-%m-%dT%H:%M:%SZ')}</dcterms:modified>\n"
    )
    text = f"[Content_Types].xml\nword/document.xml\n---\n{body}\n---\n{core}"
    return b"PK\x03\x04\x14\x00\x06\x00" + text.encode() + b"PK\x05\x06" + b"\x00" * 18


def pdf(title: str, author: str, created: datetime, body: str) -> bytes:
    return (
        "%PDF-1.4\n"
        f"1 0 obj << /Title ({title}) /Author ({author}) "
        f"/CreationDate (D:{created.strftime('%Y%m%d%H%M%S')}) >> endobj\n"
        f"stream\n{body}\nendstream\n%%EOF\n"
    ).encode()


def jpeg(rng: random.Random, make: str, model: str, taken: datetime, desc: str) -> bytes:
    exif = f"Exif\x00\x00Make: {make}\nModel: {model}\nDateTimeOriginal: {taken.strftime('%Y:%m:%d %H:%M:%S')}\nImageDescription: {desc}\n"
    pixels = bytes(rng.choice(range(0x20, 0xFE)) for _ in range(rng.randint(150, 230)))
    return b"\xFF\xD8\xFF\xE1" + exif.encode() + pixels + b"\xFF\xD9"


def text(s: str) -> bytes:
    return s.encode()


# --------------------------------------------------------------------------
# Name pools
# --------------------------------------------------------------------------
FIRST = ["Rohan", "Meera", "Arjun", "Kavya", "Daniel", "Priya", "Nikhil", "Sara", "Vikram", "Ananya", "Omar", "Lena"]
LAST = ["Mehta", "Iyer", "Kapoor", "Reddy", "Fischer", "Nair", "Rao", "Collins", "Varma", "Shah", "Haddad", "Novak"]
COMPANIES = ["Helix Dynamics", "Orbitra Labs", "Kestrel Systems", "Northgate Analytics", "Vantora Tech"]
PROJECTS = ["ORION", "ATLAS", "NEBULA", "KESTREL", "TITAN", "HALCYON"]
VENDORS = ["Northwind Supplies", "Brightline Traders", "Crescent Logistics", "Apex Office Mart"]
USB = [("SanDisk Ultra", "VID_0781&PID_5581"), ("Kingston DataTraveler", "VID_0951&PID_1666"),
       ("Samsung BAR Plus", "VID_090C&PID_1000"), ("HP x765w", "VID_03F0&PID_5A07")]
UPLOAD_SITES = ["files.dropzone-share.example", "quicksend-transfer.example", "cloudstash.example"]
JUNK_WORDS = ("cache index temp session buffer token render update sync backup queue shell "
              "thumbnail profile config layout paging registry store journal").split()


# --------------------------------------------------------------------------
# Scenario helpers
# --------------------------------------------------------------------------
class Ctx:
    """Shared state for scenario builders."""

    def __init__(self, rng: random.Random, difficulty: str, adversarial: bool = False):
        self.rng = rng
        self.difficulty = difficulty
        self.adversarial = adversarial
        self.files: list[FileRec] = []
        self.events: list[TruthEvent] = []
        self._n = 0
        first, last = rng.choice(FIRST), rng.choice(LAST)
        self.full_name = f"{first} {last}"
        self.user = f"{first[0].lower()}.{last.lower()}"
        self.company = rng.choice(COMPANIES)
        self.domain = "".join(w[0] for w in self.company.split()).upper() + "CORP"
        self.host = f"WKS-{rng.randint(100, 999)}"
        day = datetime(2026, 1, 5) + timedelta(days=rng.randint(0, 240))
        while day.weekday() >= 5:
            day += timedelta(days=1)
        self.t0 = day.replace(hour=rng.randint(8, 16), minute=rng.randint(0, 59), second=rng.randint(0, 59))
        self.home = f"C:\\Users\\{self.user}"

    def ago(self, days: int) -> datetime:
        """A time `days` before the incident at a random time of day (avoids repeating t0's clock time)."""
        d = (self.t0 - timedelta(days=days)).replace(hour=self.rng.randint(8, 18))
        return d.replace(minute=self.rng.randint(0, 59), second=self.rng.randint(0, 59))

    def t(self, minutes: float, jitter: int = 40) -> datetime:
        return self.t0 + timedelta(minutes=minutes, seconds=self.rng.randint(0, jitter))

    def add(self, name, path, content, created, modified=None, accessed=None, **kw) -> FileRec:
        self._n += 1
        modified = modified or created
        accessed = accessed or modified
        f = FileRec(id=f"F{self._n:02d}", name=name, path=path, content=content,
                    created=created, modified=modified, accessed=accessed, **kw)
        self.files.append(f)
        return f

    def event(self, time, type_, subject, source, description, aliases=None):
        self.events.append(TruthEvent(time, type_, subject, [a.lower() for a in (aliases or [subject])], source, description))

    def noise_files(self, count: int):
        rng = self.rng
        docs = self.home + "\\Documents"
        pool = [
            ("Team_Offsite_Agenda.docx", docs, lambda c: docx("Agenda: offsite planning, venue shortlist, travel budget.", self.full_name, self.user, c, c)),
            ("Expense_Policy_2026.pdf", docs, lambda c: pdf("Expense Policy", "HR Dept", c, "Claims must be filed within 30 days with receipts.")),
            ("todo.txt", self.home + "\\Desktop", lambda c: text("- renew parking pass\n- send timesheet\n- call IT about VPN\n")),
            ("wallpaper_mountains.jpg", self.home + "\\Pictures", lambda c: jpeg(rng, "Canon", "EOS 200D", c, "Holiday - mountains")),
            ("Quarterly_Townhall_Notes.docx", docs, lambda c: docx("Townhall: hiring update, new canteen vendor, Q&A.", "Comms Team", self.user, c, c)),
            ("printer_setup.txt", self.home + "\\Downloads", lambda c: text("Printer: FL3-MFP-02\nDriver: v5.1\nQueue: \\\\print01\\FL3\n")),
            ("Holiday_Calendar.pdf", docs, lambda c: pdf("Holiday Calendar", "HR Dept", c, "Public holidays and optional leave days for 2026.")),
            ("desktop.ini", self.home + "\\Desktop", lambda c: text("[.ShellClassInfo]\nLocalizedResourceName=@%SystemRoot%\\system32\\shell32.dll,-21769\n")),
            ("VPN_Guide.pdf", docs, lambda c: pdf("VPN Guide", "IT Helpdesk", c, "Connect using the corporate client, then authenticate with MFA.")),
            ("lunch_order.txt", self.home + "\\Desktop", lambda c: text("Fri lunch: 3x veg thali, 2x paneer wrap, 1x salad\n")),
        ]
        rng.shuffle(pool)
        out = []
        for name, path, make in pool[:count]:
            c = self.t0 - timedelta(days=rng.randint(3, 200), minutes=rng.randint(0, 600))
            m = c + timedelta(days=rng.randint(0, 2), minutes=rng.randint(0, 300))
            out.append(self.add(name, path, make(c), c, m, m + timedelta(days=rng.randint(0, 3))))
        return out

    def deleted_noise(self):
        rng = self.rng
        c = self.ago(rng.randint(10, 60))
        self.add("~WRL0003.tmp", self.home + "\\Documents", text("~temp autosave buffer 00031 lorem ipsum draft\n" * 2), c, fate="deleted")
        c2 = self.ago(rng.randint(20, 90))
        self.add("old_resume_draft.docx", self.home + "\\Documents",
                 docx("Curriculum vitae draft - personal, unrelated to incident.", self.full_name, self.user, c2, c2), c2, fate="deleted")

    def security_log(self, logon: datetime, logoff: datetime, cleared_at: datetime | None = None) -> tuple[bytes, bytes | None]:
        """Returns (current log, old copy). If the suspect cleared the log, the current log starts with
        EventID 1102 and loses everything before it; the old copy survives only in free space."""
        rng = self.rng
        lines = []
        for d in range(3, 0, -1):
            day = logon - timedelta(days=d)
            lines.append((day.replace(hour=8, minute=rng.randint(40, 59)), f"EventID=4624  Logon   User={self.domain}\\{self.user}  Type=2 (Interactive)  Host={self.host}"))
            lines.append((day.replace(hour=17, minute=rng.randint(30, 59)), f"EventID=4634  Logoff  User={self.domain}\\{self.user}  Host={self.host}"))
        for _ in range(4):
            t = logon - timedelta(minutes=rng.randint(5, 300))
            lines.append((t, f"EventID=4624  Logon   User=NT AUTHORITY\\SYSTEM  Type=5 (Service)  Host={self.host}"))
        lines.append((logon, f"EventID=4624  Logon   User={self.domain}\\{self.user}  Type=2 (Interactive)  Host={self.host}"))
        lines.append((logon + timedelta(minutes=rng.randint(2, 20)), f"EventID=4672  Special privileges assigned  User={self.domain}\\{self.user}"))
        lines.append((logoff, f"EventID=4634  Logoff  User={self.domain}\\{self.user}  Host={self.host}"))
        lines.sort()
        head = f"#EVTLOG Security host={self.host}\n"
        render = lambda rows: text(head + "".join(f"{fmt(t)}  {s}\n" for t, s in rows))
        if cleared_at is None:
            return render(lines), None
        after = [(cleared_at, f"EventID=1102  The audit log was cleared  Subject={self.domain}\\{self.user}")]
        after += [row for row in lines if row[0] > cleared_at]
        return render(after), render([row for row in lines if row[0] < cleared_at])

    def cover_tracks(self, logon, logoff, planted: dict, audit_entries: list, layout: str):
        """Adversarial suspect: plant a fabricated document and clear the Security log.
        Adds the planted file, the (partly wiped) logs, the audit trace and the truth events."""
        t_plant, t_clear = planted["time"], planted["clear"]
        audit_entries.append((t_plant, f"WRITE   {planted['path']}\\{planted['name']}  (notepad.exe)"))
        self.add(planted["name"], planted["path"], planted["content"], planted["fake"], planted["fake"], planted["fake"],
                 relevant=True, planted=True, tampered={"field": "created", "true": t_plant})
        now, old = self.security_log(logon, logoff, cleared_at=t_clear)
        self.add("Security.log", "C:\\Windows\\Logs", now, self.ago(120), logoff, logoff, kind="log", relevant=True)
        self.add("Security_old.log", "C:\\Windows\\Logs", old, self.ago(120), t_clear, t_clear,
                 fate="orphan", relevant=True, kind="log", layout=layout)
        self.event(t_plant, "FILE_CREATED", planted["name"], "fs_audit.log (WRITE by notepad.exe)",
                   planted["event"], [planted["name"]])
        self.event(t_clear, "LOG_CLEARED", "Security.log", "Security.log (EventID 1102)",
                   "Security event log cleared by the suspect", ["security.log", "security log", "security", "event log", "1102"])

    def audit_log(self, entries: list[tuple[datetime, str]]) -> bytes:
        rng = self.rng
        noise = []
        for _ in range(5):
            t = self.t0 + timedelta(minutes=rng.randint(-120, 60), seconds=rng.randint(0, 59))
            noise.append((t, rng.choice([
                "READ    C:\\ProgramData\\Backup\\catalog.idx  (svc_backup)",
                "WRITE   C:\\Windows\\Temp\\wu_scan.tmp  (TrustedInstaller)",
                "READ    C:\\Windows\\System32\\drivers\\etc\\hosts  (svchost.exe)",
                f"READ    {self.home}\\AppData\\Local\\IconCache.db  (explorer.exe)",
                "WRITE   C:\\ProgramData\\AV\\defs.bin  (av_update.exe)",
            ])))
        rows = sorted(entries + noise)
        return text(f"#AUDITLOG v2 host={self.host}\n" + "".join(f"{fmt(t)}  {s}\n" for t, s in rows))

    def browser_history(self, entries: list[tuple[datetime, str]]) -> bytes:
        rng = self.rng
        noise = []
        for _ in range(4):
            t = self.t0 + timedelta(minutes=rng.randint(-240, -10), seconds=rng.randint(0, 59))
            noise.append((t, rng.choice([
                "visit   https://news.example/tech",
                "visit   https://intranet.local/hr/leave",
                "search  \"weather this weekend\"  engine=search.example",
                "visit   https://mail.example/inbox",
                "search  \"best biryani near office\"  engine=search.example",
                "visit   https://docs.example/sheets",
            ])))
        rows = sorted(entries + noise)
        return text("#BROWSERHIST v1\n" + "".join(f"{fmt(t)}  {s}\n" for t, s in rows))


# --------------------------------------------------------------------------
# Scenario: insider data exfiltration
# --------------------------------------------------------------------------
def scenario_exfil(x: Ctx) -> dict:
    rng, d = x.rng, x.difficulty
    proj = rng.choice(PROJECTS)
    usb_name, usb_vid = rng.choice(USB)
    usb_sn = "".join(rng.choice("0123456789ABCDEF") for _ in range(12))
    site = rng.choice(UPLOAD_SITES)
    docs = x.home + "\\Documents"

    t_logon = x.t(0)
    t_modify = x.t(6)
    t_search = x.t(14)
    t_usb_in = x.t(21)
    t_copy = x.t(24)
    t_read_pdf = x.t(27)
    t_stash = x.t(29)
    t_upload = x.t(31)
    t_handover = x.t(33)
    t_del_doc = x.t(38)
    t_del_pdf = t_del_doc + timedelta(seconds=rng.randint(20, 50))
    t_stomp = x.t(40)
    t_usb_out = x.t(44)
    t_logoff = x.t(46)

    spec_name = f"{proj}_Design_Spec.docx"
    pricing_name = f"Client_Pricing_{x.t0.year}.pdf"
    handover_name = "Handover_Notes.docx"
    stash_name = "competitor_contacts.txt"
    photo_name = f"IMG_{rng.randint(2000, 9999)}.jpg"
    spec_created = x.ago(rng.randint(20, 60))
    stomp_fake = x.t0 - timedelta(days=rng.randint(300, 420), hours=rng.randint(1, 8))

    x.noise_files({"easy": 5, "medium": 7, "hard": 9}[d])
    x.deleted_noise()

    # Deleted confidential spec (fragmented on medium/hard)
    x.add(spec_name, docs,
          docx(f"{proj} system architecture. CONFIDENTIAL. Module breakdown, interface contracts, "
               f"cost model and supplier list for the {proj} platform. Do not distribute.",
               "Engineering", x.user, spec_created, t_modify),
          spec_created, t_modify, t_copy, fate="deleted", relevant=True,
          layout="contiguous" if d == "easy" else "fragmented")

    # Pricing sheet: directory entry purged -> orphan, must be carved by signature
    x.add(pricing_name, docs,
          pdf(f"Client Pricing {x.t0.year}", "Sales Ops", spec_created + timedelta(days=3),
              "Tier A discount 22%. Tier B discount 15%. Strategic accounts: floor price table attached."),
          spec_created + timedelta(days=3), spec_created + timedelta(days=3), t_read_pdf,
          fate="orphan", relevant=True, layout="contiguous" if d != "hard" else "fragmented")

    # Whiteboard photo (partially overwritten on medium/hard)
    photo_t = x.t0 - timedelta(days=1, minutes=rng.randint(0, 300))
    x.add(photo_name, x.home + "\\Pictures",
          jpeg(rng, "Apple", "iPhone 13", photo_t, f"whiteboard {proj} architecture"),
          photo_t, photo_t, photo_t, fate="deleted", relevant=True,
          layout="contiguous" if d == "easy" else "overwritten")

    # Browser history deleted
    hist = x.browser_history([
        (t_search, "search  \"how to permanently delete files windows\"  engine=search.example"),
        (t_upload - timedelta(minutes=2), f"visit   https://{site}/"),
    ])
    x.add("History.db", x.home + "\\AppData\\Local\\Browser\\Default", hist,
          x.ago(90), t_upload, t_upload, fate="deleted", relevant=True, kind="log")

    # File-system audit log: orphaned, carve via #AUDITLOG header
    audit_entries = [
        (t_copy, f"COPY    {docs}\\{spec_name} -> E:\\{spec_name}  (explorer.exe)"),
        (t_read_pdf, f"READ    {docs}\\{pricing_name}  (AcroRd32.exe)"),
        (t_del_doc, f"DELETE  {docs}\\{spec_name}  (explorer.exe)"),
        (t_del_pdf, f"DELETE  {docs}\\{pricing_name}  (explorer.exe)"),
        (t_stomp, f"PROCESS_START  {x.home}\\Downloads\\timestomp.exe  (cmd.exe)"),
        (t_stomp + timedelta(seconds=3), f"SETFILETIME  {docs}\\{handover_name}  created,modified -> {fmt(stomp_fake)}  (timestomp.exe)"),
    ]
    planted_name = "DiskCleanup_Report.log"
    if x.adversarial:
        cleanup_start = t_del_doc - timedelta(seconds=rng.randint(50, 90))
        x.cover_tracks(t_logon, t_logoff, {
            "name": planted_name, "path": "C:\\Windows\\Tasks", "time": x.t(42), "clear": x.t(45),
            "fake": cleanup_start,
            "content": text(
                "[Scheduled Task] DiskCleanup-Weekly\nRun as: NT AUTHORITY\\SYSTEM\n"
                f"Started: {fmt(cleanup_start)}\nPolicy: delete documents not modified for 30 days or more\n"
                f"Removed: {docs}\\{spec_name}   (last modified {fmt(x.ago(41))})\n"
                f"Removed: {docs}\\{pricing_name}   (last modified {fmt(x.ago(37))})\n"
                f"Finished: {fmt(t_del_pdf + timedelta(seconds=20))}   Status: OK\n"),
            "event": "Fake 'automatic cleanup' report planted to make the deletions look automated",
        }, audit_entries, "fragmented" if d == "hard" else "contiguous")
    audit = x.audit_log(audit_entries)
    x.add("fs_audit.log", "C:\\Windows\\Logs", audit, x.ago(30), t_stomp, t_stomp,
          fate="orphan", relevant=True, kind="log", layout="fragmented" if d == "hard" else "contiguous")

    # Time-stomped handover notes (active, but FS timestamps are fake)
    x.add(handover_name, docs,
          docx("Handover: all project files are with me offline. Will share with new team next week.",
               x.full_name, x.user, t_handover, t_handover),
          stomp_fake, stomp_fake, t_stomp, relevant=True,
          tampered={"field": "created", "true": t_handover})

    # Active logs
    if not x.adversarial:
        x.add("Security.log", "C:\\Windows\\Logs", x.security_log(t_logon, t_logoff)[0],
              x.ago(120), t_logoff, t_logoff, kind="log", relevant=True)
    usb = [
        (x.t0 - timedelta(days=12, minutes=rng.randint(0, 200)), "[PnP] Device arrival   VID_046D&PID_C52B  Logitech USB Receiver"),
        (t_usb_in, f"[PnP] Device arrival   {usb_vid}  {usb_name}  SN={usb_sn}  mounted as E:"),
        (t_usb_out, f"[PnP] Device removal   {usb_vid}  {usb_name}  SN={usb_sn}"),
        (x.t0 - timedelta(days=5, minutes=rng.randint(0, 200)), "[PnP] Device arrival   VID_0BDA&PID_58FD  Integrated Webcam"),
    ]
    usb.sort()
    x.add("usb_devices.log", "C:\\Windows\\INF", text("".join(f"{fmt(t)}  {s}\n" for t, s in usb)),
          x.ago(120), t_usb_out, t_usb_out, kind="log", relevant=True)
    proxy = [
        (t_upload - timedelta(minutes=9), "GET   https://intranet.local/wiki/onboarding  200"),
        (t_upload, f"POST  https://{site}/upload  200  bytes_out=48213  file={pricing_name}  user={x.user}"),
        (t_upload + timedelta(minutes=3), "GET   https://mail.example/inbox  200"),
        (x.t0 - timedelta(minutes=30), "GET   https://news.example/tech  200"),
    ]
    proxy.sort()
    x.add("proxy.log", "C:\\ProgramData\\Proxy", text("".join(f"{fmt(t)}  {s}\n" for t, s in proxy)),
          x.ago(60), t_upload + timedelta(minutes=3), kind="log", relevant=True)

    # Hidden volume content
    x.add(stash_name, "\\", text(f"Contacts shared with competitor re {proj}:\n- j.doyle@rival.example\n- procurement desk ext 4410\nPrice floor + spec on USB.\n"),
          t_stash, t_stash, t_stash, volume=2, relevant=True)

    ev = x.event
    ev(t_logon, "LOGON", x.user, "Security_old.log (recovered from free space)" if x.adversarial else "Security.log",
       f"{x.user} logs on interactively to {x.host}", [x.user, x.full_name])
    ev(t_modify, "FILE_MODIFIED", spec_name, f"{spec_name} (embedded metadata)", "Confidential design spec last modified", [spec_name])
    ev(t_search, "WEB_SEARCH", "how to permanently delete files", "History.db", "Searches how to permanently delete files",
       ["permanently delete", "delete files"])
    ev(t_usb_in, "USB_CONNECTED", usb_name, "usb_devices.log", f"USB drive {usb_name} connected as E:", [usb_name, usb_sn, usb_vid, "usb", "e:"])
    ev(t_copy, "FILE_COPIED", spec_name, "fs_audit.log", "Design spec copied to the USB drive", [spec_name])
    ev(t_read_pdf, "FILE_ACCESSED", pricing_name, "fs_audit.log", "Client pricing sheet opened", [pricing_name])
    ev(t_stash, "FILE_CREATED", stash_name, "Hidden volume directory", "Competitor contact list created on hidden volume", [stash_name])
    ev(t_upload, "CLOUD_UPLOAD", pricing_name, "proxy.log", f"Pricing sheet uploaded to {site}", [pricing_name, site])
    ev(t_handover, "FILE_CREATED", handover_name, f"{handover_name} (embedded metadata)", "Handover notes written (true creation time)", [handover_name])
    ev(t_del_doc, "FILE_DELETED", spec_name, "fs_audit.log", "Design spec deleted", [spec_name])
    ev(t_del_pdf, "FILE_DELETED", pricing_name, "fs_audit.log", "Pricing sheet deleted", [pricing_name])
    ev(t_stomp, "PROGRAM_RUN", "timestomp.exe", "fs_audit.log", "Anti-forensic tool timestomp.exe executed", ["timestomp"])
    ev(t_stomp + timedelta(seconds=3), "TIMESTAMP_ALTERED", handover_name, "fs_audit.log",
       f"Timestamps of {handover_name} back-dated to {fmt(stomp_fake)}", [handover_name])
    ev(t_usb_out, "USB_DISCONNECTED", usb_name, "usb_devices.log", "USB drive removed", [usb_name, usb_sn, usb_vid, "usb", "e:"])
    ev(t_logoff, "LOGOFF", x.user, "Security.log", f"{x.user} logs off", [x.user, x.full_name])

    return {
        "title": f"Project {proj} Leak",
        "brief": [
            f"{x.company} believes confidential material from Project {proj} reached a competitor. "
            f"The workstation {x.host}, used by {x.full_name} ({x.user}), was imaged the next morning.",
            "The user is suspected of copying and deleting files before leaving. Some files may have been "
            "deleted, some directory entries wiped, and some timestamps altered.",
            "Recover as much of the deleted material as you can, then rebuild what happened on the day of the incident.",
        ],
        "suspect": {"name": x.full_name, "user": x.user, "host": x.host, "company": x.company},
        "narrative": [
            f"{x.full_name} logged on at {fmt(t_logon)}, made a final edit to {spec_name} and searched how to permanently delete files.",
            f"A {usb_name} (SN {usb_sn}) was connected as E: and the spec was copied onto it. The pricing sheet was opened and uploaded to {site}.",
            f"A competitor contact list was saved on a hidden volume in unpartitioned space at the end of the disk.",
            f"{handover_name} was written to explain away missing files, then back-dated with timestomp.exe to {fmt(stomp_fake)}.",
            f"Both source documents were deleted, the USB drive was removed and the user logged off at {fmt(t_logoff)}. "
            f"The browser history was deleted and the audit log's directory entry was wiped.",
        ] + ([
            f"To cover their tracks, the suspect wrote {planted_name} in Notepad, claiming an automatic SYSTEM cleanup deleted the files, "
            f"and back-dated it to the time of the deletions. The audit log shows notepad.exe writing it later, and the recovered spec "
            f"was edited that same day, not 30+ days earlier as the report claims.",
            "The suspect then cleared the Security log (EventID 1102), wiping the logon record. An older copy of the log survived in free space.",
        ] if x.adversarial else []),
        "hints": [
            "The boot sector describes the partition layout. Compare the partition size with the total number of clusters.",
            "Not every deleted file still has a directory entry. Try a signature search for '#AUDITLOG' and '%PDF'.",
            "If an undeleted file turns into garbage halfway through, it was probably fragmented. Find where the rest continues and carve the clusters in order.",
            "Compare the timestamps stored inside documents (docProps/core.xml) with the file-system timestamps.",
            "Some log lines only make sense next to each other. Line up the USB log, the proxy log and the audit log by time.",
        ] + ([
            "A document can agree with itself and still be fake. Which program wrote each file, according to the audit log?",
            "A cleared event log starts with EventID 1102. Older copies of a log can survive in free space: search for '#EVTLOG'.",
        ] if x.adversarial else []),
    }


# --------------------------------------------------------------------------
# Scenario: invoice fraud cover-up
# --------------------------------------------------------------------------
def scenario_fraud(x: Ctx) -> dict:
    rng, d = x.rng, x.difficulty
    vendor = rng.choice(VENDORS)
    inv = rng.randint(4100, 4999)
    docs = x.home + "\\Documents\\Finance"
    bank = "netbanking.examplebank.example"

    t_logon = x.t(0)
    t_open_ledger = x.t(3)
    t_search = x.t(7)
    t_ledger_mod = x.t(9)
    t_forge = x.t(12)
    t_meta_tool = x.t(16)
    t_bank = x.t(22)
    t_confirm = x.t(25)
    t_offshore = x.t(27)
    t_del1 = x.t(31)
    t_del2 = t_del1 + timedelta(seconds=rng.randint(30, 50))
    t_del3 = t_del2 + timedelta(seconds=rng.randint(30, 50))
    t_logoff = x.t(38)

    orig_amt = rng.randint(18, 60) * 1000
    fake_amt = orig_amt + rng.randint(40, 90) * 1000
    ledger_name = "Q3_Vendor_Ledger.csv"
    orig_name = f"Invoice_{inv}_original.pdf"
    forged_name = f"Invoice_{inv}.pdf"
    confirm_name = "Bank_Transfer_Confirmation.pdf"
    cheque_name = "cheque_scan.jpg"
    offshore_name = "offshore_accounts.txt"
    inv_date = x.ago(rng.randint(40, 80))
    stomp_fake = inv_date + timedelta(minutes=rng.randint(10, 300))

    x.noise_files({"easy": 5, "medium": 7, "hard": 9}[d])
    x.deleted_noise()

    ledger_created = x.ago(85)
    x.add(ledger_name, docs,
          text("date,vendor,invoice,amount\n"
               f"{inv_date:%Y-%m-%d},{vendor},{inv},{fake_amt}\n"
               f"{inv_date + timedelta(days=4):%Y-%m-%d},Apex Office Mart,3981,12400\n"
               f"{inv_date + timedelta(days=9):%Y-%m-%d},Metro Power,3990,8800\n"),
          ledger_created, t_ledger_mod, t_ledger_mod, relevant=True)

    x.add(orig_name, docs,
          pdf(f"Invoice {inv}", vendor, inv_date, f"Invoice {inv} from {vendor}. Amount due: INR {orig_amt:,}. Terms: 30 days."),
          inv_date, inv_date, inv_date, fate="deleted", relevant=True,
          layout="contiguous" if d == "easy" else "fragmented")

    x.add(forged_name, docs,
          pdf(f"Invoice {inv}", vendor, t_forge, f"Invoice {inv} from {vendor}. Amount due: INR {fake_amt:,}. Terms: 30 days."),
          stomp_fake, stomp_fake, t_meta_tool, relevant=True,
          tampered={"field": "created", "true": t_forge})

    x.add(confirm_name, docs,
          pdf("Transfer Confirmation", "ExampleBank", t_confirm,
              f"NEFT transfer INR {fake_amt - orig_amt:,} to beneficiary acct XXXX{rng.randint(1000, 9999)}. Ref {rng.randint(10**9, 10**10 - 1)}."),
          t_confirm, t_confirm, t_confirm, fate="orphan", relevant=True,
          layout="fragmented" if d == "hard" else "contiguous")

    photo_t = x.t0 - timedelta(days=2, minutes=rng.randint(0, 300))
    x.add(cheque_name, x.home + "\\Pictures",
          jpeg(rng, "Samsung", "Galaxy A54", photo_t, f"cheque {vendor} INR {orig_amt}"),
          photo_t, photo_t, photo_t, fate="deleted", relevant=True,
          layout="contiguous" if d == "easy" else "overwritten")

    hist = x.browser_history([
        (t_search, "search  \"how to change pdf creation date\"  engine=search.example"),
        (t_bank, f"visit   https://{bank}/login"),
    ])
    x.add("History.db", x.home + "\\AppData\\Local\\Browser\\Default", hist,
          x.ago(90), t_bank, t_bank, fate="deleted", relevant=True, kind="log")

    audit_entries = [
        (t_open_ledger, f"READ    {docs}\\{ledger_name}  (excel.exe)"),
        (t_meta_tool, f"PROCESS_START  {x.home}\\Downloads\\pdf_meta_editor.exe  (explorer.exe)"),
        (t_meta_tool + timedelta(seconds=4), f"SETFILETIME  {docs}\\{forged_name}  created,modified -> {fmt(stomp_fake)}  (pdf_meta_editor.exe)"),
        (t_del1, f"DELETE  {docs}\\{orig_name}  (explorer.exe)"),
        (t_del2, f"DELETE  {docs}\\{confirm_name}  (explorer.exe)"),
        (t_del3, f"DELETE  {x.home}\\Pictures\\{cheque_name}  (explorer.exe)"),
    ]
    planted_name = f"Approval_Invoice_{inv}.txt"
    if x.adversarial:
        manager = f"{rng.choice([n for n in FIRST if n not in x.full_name])} {rng.choice([n for n in LAST if n not in x.full_name])}"
        approval_fake = inv_date + timedelta(days=1, minutes=rng.randint(30, 300))
        x.cover_tracks(t_logon, t_logoff, {
            "name": planted_name, "path": docs, "time": x.t(34), "clear": x.t(36), "fake": approval_fake,
            "content": text(
                f"From: {manager} (Finance Manager)\nTo: {x.user}\nDate: {fmt(approval_fake)}\n"
                f"Subject: RE: Invoice {inv}\n\nApproved for payment: INR {fake_amt:,} to {vendor}.\n"
                "Please process this week.\n"),
            "event": "Fake manager approval planted and back-dated to justify the inflated payment",
        }, audit_entries, "fragmented" if d == "hard" else "contiguous")
    audit = x.audit_log(audit_entries)
    x.add("fs_audit.log", "C:\\Windows\\Logs", audit, x.ago(30), t_del3, t_del3,
          fate="orphan", relevant=True, kind="log", layout="fragmented" if d == "hard" else "contiguous")

    if not x.adversarial:
        x.add("Security.log", "C:\\Windows\\Logs", x.security_log(t_logon, t_logoff)[0],
              x.ago(120), t_logoff, t_logoff, kind="log", relevant=True)
    proxy = [
        (t_bank - timedelta(minutes=14), "GET   https://intranet.local/finance/approvals  200"),
        (t_bank, f"GET   https://{bank}/login  200  user={x.user}"),
        (t_bank + timedelta(minutes=2), f"POST  https://{bank}/transfer/neft  200  user={x.user}"),
        (x.t0 - timedelta(minutes=40), "GET   https://news.example/markets  200"),
    ]
    proxy.sort()
    x.add("proxy.log", "C:\\ProgramData\\Proxy", text("".join(f"{fmt(t)}  {s}\n" for t, s in proxy)),
          x.ago(60), t_bank + timedelta(minutes=2), kind="log", relevant=True)

    x.add(offshore_name, "\\", text(f"Beneficiary: Crestline Holdings\nAcct XXXX{rng.randint(1000, 9999)} / SWIFT EXMPLXX\nSplit future {vendor} payments 60/40.\n"),
          t_offshore, t_offshore, t_offshore, volume=2, relevant=True)

    ev = x.event
    ev(t_logon, "LOGON", x.user, "Security_old.log (recovered from free space)" if x.adversarial else "Security.log",
       f"{x.user} logs on to {x.host}", [x.user, x.full_name])
    ev(t_open_ledger, "FILE_ACCESSED", ledger_name, "fs_audit.log", "Vendor ledger opened", [ledger_name])
    ev(t_search, "WEB_SEARCH", "how to change pdf creation date", "History.db", "Searches how to change a PDF's creation date",
       ["pdf creation date", "change pdf", "creation date"])
    ev(t_ledger_mod, "FILE_MODIFIED", ledger_name, "File system entry", f"Ledger amount for invoice {inv} altered", [ledger_name])
    ev(t_forge, "FILE_CREATED", forged_name, f"{forged_name} (embedded metadata)", "Forged invoice created (true creation time)", [forged_name])
    ev(t_meta_tool, "PROGRAM_RUN", "pdf_meta_editor.exe", "fs_audit.log", "Metadata editing tool executed", ["pdf_meta_editor"])
    ev(t_meta_tool + timedelta(seconds=4), "TIMESTAMP_ALTERED", forged_name, "fs_audit.log",
       f"Forged invoice back-dated to {fmt(stomp_fake)}", [forged_name])
    ev(t_bank, "WEB_VISIT", bank, "proxy.log / History.db", "Online banking portal accessed", [bank, "netbanking", "bank"])
    ev(t_confirm, "FILE_CREATED", confirm_name, f"{confirm_name} (embedded metadata)", "Bank transfer confirmation saved", [confirm_name])
    ev(t_offshore, "FILE_CREATED", offshore_name, "Hidden volume directory", "Offshore account notes created on hidden volume", [offshore_name])
    ev(t_del1, "FILE_DELETED", orig_name, "fs_audit.log", "Original invoice deleted", [orig_name])
    ev(t_del2, "FILE_DELETED", confirm_name, "fs_audit.log", "Transfer confirmation deleted", [confirm_name])
    ev(t_del3, "FILE_DELETED", cheque_name, "fs_audit.log", "Cheque scan deleted", [cheque_name])
    ev(t_logoff, "LOGOFF", x.user, "Security.log", f"{x.user} logs off", [x.user, x.full_name])

    return {
        "title": f"Invoice {inv} Fraud",
        "brief": [
            f"An internal audit at {x.company} found that invoice {inv} from {vendor} was paid at INR {fake_amt:,}, "
            f"but the vendor says they billed much less. The accounts workstation {x.host}, used by {x.full_name} ({x.user}), was imaged.",
            "The suspect may have forged the invoice, back-dated it, moved money and deleted the originals.",
            "Recover the deleted records, spot any tampered timestamps and rebuild the sequence of events.",
        ],
        "suspect": {"name": x.full_name, "user": x.user, "host": x.host, "company": x.company},
        "narrative": [
            f"{x.full_name} logged on at {fmt(t_logon)}, opened {ledger_name} and searched how to change a PDF's creation date.",
            f"The ledger was edited to show INR {fake_amt:,} for invoice {inv}, and a forged {forged_name} was created at {fmt(t_forge)}.",
            f"pdf_meta_editor.exe back-dated the forgery to {fmt(stomp_fake)} so it would look like the original.",
            f"The online banking portal was used and a transfer confirmation was saved. Offshore account notes were kept on a hidden volume.",
            f"The original invoice, the transfer confirmation and the cheque scan were deleted before the user logged off at {fmt(t_logoff)}.",
        ] + ([
            f"To cover their tracks, the suspect typed a fake manager approval ({planted_name}) in Notepad and back-dated it to weeks earlier. "
            f"It approves INR {fake_amt:,}, an amount that only existed after the ledger was edited that day, and the audit log shows notepad.exe writing it.",
            "The suspect then cleared the Security log (EventID 1102), wiping the logon record. An older copy of the log survived in free space.",
        ] if x.adversarial else []),
        "hints": [
            "The boot sector describes the partition layout. Compare the partition size with the total number of clusters.",
            "Not every deleted file still has a directory entry. Try a signature search for '#AUDITLOG' and '%PDF'.",
            "If an undeleted file turns into garbage halfway through, it was probably fragmented. Find where the rest continues and carve the clusters in order.",
            "A PDF records its own /CreationDate. Compare it with the file-system timestamps.",
            "Line up the audit log, proxy log and browser history by time to see the whole sequence.",
        ] + ([
            "A document can agree with itself and still be fake. Which program wrote each file, according to the audit log?",
            "A cleared event log starts with EventID 1102. Older copies of a log can survive in free space: search for '#EVTLOG'.",
        ] if x.adversarial else []),
    }


SCENARIOS = {"exfil": scenario_exfil, "fraud": scenario_fraud}


# --------------------------------------------------------------------------
# Disk layout
# --------------------------------------------------------------------------
class Layout:
    def __init__(self, rng: random.Random):
        self.rng = rng
        self.disk = bytearray(TOTAL_CLUSTERS * CLUSTER_SIZE)
        self.written: list[str | None] = [None] * TOTAL_CLUSTERS   # who last wrote the cluster
        self.fat: list[int] = [0] * TOTAL_CLUSTERS
        self.owner: list[str | None] = [None] * TOTAL_CLUSTERS

    def write(self, clusters: list[int], content: bytes, fid: str):
        for i, c in enumerate(clusters):
            chunk = content[i * CLUSTER_SIZE:(i + 1) * CLUSTER_SIZE].ljust(CLUSTER_SIZE, b"\x00")
            self.disk[c * CLUSTER_SIZE:(c + 1) * CLUSTER_SIZE] = chunk
            self.written[c] = fid

    def free_run(self, n: int, lo: int = DATA_START, hi: int = PARTITION_END, avoid: set[int] | None = None) -> list[int]:
        avoid = avoid or set()
        starts = [s for s in range(lo, hi - n + 1)
                  if all(self.written[c] is None and c not in avoid for c in range(s, s + n))]
        if not starts:
            raise RuntimeError("disk full")
        s = self.rng.choice(starts)
        return list(range(s, s + n))


def n_clusters(size: int) -> int:
    return max(1, -(-size // CLUSTER_SIZE))


def blocker_content(rng: random.Random, n: int) -> bytes:
    words = " ".join(rng.choice(JUNK_WORDS) for _ in range(n * 12))
    body = f"[cache]\n{words}\n".encode()
    return body[: n * CLUSTER_SIZE - rng.randint(1, 20)]


def build_case(seed: int | None = None, difficulty: str = "medium", scenario: str | None = None,
               adversarial: bool = False) -> Case:
    if difficulty not in DIFFICULTIES:
        difficulty = "medium"
    if seed is None:
        seed = random.SystemRandom().randint(10000, 99999)
    rng = random.Random(f"{seed}-{difficulty}")
    scenario = scenario if scenario in SCENARIOS else rng.choice(sorted(SCENARIOS))
    x = Ctx(rng, difficulty, adversarial)
    meta = SCENARIOS[scenario](x)
    files = x.files
    lay = Layout(rng)

    def extra_file(name: str, content: bytes, path: str = "C:\\Windows\\Temp") -> FileRec:
        return x.add(name, path, content, x.ago(rng.randint(1, 30)))

    main = [f for f in files if f.volume == 1]
    hvol = [f for f in files if f.volume == 2]

    # Place files: tricky layouts first so they get room
    order = sorted(main, key=lambda f: {"fragmented": 0, "overwritten": 1}.get(f.layout, 2))
    for f in order:
        n = n_clusters(f.size)
        if f.layout == "fragmented" and n >= 2:
            # split so the second fragment always holds at least one full cluster of real content
            k = rng.randint(max(1, n // 3), max(1, n - 2))
            first = lay.free_run(k + 2)
            frag1 = first[:k]
            # a blocker file sits right after fragment 1 so a naive contiguous undelete reads the wrong data
            b = extra_file(f"~cache_{rng.randint(1000, 9999)}.dat", blocker_content(rng, 2))
            b.clusters = first[k:k + 2]
            lay.write(b.clusters, b.content, b.id)
            lay.write(frag1, f.content[: k * CLUSTER_SIZE], f.id)
            frag2 = lay.free_run(n - k, avoid=set(range(first[0] - 2, first[-1] + 4)))
            lay.write(frag2, f.content[k * CLUSTER_SIZE:], f.id)
            f.clusters = frag1 + frag2
            f.recoverable = list(range(n))
        else:
            f.clusters = lay.free_run(n)
            lay.write(f.clusters, f.content, f.id)
            f.recoverable = list(range(n))
            if f.layout == "overwritten" and n >= 2:
                m = max(1, n // 3)
                tail = f.clusters[-m:]
                w = extra_file(f"thumbs_{rng.randint(100, 999)}.db", b"TCDB" + blocker_content(rng, m)[: m * CLUSTER_SIZE - 10],
                               x.home + "\\AppData\\Local\\Microsoft\\Windows\\Explorer")
                w.clusters = tail
                lay.write(tail, w.content, w.id)
                f.recoverable = list(range(n - m))

    # Hard mode decoy: an old, irrelevant partial PDF in unallocated space
    if difficulty == "hard":
        decoy = pdf("Canteen Menu", "Facilities", x.ago(300), "Mon: rajma chawal. Tue: pasta. Wed: dosa.")
        dec = x.add("(decoy) Canteen_Menu.pdf", "C:\\", decoy, x.ago(300), fate="orphan")
        dec.clusters = lay.free_run(n_clusters(len(decoy)))
        lay.write(dec.clusters, decoy, dec.id)
        dec.recoverable = list(range(len(dec.clusters)))

    # FAT: only active files on volume 1 are allocated
    for f in files:
        if f.volume == 1 and f.fate == "active":
            for c in f.clusters:
                lay.fat[c] = 1
                lay.owner[c] = f.id

    # Hidden volume in the unpartitioned tail
    label = rng.choice(["STASH", "ARCHIVE2", "BACKUP_OLD", "PRIVATE"])
    cur = HVOL_START + 2
    for f in hvol:
        f.clusters = list(range(cur, cur + n_clusters(f.size)))
        f.recoverable = list(range(len(f.clusters)))
        lay.write(f.clusters, f.content, f.id)
        cur += len(f.clusters) + rng.randint(0, 2)
    header = f"HVOL\x01label={label};clusters={TOTAL_CLUSTERS - HVOL_START}\n" + "".join(
        f"{f.name}|{f.size}|{f.clusters[0]}|{fmt(f.created)}|{fmt(f.modified)}\n" for f in hvol)
    lay.write([HVOL_START, HVOL_START + 1], header.encode()[: 2 * CLUSTER_SIZE], "HVOL")

    # Boot sector + directory region (cosmetic but inspectable)
    boot = (f"SZFAT1 OEM=SECTORZERO\nbytes_per_cluster={CLUSTER_SIZE}\ntotal_clusters={TOTAL_CLUSTERS}\n"
            f"part0 start=0 end={PARTITION_END - 1} type=0x0C label=SYSTEM\n").encode()
    lay.write(list(BOOT_CLUSTERS), boot, "BOOT")
    dir_bytes = b""
    for f in files:
        if f.volume == 1 and f.fate != "orphan" and f.clusters:
            nm = f.name.encode()
            if f.fate == "deleted":
                nm = b"\xE5" + nm[1:]
            dir_bytes += nm[:14].ljust(14, b" ") + f.clusters[0].to_bytes(2, "little") + f.size.to_bytes(2, "little")
    lay.write(list(DIR_CLUSTERS), dir_bytes[: len(DIR_CLUSTERS) * CLUSTER_SIZE], "DIR")
    for c in list(BOOT_CLUSTERS) + list(DIR_CLUSTERS):
        lay.fat[c] = 1

    # Fill never-written clusters with residue: zeros, junk text, or noise
    for c in range(TOTAL_CLUSTERS):
        if lay.written[c] is not None:
            continue
        r = rng.random()
        if r < 0.5:
            continue
        if r < 0.85:
            junk = " ".join(rng.choice(JUNK_WORDS) for _ in range(14)).encode()[:CLUSTER_SIZE]
        else:
            junk = bytes(rng.choice(range(1, 0xFE)) for _ in range(CLUSTER_SIZE))
        lay.disk[c * CLUSTER_SIZE:(c + 1) * CLUSTER_SIZE] = junk.ljust(CLUSTER_SIZE, b"\x00")

    code = f"SZ-{difficulty[0].upper()}{'A' if adversarial else ''}-{seed}"
    return Case(
        code=code, seed=seed, difficulty=difficulty, scenario=scenario, title=meta["title"],
        brief=meta["brief"],
        objectives=[
            "Recover deleted files, including files whose directory entries were wiped.",
            "Restore the original names of undeleted files.",
            "Find and examine any hidden data areas on the disk.",
            "Identify files with tampered timestamps and work out their real times.",
            "Rebuild the incident timeline and cite the evidence for each event.",
        ],
        suspect=meta["suspect"], narrative=meta["narrative"], hints=meta["hints"],
        files=files, events=sorted(x.events, key=lambda e: e.time),
        disk=lay.disk, fat=lay.fat, owner=lay.owner, hvol_label=label, base_time=x.t0, adversarial=adversarial,
    )
