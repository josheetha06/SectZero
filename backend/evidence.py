"""
Evidence DNA: a structured profile of every artifact in the trainee's evidence locker.

Facts (measured by the tool, from what the trainee can see - never from the answer key):
  1. Origin                   how the item was obtained and from where
  2. Timestamp consistency    file-system dates vs dates stored inside the file, date ordering
  3. Metadata                 fields embedded in the content
  4. SHA-256 & integrity      fingerprint, start/end markers, size vs directory entry
  5. Relationships            other files that mention this item, and names this item mentions

Judgements (made by the trainee, graded on the report):
  6. Independent corroboration  which other items confirm it
  7. Manipulation risk          low / medium / high
  8. Causal relevance           central / supporting / unrelated

The tool never says whether an item is trustworthy. It shows the facts; the trainee decides.
This module also computes "observations" about the trainee's own work (contradictions,
correlations, unsupported judgements) that the mentor uses to ask questions.
"""
from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime

from generator import Case, fmt

TS_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
RISKS = ("low", "medium", "high")
RELEVANCE = ("central", "supporting", "unrelated")


# --------------------------------------------------------------------------
# Content helpers (shared with the API)
# --------------------------------------------------------------------------
def file_type(data: bytes) -> str:
    if data.startswith(b"%PDF"):
        return "PDF document"
    if data.startswith(b"PK\x03\x04"):
        return "Word document"
    if data.startswith(b"\xFF\xD8\xFF"):
        return "Photo (JPEG)"
    if data.startswith(b"#AUDITLOG"):
        return "Audit log (file activity)"
    if data.startswith(b"#BROWSERHIST"):
        return "Browser history"
    if data.startswith(b"HVOL"):
        return "Hidden volume header"
    printable = sum(1 for b in data[:256] if 32 <= b < 127 or b in (9, 10, 13))
    return "Text file" if data and printable / min(len(data), 256) > 0.9 else "Unknown data"


def extract_metadata(data: bytes) -> list[dict]:
    s = data.decode("latin-1")
    out = []

    def add(field, value, time=None):
        out.append({"field": field, "value": value, "time": time})

    for tag, label in (("dc:creator", "Author"), ("cp:lastModifiedBy", "Last modified by")):
        m = re.search(rf"<{tag}>(.*?)</{tag}>", s)
        if m:
            add(label, m.group(1))
    for tag, label in (("dcterms:created", "Created (embedded)"), ("dcterms:modified", "Modified (embedded)")):
        m = re.search(rf"<{tag}>(\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\d)Z?</{tag}>", s)
        if m:
            t = m.group(1).replace("T", " ")
            add(label, t, t)
    for key, label in (("Title", "Title"), ("Author", "Author")):
        m = re.search(rf"/{key} \((.*?)\)", s)
        if m:
            add(label, m.group(1))
    m = re.search(r"/CreationDate \(D:(\d{14})\)", s)
    if m:
        t = fmt(datetime.strptime(m.group(1), "%Y%m%d%H%M%S"))
        add("CreationDate (embedded)", t, t)
    for key in ("Make", "Model", "ImageDescription"):
        m = re.search(rf"{key}: ([^\n]*)", s)
        if m:
            add(key, m.group(1))
    m = re.search(r"DateTimeOriginal: (\d{4}):(\d\d):(\d\d) (\d\d:\d\d:\d\d)", s)
    if m:
        t = f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}"
        add("DateTimeOriginal (EXIF)", t, t)
    return out


def text_of(data: bytes) -> str:
    return "".join(ch if (32 <= ord(ch) < 127 or ch in "\n\t") else "·" for ch in data.decode("latin-1"))


def item_bytes(item: dict) -> bytes:
    return base64.b64decode(item["data"])


