"""
SectorZero scoring engine: grades a trainee submission against the case's ground truth.

Metrics (weights):
  File Recovery        35%  how much of each deleted / hidden file was restored byte-for-byte
  Metadata Precision   20%  restored file names, tampered-timestamp detection, corrected times
  Timeline Accuracy    35%  events found, correct order, correct times
  False-Positive Rate  10%  evidence and timeline entries that are not part of the incident
Hints cost 3 points each.
"""
from __future__ import annotations

import re
from datetime import datetime

from generator import CLUSTER_SIZE, TS, Case, FileRec, fmt

HINT_PENALTY = 3
WEIGHTS = {"recovery": 0.35, "metadata": 0.20, "timeline": 0.35, "false_positive": 0.10}


def parse_time(s: str | None) -> datetime | None:
    if not s:
        return None
    s = s.strip().replace("T", " ")
    for f in (TS, "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s[:19] if f == TS else s[:16], f)
        except ValueError:
            continue
    return None


def byte_similarity(orig: bytes, got: bytes) -> float:
    """Share of the original recovered, counted per cluster: a cluster only counts if it
    matches exactly at the right position, so shared file headers don't earn credit."""
    if not orig:
        return 0.0
    matched = 0
    for i in range(0, len(orig), CLUSTER_SIZE):
        a, b = orig[i:i + CLUSTER_SIZE], got[i:i + CLUSTER_SIZE]
        last = i + CLUSTER_SIZE >= len(orig)
        if a == b or (last and b.startswith(a) and not b[len(a):].strip(b"\x00")):
            matched += len(a)
    return matched / len(orig)


def max_recoverable(f: FileRec) -> float:
    if not f.clusters:
        return 1.0
    total = 0
    for i in f.recoverable:
        total += len(f.content[i * CLUSTER_SIZE:(i + 1) * CLUSTER_SIZE])
    return max(total / f.size, 0.01)


def describe_fate(f: FileRec) -> str:
    if f.volume == 2:
        return "Stored on a hidden volume outside the partition"
    base = {"deleted": "Deleted (directory entry kept)", "orphan": "Deleted (directory entry wiped)"}.get(f.fate, "Active")
    extra = {"fragmented": ", fragmented", "overwritten": ", partly overwritten"}.get(f.layout, "")
    return base + extra


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").lower().strip().strip('"'))


def _tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if len(t) > 2}


def subject_matches(subject: str, ev) -> bool:
    if ev.type in ("LOGON", "LOGOFF"):
        return True
    s = _norm(subject)
    if not s:
        return False
    for a in ev.aliases:
        if a in s or (len(s) >= 4 and s in a):
            return True
    # fall back to word overlap with the primary subject (e.g. search phrases typed differently)
    want = _tokens(ev.aliases[0])
    return bool(want) and len(want & _tokens(s)) * 2 >= len(want)


def longest_increasing(seq: list[int]) -> int:
    import bisect
    tails: list[int] = []
    for v in seq:
        i = bisect.bisect_left(tails, v)
        if i == len(tails):
            tails.append(v)
        else:
            tails[i] = v
    return len(tails)


