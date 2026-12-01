"""
SectorZero Deleted-File & Metadata Recovery Trainer - API server.

Run from the project root:
    .venv\\Scripts\\python -m uvicorn main:app --app-dir backend --port 8000
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from generator import (BOOT_CLUSTERS, CLUSTER_SIZE, DIR_CLUSTERS, EVENT_TYPES, HVOL_START,
                       PARTITION_END, TOTAL_CLUSTERS, Case, build_case, fmt, n_clusters)
import diskimage
import evidence
import mentor
import store
from evidence import RELEVANCE, RISKS, extract_metadata, file_type
from scoring import HINT_PENALTY, parse_time, score

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"

app = FastAPI(title="SectorZero")

_cases: dict[str, Case] = {}
_sessions: dict[str, dict] = {}


# --------------------------------------------------------------------------
# Session storage (trainee progress on disk; the case itself is rebuilt from its seed)
# --------------------------------------------------------------------------
def _case_for(st: dict) -> Case:
    adv = st.get("adversarial", False)
    key = f"{st['seed']}-{st['difficulty']}-{st['scenario']}-{adv}"
    if key not in _cases:
        _cases[key] = build_case(st["seed"], st["difficulty"], st["scenario"], adv)
    return _cases[key]


def _load(sid: str) -> tuple[dict, Case]:
    if not re.fullmatch(r"[a-f0-9]{16}", sid):
        raise HTTPException(404, "Unknown session")
    st = _sessions.get(sid) if store.cache_ok() else None
    if st is None:
        st = store.load(sid)
        if st is None:
            raise HTTPException(404, "Unknown session")
        if store.cache_ok():
            _sessions[sid] = st
    return st, _case_for(st)


def _save(st: dict):
    store.save(st)


def _log(st: dict, action: str, detail: str = ""):
    st["actions"].append({"t": datetime.now().isoformat(timespec="seconds"), "action": action, "detail": detail})


def _editable(st: dict):
    if st["submitted"]:
        raise HTTPException(409, "This case has been submitted. Start a new case to keep practising.")


# --------------------------------------------------------------------------
# Byte helpers
# --------------------------------------------------------------------------
def _read_clusters(case: Case, clusters: list[int]) -> bytes:
    return b"".join(case.cluster_bytes(c) for c in clusters)


def _trim(data: bytes) -> bytes:
    """Trim a carve at a known footer, otherwise strip trailing zero padding."""
    if data.startswith(b"%PDF"):
        i = data.find(b"%%EOF")
        if i >= 0:
            end = i + 5
            return data[: end + 1] if data[end:end + 1] == b"\n" else data[:end]
    if data.startswith(b"\xFF\xD8\xFF"):
        i = data.find(b"\xFF\xD9")
        if i >= 0:
            return data[: i + 2]
    if data.startswith(b"PK\x03\x04"):
        i = data.find(b"PK\x05\x06")
        if i >= 0:
            return data[: i + 22]
    return data.rstrip(b"\x00")


def _view(name: str, data: bytes, extra: dict | None = None) -> dict:
    text = "".join(ch if (32 <= ord(ch) < 127 or ch in "\n\t") else "·" for ch in data[:6000].decode("latin-1"))
    hexlines = []
    for off in range(0, min(len(data), 2048), 16):
        chunk = data[off:off + 16]
        hexlines.append({"off": off, "hex": chunk.hex(" "),
                         "ascii": "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)})
    return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "type": file_type(data), "text": text, "hex": hexlines,
            "metadata": extract_metadata(data), **(extra or {})}


def _parse_spec(spec: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"[,\s]+", spec.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise HTTPException(400, f"Can't read cluster range '{part}'. Use a format like 40-44, 61, 62")
        a = int(m.group(1))
        b = int(m.group(2) or a)
        step = 1 if b >= a else -1
        out.extend(range(a, b + step, step))
    if not out:
        raise HTTPException(400, "No clusters given")
    if len(out) > 96:
        raise HTTPException(400, "Carve at most 96 clusters at a time")
    if any(c < 0 or c >= TOTAL_CLUSTERS for c in out):
        raise HTTPException(400, f"Clusters must be between 0 and {TOTAL_CLUSTERS - 1}")
    return out


def _compact(clusters: list[int]) -> str:
    parts, i = [], 0
    while i < len(clusters):
        j = i
        while j + 1 < len(clusters) and clusters[j + 1] == clusters[j] + 1:
            j += 1
        parts.append(str(clusters[i]) if i == j else f"{clusters[i]}-{clusters[j]}")
        i = j + 1
    return ", ".join(parts)


# --------------------------------------------------------------------------
# Public (trainee-visible) state - never includes ground truth
# --------------------------------------------------------------------------
def _entry_public(f, st) -> dict:
    deleted = f.fate == "deleted"
    flag = st["flags"].get(f.id, {})
    return {
        "id": f.id, "volume": f.volume,
        "name": ("?" + f.name[1:]) if deleted else f.name,
        "restored_name": st["restored"].get(f.id),
        "path": f.path, "size": f.size,
        "first_cluster": f.clusters[0] if f.clusters else None,
        "clusters": _compact(f.clusters) if not deleted else None,
        "created": fmt(f.created), "modified": fmt(f.modified), "accessed": fmt(f.accessed),
        "attrs": ("H" if f.hidden else "") + ("A" if not deleted else ""),
        "status": "deleted" if deleted else "active",
        "flag": flag,
    }


def _public(st: dict, case: Case) -> dict:
    entries = [_entry_public(f, st) for f in case.files if f.fate != "orphan" and (f.volume == 1 or st["mounted"])]
    names = {f.id: f.name for f in case.files}
    cmap = []
    for c in range(TOTAL_CLUSTERS):
        if c in BOOT_CLUSTERS:
            cmap.append("B")
        elif c in DIR_CLUSTERS:
            cmap.append("D")
        elif c >= PARTITION_END:
            cmap.append("U")
        else:
            cmap.append("A" if case.fat[c] else "F")
    owners = {c: names[case.owner[c]] for c in range(TOTAL_CLUSTERS) if case.owner[c] in names}
    return {
        "sid": st["sid"], "mode": st.get("mode", "free"), "adversarial": case.adversarial, "code": case.code, "seed": case.seed, "difficulty": case.difficulty,
        "title": case.title, "brief": case.brief, "objectives": case.objectives,
        "suspect": case.suspect, "started": st["started"], "submitted": st["submitted"],
        "disk": {"cluster_size": CLUSTER_SIZE, "total": TOTAL_CLUSTERS, "partition_end": PARTITION_END,
                 "map": "".join(cmap), "owners": owners},
        "mounted": st["mounted"], "hvol_label": case.hvol_label if st["mounted"] else None,
        "entries": entries,
        "locker": [{k: v for k, v in it.items() if k != "data"} for it in st["locker"]],
        "timeline": sorted(st["timeline"], key=lambda e: (parse_time(e["time"]) or datetime.max, e["id"])),
        "event_types": EVENT_TYPES,
        "hints": case.hints[: st["hints_used"]], "hints_used": st["hints_used"],
        "hints_left": len(case.hints) - st["hints_used"], "hint_penalty": HINT_PENALTY,
        "report": st.get("report"),
        "mentor": st.get("mentor", []),
    }


# --------------------------------------------------------------------------
# Request models
# --------------------------------------------------------------------------
class NewCase(BaseModel):
    difficulty: str = "medium"
    seed: int | None = None
    scenario: str | None = None
    mode: str = "free"   # free | tutorial | demo
    adversarial: bool = False   # the suspect plants evidence and clears logs


class SearchReq(BaseModel):
    pattern: str
    mode: str = "text"   # text | hex


class UndeleteReq(BaseModel):
    entry_id: str
    restored_name: str


class CarveReq(BaseModel):
    clusters: str
    name: str = ""
    trim: bool = True


class MountReq(BaseModel):
    cluster: int


class EntryReq(BaseModel):
    entry_id: str


class FlagReq(BaseModel):
    entry_id: str
    tampered: bool
    corrected: str | None = None


class RelevantReq(BaseModel):
    relevant: bool


class MentorReq(BaseModel):
    question: str = ""
    level: str = "hint"
    view: str = ""
    task: str = "guide"      # guide | correlate | contradictions | hypothesis | corroborate | assumptions
    item_id: str | None = None


class AssessReq(BaseModel):
    risk: str | None = None             # low | medium | high
    relevance: str | None = None        # central | supporting | unrelated
    corroborated_by: list[str] = []
    reason: str = ""
    real_time: str | None = None        # for high risk on a file with a directory entry


class EventReq(BaseModel):
    time: str
    type: str
    subject: str = ""
    source: str = ""
    note: str = ""


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.post("/api/case")
def new_case(req: NewCase):
    mode = req.mode if req.mode in ("free", "tutorial", "demo") else "free"
    if mode != "free":
        # tutorial and demo always use an easy insider-leak case so the walkthrough text fits
        req.difficulty, req.scenario, req.adversarial = "easy", "exfil", False
    case = build_case(req.seed, req.difficulty, req.scenario, req.adversarial)
    sid = secrets.token_hex(8)
    st = {"sid": sid, "mode": mode, "adversarial": case.adversarial, "seed": case.seed, "difficulty": case.difficulty, "scenario": case.scenario,
          "started": datetime.now().isoformat(timespec="seconds"), "submitted": False, "report": None,
          "hints_used": 0, "mounted": False, "restored": {}, "locker": [], "flags": {}, "timeline": [],
          "actions": [], "next_id": 1}
    _cases[f"{case.seed}-{case.difficulty}-{case.scenario}-{case.adversarial}"] = case
    _sessions[sid] = st
    _log(st, "CASE_CREATED", case.code)
    _save(st)
    return _public(st, case)


@app.get("/api/session/{sid}")
def get_session(sid: str):
    st, case = _load(sid)
    return _public(st, case)


@app.get("/api/session/{sid}/clusters")
def clusters(sid: str, start: int, count: int = 1):
    st, case = _load(sid)
    count = max(1, min(count, 16))
    out = []
    for c in range(max(0, start), min(TOTAL_CLUSTERS, start + count)):
        data = case.cluster_bytes(c)
        out.append({"cluster": c, "offset": c * CLUSTER_SIZE,
                    "rows": [{"hex": data[o:o + 16].hex(" "),
                              "ascii": "".join(chr(b) if 32 <= b < 127 else "." for b in data[o:o + 16])}
                             for o in range(0, CLUSTER_SIZE, 16)]})
    return out


@app.post("/api/session/{sid}/search")
def search(sid: str, req: SearchReq):
    st, case = _load(sid)
    try:
        if req.mode == "hex":
            needle = bytes.fromhex(req.pattern.replace(" ", ""))
        else:
            needle = req.pattern.encode("latin-1")
    except ValueError:
        raise HTTPException(400, "Invalid hex pattern")
    if not needle:
        raise HTTPException(400, "Empty pattern")
    hits, i, disk = [], 0, bytes(case.disk)
    while len(hits) < 200:
        i = disk.find(needle, i)
        if i < 0:
            break
        hits.append({"cluster": i // CLUSTER_SIZE, "offset": i % CLUSTER_SIZE})
        i += 1
    _log(st, "SEARCH", f"{req.mode}:{req.pattern} -> {len(hits)} hits")
    _save(st)
    return {"hits": hits}


def _add_locker(st: dict, name: str, source: str, origin: str, data: bytes, clusters: str) -> dict:
    item = {"id": f"L{st['next_id']:03d}", "name": name, "source": source, "origin": origin,
            "clusters": clusters, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "type": file_type(data), "relevant": False,
            "added": datetime.now().isoformat(timespec="seconds"),
            "data": base64.b64encode(data).decode()}
    st["next_id"] += 1
    st["locker"].append(item)
    return item


@app.post("/api/session/{sid}/undelete")
def undelete(sid: str, req: UndeleteReq):
    st, case = _load(sid)
    _editable(st)
    f = case.file(req.entry_id)
    if not f or f.fate != "deleted" or f.volume != 1:
        raise HTTPException(400, "That entry is not a deleted file")
    name = req.restored_name.strip()
    if not name or len(name) > 120:
        raise HTTPException(400, "Enter the restored file name")
    # FAT keeps only the first cluster + size of a deleted file; the chain is gone,
    # so recovery assumes the clusters were contiguous.
    n = n_clusters(f.size)
    cl = [c for c in range(f.clusters[0], f.clusters[0] + n) if c < TOTAL_CLUSTERS]
    data = _read_clusters(case, cl)[: f.size]
    st["restored"][f.id] = name
    item = _add_locker(st, name, "undelete", f"entry {f.id}", data, _compact(cl))
    _log(st, "UNDELETE", f"{f.id} as {name}")
    _save(st)
    return {"item": {k: v for k, v in item.items() if k != "data"}, "state": _public(st, case)}


@app.post("/api/session/{sid}/carve")
def carve(sid: str, req: CarveReq):
    st, case = _load(sid)
    _editable(st)
    cl = _parse_spec(req.clusters)
    data = _read_clusters(case, cl)
    if req.trim:
        data = _trim(data)
    if not data:
        raise HTTPException(400, "Those clusters are empty")
    name = req.name.strip() or f"carved_{cl[0]:03d}.bin"
    item = _add_locker(st, name[:120], "carve", "unallocated space" if all(not case.fat[c] for c in cl) else "raw clusters",
                       data, _compact(cl))
    _log(st, "CARVE", f"{_compact(cl)} as {name}")
    _save(st)
    return {"item": {k: v for k, v in item.items() if k != "data"}, "state": _public(st, case)}


@app.post("/api/session/{sid}/export")
def export(sid: str, req: EntryReq):
    st, case = _load(sid)
    _editable(st)
    f = case.file(req.entry_id)
    if not f or f.fate != "active" or (f.volume == 2 and not st["mounted"]):
        raise HTTPException(400, "Only active (allocated) files can be exported. Use Undelete for deleted entries.")
    data = _read_clusters(case, f.clusters)[: f.size]
    item = _add_locker(st, f.name, "export" if f.volume == 1 else "hidden volume", f"entry {f.id}", data, _compact(f.clusters))
    _log(st, "EXPORT", f.id)
    _save(st)
    return {"item": {k: v for k, v in item.items() if k != "data"}, "state": _public(st, case)}


@app.post("/api/session/{sid}/mount")
def mount(sid: str, req: MountReq):
    st, case = _load(sid)
    _editable(st)
    if not case.cluster_bytes(req.cluster).startswith(b"HVOL"):
        raise HTTPException(400, f"No volume header at cluster {req.cluster}.")
    st["mounted"] = True
    _log(st, "MOUNT", str(req.cluster))
    _save(st)
    return _public(st, case)


@app.get("/api/session/{sid}/entry/{fid}")
def view_entry(sid: str, fid: str):
    st, case = _load(sid)
    f = case.file(fid)
    if not f or f.fate != "active" or (f.volume == 2 and not st["mounted"]):
        raise HTTPException(400, "This file can't be opened directly. Deleted files must be recovered first.")
    data = _read_clusters(case, f.clusters)[: f.size]
    return _view(f.name, data, {"path": f.path})


@app.get("/api/session/{sid}/locker/{iid}")
def view_locker(sid: str, iid: str):
    st, case = _load(sid)
    it = next((i for i in st["locker"] if i["id"] == iid), None)
    if not it:
        raise HTTPException(404, "Not in the evidence locker")
    return _view(it["name"], base64.b64decode(it["data"]), {"source": it["source"], "clusters": it["clusters"]})


@app.post("/api/session/{sid}/locker/{iid}/relevant")
def mark_relevant(sid: str, iid: str, req: RelevantReq):
    st, case = _load(sid)
    _editable(st)
    it = next((i for i in st["locker"] if i["id"] == iid), None)
    if not it:
        raise HTTPException(404, "Not in the evidence locker")
    it["relevant"] = req.relevant
    _save(st)
    return _public(st, case)


@app.get("/api/session/{sid}/locker/{iid}/dna")
def item_dna(sid: str, iid: str):
    st, case = _load(sid)
    it = next((i for i in st["locker"] if i["id"] == iid), None)
    if not it:
        raise HTTPException(404, "Not in the evidence locker")
    return evidence.analyze(case, st, it)


@app.post("/api/session/{sid}/locker/{iid}/assess")
def assess_item(sid: str, iid: str, req: AssessReq):
    st, case = _load(sid)
    _editable(st)
    it = next((i for i in st["locker"] if i["id"] == iid), None)
    if not it:
        raise HTTPException(404, "Not in the evidence locker")
    if req.risk not in (None, *RISKS) or req.relevance not in (None, *RELEVANCE):
        raise HTTPException(400, "Unknown rating")
    ids = {i["id"] for i in st["locker"]}
    it["assess"] = {"risk": req.risk, "relevance": req.relevance,
                    "corroborated_by": [c for c in req.corroborated_by if c in ids and c != iid],
                    "reason": req.reason.strip()[:500]}
    if req.relevance:
        it["relevant"] = req.relevance != "unrelated"
    # a high manipulation risk on a file that has a directory entry is the same judgement as flagging its dates
    entry = evidence.linked_entry(case, it)
    if entry is not None:
        if req.risk == "high":
            prev = st["flags"].get(entry.id, {})
            corrected = (req.real_time or "").strip() or prev.get("corrected")
            st["flags"][entry.id] = {"tampered": True, "corrected": corrected}
        elif req.risk in ("low", "medium"):
            st["flags"].pop(entry.id, None)
    _log(st, "ASSESS", f"{iid} risk={req.risk} relevance={req.relevance}")
    _save(st)
    return _public(st, case)


@app.delete("/api/session/{sid}/locker/{iid}")
def remove_locker(sid: str, iid: str):
    st, case = _load(sid)
    _editable(st)
    st["locker"] = [i for i in st["locker"] if i["id"] != iid]
    _save(st)
    return _public(st, case)


@app.post("/api/session/{sid}/flag")
def flag(sid: str, req: FlagReq):
    st, case = _load(sid)
    _editable(st)
    if not case.file(req.entry_id):
        raise HTTPException(404, "Unknown entry")
    if req.tampered:
        st["flags"][req.entry_id] = {"tampered": True, "corrected": (req.corrected or "").strip() or None}
    else:
        st["flags"].pop(req.entry_id, None)
    _log(st, "FLAG", f"{req.entry_id}={req.tampered}")
    _save(st)
    return _public(st, case)


@app.post("/api/session/{sid}/timeline")
def add_event(sid: str, req: EventReq):
    st, case = _load(sid)
    _editable(st)
    if req.type not in EVENT_TYPES:
        raise HTTPException(400, "Unknown event type")
    t = parse_time(req.time)
    if not t:
        raise HTTPException(400, "Time must look like YYYY-MM-DD HH:MM:SS")
    st["timeline"].append({"id": f"T{st['next_id']:03d}", "time": fmt(t), "type": req.type,
                           "subject": req.subject.strip()[:200], "source": req.source.strip()[:200],
                           "note": req.note.strip()[:300]})
    st["next_id"] += 1
    _log(st, "TIMELINE_ADD", req.type)
    _save(st)
    return _public(st, case)


@app.delete("/api/session/{sid}/timeline/{eid}")
def remove_event(sid: str, eid: str):
    st, case = _load(sid)
    _editable(st)
    st["timeline"] = [e for e in st["timeline"] if e["id"] != eid]
    _save(st)
    return _public(st, case)


@app.post("/api/session/{sid}/hint")
def hint(sid: str):
    st, case = _load(sid)
    _editable(st)
    if st["hints_used"] >= len(case.hints):
        raise HTTPException(400, "No hints left")
    st["hints_used"] += 1
    _log(st, "HINT", str(st["hints_used"]))
    _save(st)
    return _public(st, case)


@app.get("/api/session/{sid}/demo-plan")
def demo_plan(sid: str):
    """Solution script for the auto-play demo. Only demo sessions may read it."""
    st, case = _load(sid)
    if st.get("mode") != "demo":
        raise HTTPException(403, "The solution is only available in demo mode")
    rel = [f for f in case.files if f.relevant]
    return {
        "undeletes": [{"entry_id": f.id, "name": f.name, "shown": "?" + f.name[1:]}
                      for f in rel if f.fate == "deleted" and f.volume == 1],
        "carves": [{"name": f.name, "clusters": _compact(f.clusters),
                    "search": "#AUDITLOG" if f.content.startswith(b"#AUDITLOG") else "%PDF" if f.content.startswith(b"%PDF") else None}
                   for f in rel if f.fate == "orphan"],
        "tampered": [{"entry_id": f.id, "name": f.name, "true_time": fmt(f.tampered["true"])} for f in rel if f.tampered],
        "hvol_cluster": HVOL_START,
        "hidden_files": [{"entry_id": f.id, "name": f.name} for f in rel if f.volume == 2],
        "events": [{"time": fmt(e.time), "type": e.type, "subject": e.subject, "source": e.source} for e in case.events],
    }


_images: dict[str, bytes] = {}


def _image_for(case: Case) -> bytes:
    if case.code not in _images:
        if len(_images) > 8:
            _images.clear()
        _images[case.code] = diskimage.build_image(case)
    return _images[case.code]


@app.get("/api/session/{sid}/disk-image/info")
def disk_image_info(sid: str):
    st, case = _load(sid)
    return diskimage.image_info(_image_for(case), case)


@app.get("/api/session/{sid}/disk-image")
def disk_image(sid: str):
    """The case as a raw FAT16 disk image for Autopsy, FTK Imager or The Sleuth Kit."""
    st, case = _load(sid)
    img = _image_for(case)
    _log(st, "EXPORT_IMAGE", case.code)
    _save(st)
    info = diskimage.image_info(img, case)
    return Response(img, media_type="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{info["filename"]}"',
        "X-SHA256": info["sha256"],
    })


@app.get("/api/config")
def config():
    # the 16 MiB disk image is over the hosting response limit, so it is a desktop-only feature
    return {"hosted": store.HOSTED, "disk_image": not store.HOSTED}


@app.get("/api/mentor/status")
def mentor_status():
    return mentor.status()


@app.post("/api/session/{sid}/mentor")
def ask_mentor(sid: str, req: MentorReq):
    st, case = _load(sid)
    q = req.question.strip()
    if req.task not in mentor.TASKS:
        raise HTTPException(400, "Unknown mentor task")
    if not q and req.task in ("guide", "hypothesis"):
        raise HTTPException(400, "Type a question or hypothesis for the mentor" if req.task == "guide" else "Type your hypothesis first")
    if req.task == "corroborate" and not any(i["id"] == req.item_id for i in st["locker"]):
        raise HTTPException(400, "Choose an item from your evidence locker")
    locker_bytes = {it["id"]: base64.b64decode(it["data"]) for it in st["locker"]}
    out = mentor.ask(case, st, locker_bytes, q[:500], req.level, req.view[:40], req.task, req.item_id)
    _log(st, "MENTOR", f"{req.task}/{out['level']}/{out['source']}")
    _save(st)
    return out


@app.post("/api/session/{sid}/submit")
def submit(sid: str):
    st, case = _load(sid)
    _editable(st)
    locker_bytes = {it["id"]: base64.b64decode(it["data"]) for it in st["locker"]}
    rep = score(case, st, locker_bytes)
    started = datetime.fromisoformat(st["started"])
    rep["duration_min"] = round((datetime.now() - started).total_seconds() / 60, 1)
    rep["actions"] = len(st["actions"])
    rep["mentor_questions"] = len(st.get("mentor", []))
    rep["narrative"] = case.narrative
    rep["title"] = case.title
    st["submitted"] = True
    st["report"] = rep
    _log(st, "SUBMIT", str(rep["total"]))
    _save(st)
    return _public(st, case)


# --------------------------------------------------------------------------
# Frontend
# --------------------------------------------------------------------------
@app.middleware("http")
async def no_cache_frontend(request, call_next):
    # the prototype changes often; make browsers always fetch the latest page and scripts
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def index():
    return FileResponse(FRONTEND / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