def _dt(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def _span(seconds: float) -> str:
    s = abs(int(seconds))
    if s >= 86400 * 2:
        return f"{s // 86400} days"
    if s >= 3600 * 2:
        return f"{s // 3600} hours"
    if s >= 120:
        return f"{s // 60} minutes"
    return f"{s} seconds"


# --------------------------------------------------------------------------
# What the trainee can see
# --------------------------------------------------------------------------
def visible_files(case: Case, st: dict) -> list:
    """Live files the trainee can open directly (no recovery needed)."""
    return [f for f in case.files if f.fate == "active" and (f.volume == 1 or st["mounted"])]


def linked_entry(case: Case, item: dict):
    """The directory entry an item came from, if any. Only its visible fields may be used."""
    if item["origin"].startswith("entry "):
        return case.file(item["origin"][6:])
    return None


# --------------------------------------------------------------------------
# DNA facts
# --------------------------------------------------------------------------
END_MARKERS = {"PDF document": b"%%EOF", "Word document": b"PK\x05\x06", "Photo (JPEG)": b"\xFF\xD9"}
START_MARKERS = {"PDF document": "%PDF", "Word document": "PK 03 04", "Photo (JPEG)": "FF D8 FF",
                 "Audit log (file activity)": "#AUDITLOG", "Browser history": "#BROWSERHIST"}


def analyze(case: Case, st: dict, item: dict) -> dict:
    data = item_bytes(item)
    kind = file_type(data)
    entry = linked_entry(case, item)
    deleted_entry = entry is not None and entry.fate == "deleted"
    txt = text_of(data)

    # 1. Origin
    method = {
        "undelete": "Recovered from a deleted directory entry",
        "carve": "Rebuilt from raw disk blocks" + (" in free space" if item["origin"] == "unallocated space" else ""),
        "export": "Copied from a live (not deleted) file",
        "hidden volume": "Copied from the hidden volume outside the partition",
    }.get(item["source"], item["source"])
    origin_notes = {
        "undelete": "Recovery assumed the file's blocks were in one piece. Check the content is complete.",
        "carve": "No directory entry: the name you gave it is your own, and there are no file-system dates.",
        "export": "The file was still allocated, so its content and file-system dates are as the disk records them.",
        "hidden volume": "Stored where the normal file system can't see it. Consider why someone would put it there.",
    }
    origin = {"method": method, "blocks": item["clusters"], "note": origin_notes.get(item["source"], ""),
              "path": entry.path if entry is not None else None}

    # 4. Integrity
    integrity = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "type": kind, "checks": []}
    if kind in START_MARKERS:
        integrity["checks"].append({"label": "Start marker", "value": f"{START_MARKERS[kind]} present", "state": "same"})
    if kind in END_MARKERS:
        found = END_MARKERS[kind] in data
        integrity["checks"].append({"label": "End marker", "value": "present" if found else "not found (file may be cut off)",
                                    "state": "same" if found else "diff"})
    if entry is not None:
        match = entry.size == len(data)
        integrity["checks"].append({"label": "Size vs directory entry", "value": f"{len(data)} of {entry.size} bytes",
                                    "state": "same" if match else "diff"})
    if kind in ("Text file", "Audit log (file activity)", "Browser history"):
        junk = sum(1 for ch in txt if ch == "·")
        integrity["checks"].append({"label": "Readable text", "value": f"{100 - round(100 * junk / max(1, len(txt)))}%",
                                    "state": "same" if junk == 0 else "diff"})

    # 3. Metadata
    metadata = extract_metadata(data)

    # 2. Timestamp consistency
    ts = {"fs": None, "embedded": [m for m in metadata if m["time"]], "checks": []}
    if entry is not None:
        ts["fs"] = {"created": fmt(entry.created), "modified": fmt(entry.modified), "accessed": fmt(entry.accessed)}
        if entry.accessed < entry.created:
            ts["checks"].append({"text": "Accessed is earlier than Created", "state": "diff"})
        if entry.modified < entry.created:
            ts["checks"].append({"text": "Modified is earlier than Created (normal for copied files)", "state": "note"})
        inner = next((m for m in ts["embedded"] if "Created" in m["field"] or "CreationDate" in m["field"] or "DateTimeOriginal" in m["field"]), None)
        if inner:
            gap = (entry.created - _dt(inner["time"])).total_seconds()
            if abs(gap) > 600:
                side = "earlier" if gap < 0 else "later"
                ts["checks"].append({"text": f"File-system Created is {_span(gap)} {side} than the date inside the file ({inner['field']})",
                                     "state": "diff"})
            else:
                ts["checks"].append({"text": f"File-system Created and {inner['field']} agree (within {_span(gap)})", "state": "same"})
        elif not deleted_entry:
            ts["checks"].append({"text": "No date stored inside the file to compare with", "state": "note"})
    else:
        ts["checks"].append({"text": "No file-system dates: this item has no directory entry", "state": "note"})
    lines = [m.group(1) for m in (TS_LINE.match(l) for l in txt.split("\n")) if m]
    if lines:
        ts["checks"].append({"text": f"Contains {len(lines)} timestamped lines, from {min(lines)} to {max(lines)}", "state": "note"})

    # 5. Relationships
    relationships = relations(case, st, item)

    return {"item": {k: v for k, v in item.items() if k != "data"}, "origin": origin, "timestamps": ts,
            "metadata": metadata, "integrity": integrity, "relationships": relationships,
            "assess": item.get("assess") or {}}