def score(case: Case, st: dict, locker_bytes: dict[str, bytes]) -> dict:
    # ---------------- File recovery ----------------
    targets = [f for f in case.files if f.relevant and (f.fate in ("deleted", "orphan") or f.volume == 2)]
    relevant_all = [f for f in case.files if f.relevant]
    rec_rows, rec_scores = [], []
    for f in targets:
        mx = max_recoverable(f)
        best, best_item = 0.0, None
        for item in st["locker"]:
            sim = byte_similarity(f.content, locker_bytes[item["id"]])
            if sim > best:
                best, best_item = sim, item
        s = min(1.0, best / mx)
        rec_scores.append(s)
        rec_rows.append({
            "name": f.name, "path": f.path, "fate": describe_fate(f),
            "max_recoverable": round(mx * 100), "score": round(s * 100),
            "matched_item": best_item["name"] if best_item and s >= 0.5 else None,
        })
    recovery = 100 * sum(rec_scores) / len(rec_scores) if rec_scores else 0

    # ---------------- Metadata precision ----------------
    name_targets = [f for f in targets if f.fate == "deleted" and f.volume == 1]
    restored = st["restored"]
    name_rows = []
    for f in name_targets:
        got = restored.get(f.id)
        name_rows.append({"shown": "?" + f.name[1:], "truth": f.name, "yours": got,
                          "correct": bool(got) and got.strip().lower() == f.name.lower()})
    name_score = sum(r["correct"] for r in name_rows) / len(name_rows) if name_rows else 1.0

    truth_t = {f.id for f in case.files if f.tampered}
    flagged = {fid for fid, v in st["flags"].items() if v.get("tampered")}
    tp = truth_t & flagged
    prec = len(tp) / len(flagged) if flagged else 0.0
    recl = len(tp) / len(truth_t) if truth_t else 1.0
    f1 = 2 * prec * recl / (prec + recl) if prec + recl else 0.0
    tamper_rows, corr_scores = [], []
    for f in case.files:
        if f.id in truth_t or f.id in flagged:
            corrected = st["flags"].get(f.id, {}).get("corrected")
            c = 0.0
            if f.tampered and f.id in flagged:
                ct = parse_time(corrected)
                if ct:
                    dt = abs((ct - f.tampered["true"]).total_seconds())
                    c = 1.0 if dt <= 120 else 0.5 if dt <= 600 else 0.0
            if f.tampered:
                corr_scores.append(c)
            tamper_rows.append({
                "name": f.name, "tampered": bool(f.tampered), "flagged": f.id in flagged,
                "kind": "planted evidence" if f.planted else "dates faked" if f.tampered else None,
                "fs_time": fmt(f.created), "true_time": fmt(f.tampered["true"]) if f.tampered else None,
                "your_time": corrected, "time_credit": round(c * 100),
            })
    corr = sum(corr_scores) / len(corr_scores) if corr_scores else 1.0
    metadata = 100 * (0.4 * name_score + 0.4 * f1 + 0.2 * corr)

    # ---------------- Timeline ----------------
    truth = case.events
    mine = st["timeline"]
    pairs = []
    for i, ev in enumerate(truth):
        for j, te in enumerate(mine):
            if te["type"] != ev.type or not subject_matches(te.get("subject", ""), ev):
                continue
            t = parse_time(te.get("time"))
            cost = abs((t - ev.time).total_seconds()) if t else 10 ** 9
            pairs.append((cost, i, j))
    pairs.sort()
    used_i, used_j, match = set(), set(), {}
    for cost, i, j in pairs:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        match[i] = (j, cost)
    n = len(truth)
    recall_t = len(match) / n if n else 0
    time_credit = []
    for i in range(n):
        if i not in match:
            time_credit.append(0.0)
            continue
        cost = match[i][1]
        time_credit.append(1.0 if cost <= 120 else 0.5 if cost <= 600 else 0.25)

    def trainee_key(j):
        t = parse_time(mine[j].get("time"))
        return (t or datetime.max, j)

    ordered = sorted(match.items(), key=lambda kv: trainee_key(kv[1][0]))
    order_ratio = longest_increasing([i for i, _ in ordered]) / n if n else 0
    timeline = 100 * (0.5 * recall_t + 0.25 * order_ratio + 0.25 * (sum(time_credit) / n if n else 0))
    tl_rows = []
    for i, ev in enumerate(truth):
        row = {"time": fmt(ev.time), "type": ev.type, "subject": ev.subject, "source": ev.source,
               "description": ev.description, "found": i in match}
        if i in match:
            te = mine[match[i][0]]
            row["your_time"] = te.get("time")
            row["delta_s"] = None if match[i][1] >= 10 ** 9 else int(match[i][1])
        tl_rows.append(row)
    extra_events = [mine[j] for j in range(len(mine)) if j not in used_j]

    # ---------------- False positives ----------------
    marked = [it for it in st["locker"] if it.get("relevant")]
    fp_items = []
    for it in marked:
        data = locker_bytes[it["id"]]
        ok = any(byte_similarity(f.content, data) >= 0.5 * max_recoverable(f) for f in relevant_all)
        if not ok:
            fp_items.append(it["name"])
    denom = len(marked) + len(mine)
    fp_count = len(fp_items) + len(extra_events)
    fp_rate = fp_count / denom if denom else 0.0
    fp_score = 100 * (1 - fp_rate) if denom else 0.0

    # ---------------- Evidence DNA judgements (shown on the report) ----------------
    dna_rows = []
    for it in st["locker"]:
        a = it.get("assess")
        if not a:
            continue
        data = locker_bytes[it["id"]]
        part_of_incident = any(byte_similarity(f.content, data) >= 0.5 * max_recoverable(f) for f in relevant_all)
        manipulated = any(f.tampered and byte_similarity(f.content, data) >= 0.5 for f in case.files)
        dna_rows.append({
            "name": it["name"], "risk": a.get("risk"), "relevance": a.get("relevance"),
            "corroborated": len(a.get("corroborated_by") or []),
            "truth_relevant": part_of_incident, "truth_manipulated": manipulated,
            "risk_ok": None if not a.get("risk") else (a["risk"] == "high") == manipulated or a["risk"] == "medium",
            "relevance_ok": None if not a.get("relevance") else (a["relevance"] != "unrelated") == part_of_incident,
        })

    raw = (WEIGHTS["recovery"] * recovery + WEIGHTS["metadata"] * metadata
           + WEIGHTS["timeline"] * timeline + WEIGHTS["false_positive"] * fp_score)
    penalty = HINT_PENALTY * st["hints_used"]
    total = max(0.0, raw - penalty)
    grade = "A" if total >= 85 else "B" if total >= 70 else "C" if total >= 55 else "D" if total >= 40 else "F"

    return {
        "total": round(total, 1), "grade": grade, "raw": round(raw, 1), "hint_penalty": penalty,
        "metrics": {
            "recovery": round(recovery, 1), "metadata": round(metadata, 1),
            "timeline": round(timeline, 1), "false_positive": round(fp_score, 1),
            "fp_rate": round(fp_rate * 100, 1),
        },
        "weights": WEIGHTS,
        "details": {
            "files": rec_rows,
            "names": name_rows,
            "tamper": tamper_rows,
            "tamper_f1": round(f1 * 100),
            "timeline": tl_rows,
            "timeline_recall": round(recall_t * 100),
            "timeline_order": round(order_ratio * 100),
            "extra_events": extra_events,
            "fp_items": fp_items,
            "dna": dna_rows,
        },
    }