def _names_for(case: Case, item: dict) -> list[str]:
    names = {item["name"]}
    entry = linked_entry(case, item)
    if entry is not None and entry.fate == "active":
        names.add(entry.name)
    out = set()
    for n in names:
        if len(n) >= 5:
            out.add(n.lower())
            stem = n.rsplit(".", 1)[0]
            if len(stem) >= 8:
                out.add(stem.lower())
    return sorted(out)


def relations(case: Case, st: dict, item: dict) -> list[dict]:
    names = _names_for(case, item)
    out = []
    # other locker items and live files that mention this item
    sources = [("locker", it["id"], it["name"], text_of(item_bytes(it))) for it in st["locker"] if it["id"] != item["id"]]
    locker_names = {it["name"].lower() for it in st["locker"]}
    for f in visible_files(case, st):
        if f.name.lower() not in locker_names and f.name.lower() not in names:
            sources.append(("file", f.id, f.name, text_of(f.content)))
    for kind, sid, sname, stext in sources:
        hits = [l.strip() for l in stext.split("\n") if any(n in l.lower() for n in names)]
        if hits:
            out.append({"direction": "mentions this item", "kind": kind, "id": sid, "name": sname, "lines": hits[:3], "count": len(hits)})
    # names this item mentions
    own = text_of(item_bytes(item)).lower()
    for kind, sid, sname, _ in sources:
        low = sname.lower()
        if len(low) >= 5 and low in own and not any(r["id"] == sid for r in out):
            out.append({"direction": "mentioned by this item", "kind": kind, "id": sid, "name": sname, "lines": [], "count": 1})
    return out


# --------------------------------------------------------------------------
# Observations on the trainee's own work (for the mentor)
# --------------------------------------------------------------------------
def observations(case: Case, st: dict) -> dict:
    obs = {"contradictions": [], "assumptions": [], "correlations": [], "corroboration_gaps": [], "integrity": []}
    by_id = {it["id"]: it for it in st["locker"]}
    for it in st["locker"]:
        dna = analyze(case, st, it)
        a = it.get("assess") or {}
        diffs = [c["text"] for c in dna["timestamps"]["checks"] if c["state"] == "diff"]
        broken = [c["label"] for c in dna["integrity"]["checks"] if c["state"] == "diff"]
        if diffs:
            obs["contradictions"].append(f"{it['name']}: {diffs[0]}.")
        if broken:
            obs["integrity"].append(f"{it['name']}: {', '.join(broken).lower()} check did not pass.")
        if a.get("risk") == "low" and diffs:
            obs["assumptions"].append(f"You rated {it['name']} as low manipulation risk, but its DNA shows: {diffs[0].lower()}.")
        if a.get("risk") == "high" and not diffs and not a.get("reason"):
            obs["assumptions"].append(f"You rated {it['name']} as high manipulation risk without giving a reason, and its dates show no disagreement.")
        if a.get("relevance") in ("central", "supporting") and not a.get("corroborated_by"):
            related = [r["name"] for r in dna["relationships"]]
            obs["corroboration_gaps"].append(
                f"{it['name']} is marked {a['relevance']} but nothing is selected as corroboration"
                + (f" (files that mention it: {', '.join(related[:3])})." if related else "."))
        if broken and a.get("relevance") == "central":
            obs["assumptions"].append(f"{it['name']} is marked central, but it may be incomplete ({', '.join(broken).lower()}).")
        for r in dna["relationships"]:
            if r["direction"] == "mentions this item" and r["kind"] == "locker":
                pair = f"{r['name']} mentions {it['name']}"
                if pair not in obs["correlations"]:
                    obs["correlations"].append(pair + ".")
        for cid in a.get("corroborated_by") or []:
            if cid in by_id and cid == it["id"]:
                obs["assumptions"].append(f"{it['name']} is listed as corroborating itself.")

    # timeline checks on the trainee's own events
    tl = []
    for e in st["timeline"]:
        try:
            tl.append((_dt(e["time"]), e))
        except ValueError:
            continue
    tl.sort(key=lambda x: x[0])
    logon = next((t for t, e in tl if e["type"] == "LOGON"), None)
    logoff = next((t for t, e in reversed(tl) if e["type"] == "LOGOFF"), None)
    for t, e in tl:
        if logon and t < logon and e["type"] not in ("LOGON",) and (logon - t).total_seconds() < 86400:
            obs["contradictions"].append(f"Your event '{e['type']} {e['subject']}' at {e['time']} happens before the logon you recorded.")
        if logoff and t > logoff and e["type"] != "LOGOFF" and (t - logoff).total_seconds() < 86400:
            obs["contradictions"].append(f"Your event '{e['type']} {e['subject']}' at {e['time']} happens after the logoff you recorded.")
    usb_in = next((t for t, e in tl if e["type"] == "USB_CONNECTED"), None)
    for t, e in tl:
        if e["type"] == "FILE_COPIED" and "e:" in (e.get("note", "") + e.get("subject", "")).lower() and (usb_in is None or t < usb_in):
            obs["contradictions"].append(f"Your copy to E: at {e['time']} comes before any USB drive is recorded as connected.")
    seen = {}
    for t, e in tl:
        key = (e["type"], (e.get("subject") or "").lower())
        if key in seen and e["type"] in ("FILE_CREATED", "FILE_DELETED", "LOGON", "LOGOFF"):
            obs["contradictions"].append(f"You have two '{e['type']}' events for '{e['subject']}' ({seen[key]} and {e['time']}).")
        seen[key] = e["time"]
        if e["type"] == "FILE_DELETED":
            later = [x for tx, x in tl if tx > t and (x.get("subject") or "").lower() == (e.get("subject") or "").lower()
                     and x["type"] in ("FILE_MODIFIED", "FILE_COPIED", "FILE_ACCESSED", "CLOUD_UPLOAD")]
            if later:
                obs["contradictions"].append(f"'{e['subject']}' is used ({later[0]['type']}) after you recorded it as deleted.")
    for i in range(len(tl) - 1):
        (t1, e1), (t2, e2) = tl[i], tl[i + 1]
        if e1.get("source") and e2.get("source") and e1["source"] != e2["source"] and (t2 - t1).total_seconds() <= 300:
            obs["correlations"].append(f"'{e1['type']} {e1['subject']}' ({e1['source']}) and '{e2['type']} {e2['subject']}' ({e2['source']}) are {_span((t2 - t1).total_seconds())} apart.")
    for k in obs:
        obs[k] = obs[k][:6]
    return obs


def workspace(case: Case, st: dict) -> str:
    """Plain-text summary of the trainee's own work, for the mentor. Contains only what they found."""
    lines = []
    if st["locker"]:
        lines.append("Items in the student's evidence locker:")
        for it in st["locker"]:
            dna = analyze(case, st, it)
            a = it.get("assess") or {}
            diffs = [c["text"] for c in dna["timestamps"]["checks"] if c["state"] == "diff"]
            broken = [c["label"] for c in dna["integrity"]["checks"] if c["state"] == "diff"]
            corr = [st_it["name"] for st_it in st["locker"] if st_it["id"] in (a.get("corroborated_by") or [])]
            lines.append(
                f"- {it['name']} ({dna['integrity']['type']}; {dna['origin']['method'].lower()})"
                + (f"; date facts: {'; '.join(diffs)}" if diffs else "")
                + (f"; integrity issues: {', '.join(broken)}" if broken else "")
                + (f"; mentioned by: {', '.join(r['name'] for r in dna['relationships'] if r['direction'] == 'mentions this item')}" if dna["relationships"] else "")
                + (f"; student's judgement: risk={a.get('risk', '-')}, relevance={a.get('relevance', '-')}, corroborated by: {', '.join(corr) or 'nothing'}" if a else "; not assessed yet")
                + (f"; reason: {a['reason']}" if a.get("reason") else ""))
    else:
        lines.append("The evidence locker is empty.")
    if st["timeline"]:
        lines.append("The student's timeline (their own events):")
        for e in sorted(st["timeline"], key=lambda e: e["time"])[:30]:
            lines.append(f"- {e['time']} {e['type']} {e['subject']} (from {e.get('source') or '?'})")
    else:
        lines.append("The student's timeline is empty.")
    return "\n".join(lines)
