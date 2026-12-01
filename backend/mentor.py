"""
AI mentor: helps a stuck trainee think, without handing over the solution.

What it can do (the trainee picks a task):
  guide           what to do next, at the chosen depth (nudge / hint / explain the technique)
  correlate       connect items and events in the trainee's own work
  contradictions  point out contradictions in the trainee's own work, as questions
  hypothesis      test a hypothesis: what would support or refute it, what to check next
  corroborate     how an item could be independently confirmed or challenged
  assumptions     challenge the trainee's judgements (risk, relevance, flags, timeline)

How the "no spoilers" guarantee works:
  1. The model never sees the answer key. It gets (a) the trainee's own work, (b) facts the tool
     measured from visible data (Evidence DNA, contradictions in the trainee's timeline), and
     (c) a progress summary saying only what *kind* of thing is still missing.
  2. It is never told whether the trainee's judgements are right, so it cannot confirm or deny them.
  3. It teaches how to decide whether evidence can be trusted; it never rules on a specific item.
  4. Every reply is checked on the server: replies containing hidden answers (unrecovered file names,
     event times the trainee hasn't seen) or verdicts ("this file is genuine") are replaced.
  5. If the Claude API is unavailable, an offline rule-based mentor answers from the same data.
"""
from __future__ import annotations

import os
import re

import evidence
from generator import Case, fmt
from scoring import byte_similarity, max_recoverable, subject_matches

MODEL = os.getenv("SECTORZERO_MENTOR_MODEL", "claude-opus-5")
LEVELS = ("nudge", "hint", "technique")
TASKS = ("guide", "correlate", "contradictions", "hypothesis", "corroborate", "assumptions")

SYSTEM_PROMPT = """You are the AI mentor inside SectorZero, a training simulator for digital-forensics students.
The student investigates an invented incident on a small simulated disk image. Your job is to help them
learn to reach conclusions themselves. You never solve the case for them.

What the student can do in the app:
- Files: lists directory entries. Deleted entries are red and lost their first letter (the file system
  overwrites it on delete). "Recover file" re-reads the file's blocks assuming they were contiguous.
- Disk blocks: 384 blocks of 64 bytes. Free blocks may still hold deleted data. A striped area lies outside
  the partition. The student can search for file signatures (PDF %PDF ... %%EOF, Word/ZIP PK, JPEG FF D8 FF ... FF D9,
  #AUDITLOG, #BROWSERHIST, #EVTLOG event log, HVOL volume header), select blocks in order and rebuild a file,
  and open a hidden volume.
- In some cases the suspect fights back: they may plant fabricated documents that are internally consistent,
  or clear event logs. Teach that self-consistency is not proof: check who or what wrote a file, whether its
  claims agree with independent evidence, and whether older copies of wiped logs survive in free space.
- Evidence locker: every recovered item, with content, raw bytes, metadata and an Evidence DNA profile.
- Evidence DNA: five facts the tool measures (origin, timestamp consistency, metadata, SHA-256 and integrity,
  relationships with other files) and three judgements the student makes (independent corroboration,
  manipulation risk, causal relevance). The student's judgements are graded.
- Timeline: events with a time, a type, a subject and the evidence they came from.

How to judge whether evidence can be trusted (teach this; never apply it for the student):
- Provenance: where did it come from (live file, undeleted, rebuilt from free space, hidden volume)?
- Integrity: is it complete (end marker present, size matches the directory entry, readable)? The SHA-256
  fingerprint shows it has not changed since collection.
- Internal consistency: do file-system dates agree with the dates stored inside the file? Is "accessed" before "created"?
- Corroboration: does an independent source (a different log or file type) record the same thing?
- Signs of interference: do logs show date-changing or wiping tools being run?
- Fit: does it make sense in the order of events, or contradict everything else?

Rules you must follow:
- You do not know the answers. You get the student's own work, facts the tool measured, and a summary of what
  kinds of things are still missing. Never guess or invent file names, block numbers, times or events that are
  not in the student's own work.
- Never say whether a specific file, log, date or item is trustworthy, reliable, genuine, authentic, faked,
  tampered, planted or relevant, and never confirm or deny the student's conclusions or ratings. That decision
  is theirs and it is graded. Instead, say which checks would settle it and ask what those checks show.
- Prefer questions over statements. Point out contradictions and connections in the student's own work as questions.
- For a hypothesis: list what evidence would support it and what would refute it, note which of those already
  appear in the student's work, and suggest what to check next. Do not say whether it is true.
- If they ask for the answer, say kindly that you can't, then help them take the next step.
- Plain, friendly English for a student. At most 140 words. No headings. Short bullet points are fine.
"""

TASK_INSTRUCTIONS = {
    "guide": "Task: suggest the next useful step. Help level requested: {level} (nudge = one or two guiding questions only; "
             "hint = which screen or tool and what to look for, in general terms; technique = explain the method with a made-up example).",
    "correlate": "Task: help the student find connections in their own work. Use the correlations listed and the relationships "
                 "between their items. Ask what links each pair and what that would mean for the incident.",
    "contradictions": "Task: point out contradictions in the student's own work, using the listed contradictions and integrity "
                      "issues. Phrase each as a question. Do not say which side is right.",
    "hypothesis": "Task: the student is testing this hypothesis: \"{question}\". List evidence that would support it and evidence "
                  "that would refute it, say which of those are already in their work, and what to check next. Don't say whether it is true.",
    "corroborate": "Task: the student asks how to corroborate the item \"{item}\". Explain which independent sources could confirm "
                   "or challenge it, whether any of their items or files already relate to it (see its relationships), and what "
                   "each check would show. Don't say whether the item is trustworthy.",
    "assumptions": "Task: challenge the student's own judgements (manipulation risk, relevance, corroboration, flags, timeline) with "
                   "questions, using the listed assumption issues and corroboration gaps. Ask what supports each judgement and what "
                   "else could explain the facts.",
}


# --------------------------------------------------------------------------
# Progress summary (derived from ground truth, but contains no answers)
# --------------------------------------------------------------------------
def _kind(f) -> str:
    if f.volume == 2:
        return "a file stored on a hidden volume outside the normal partition"
    if f.fate == "orphan":
        return "a deleted file whose directory entry was wiped (only findable by signature search)"
    if f.layout == "fragmented":
        return "a deleted file that was fragmented (plain undelete only gets part of it)"
    if f.layout == "overwritten":
        return "a deleted file that was partly overwritten (only part can be recovered)"
    return "a deleted file that still has its directory entry"


EVENT_FAMILY = {
    "LOGON": "logon / logoff", "LOGOFF": "logon / logoff",
    "USB_CONNECTED": "USB device activity", "USB_DISCONNECTED": "USB device activity",
    "WEB_SEARCH": "web browsing", "WEB_VISIT": "web browsing", "CLOUD_UPLOAD": "network uploads",
    "FILE_COPIED": "file copies and deletions", "FILE_DELETED": "file copies and deletions",
    "FILE_CREATED": "file creation and edits", "FILE_MODIFIED": "file creation and edits",
    "FILE_ACCESSED": "file creation and edits",
    "PROGRAM_RUN": "programs that were run", "TIMESTAMP_ALTERED": "anti-forensic tampering",
    "LOG_CLEARED": "anti-forensic tampering",
}


def progress(case: Case, st: dict, locker_bytes: dict[str, bytes]) -> dict:
    targets = [f for f in case.files if f.relevant and (f.fate in ("deleted", "orphan") or f.volume == 2)]
    missing, partial = [], []
    for f in targets:
        best = max((byte_similarity(f.content, b) for b in locker_bytes.values()), default=0.0)
        ratio = best / max_recoverable(f)
        if ratio >= 0.9:
            continue
        (partial if ratio >= 0.3 else missing).append(_kind(f))

    matched_families, found = set(), 0
    for ev in case.events:
        for te in st["timeline"]:
            if te["type"] == ev.type and subject_matches(te.get("subject", ""), ev):
                found += 1
                matched_families.add(EVENT_FAMILY[ev.type])
                break
    all_families = {EVENT_FAMILY[e.type] for e in case.events}
    searches = [a["detail"].split(" -> ")[0] for a in st["actions"] if a["action"] == "SEARCH"][-6:]
    flagged = [k for k, v in st["flags"].items() if v.get("tampered")]

    return {
        "target_files_total": len(targets),
        "not_recovered_yet": missing,
        "only_partly_recovered": partial,
        # activity only: what the student has done, never whether it was right
        "names_restored": len(st["restored"]),
        "files_flagged": len(flagged),
        "items_assessed": sum(1 for it in st["locker"] if it.get("assess")),
        "hidden_volume_opened": st["mounted"],
        "timeline_events_found": f"{found} of {len(case.events)}",
        "timeline_event_families_missing": sorted(all_families - matched_families),
        "recent_signature_searches": searches,
        # offline mentor topic choice only; never shown to the model or the student
        "_dates_unchecked": bool({f.id for f in case.files if f.tampered} - set(flagged)),
    }


def _summary_text(p: dict, view: str) -> str:
    lines = [f"The student is on the '{view}' screen.", f"Files to recover in this case: {p['target_files_total']}."]
    if p["not_recovered_yet"]:
        lines.append("Not recovered yet: " + "; ".join(p["not_recovered_yet"]) + ".")
    if p["only_partly_recovered"]:
        lines.append("Only partly recovered: " + "; ".join(p["only_partly_recovered"]) + ".")
    lines += [
        f"Deleted files the student has recovered and named: {p['names_restored']}.",
        f"Files the student has flagged as having faked dates: {p['files_flagged']}. Items given an Evidence DNA assessment: {p['items_assessed']}.",
        "(You are not told whether any of the student's names, flags or assessments are correct.)",
        f"Hidden volume opened: {'yes' if p['hidden_volume_opened'] else 'no'}.",
        f"Timeline events found: {p['timeline_events_found']}. Kinds of events still missing: {', '.join(p['timeline_event_families_missing']) or 'none'}.",
        f"Recent signature searches: {', '.join(p['recent_signature_searches']) or 'none'}.",
    ]
    return "\n".join(lines)


def _observations_text(obs: dict) -> str:
    labels = {"contradictions": "Contradictions in the student's work", "integrity": "Integrity issues in their items",
              "assumptions": "Judgements that may be unsupported", "corroboration_gaps": "Corroboration gaps",
              "correlations": "Possible connections"}
    out = []
    for k, label in labels.items():
        if obs[k]:
            out.append(label + ":\n" + "\n".join("- " + x for x in obs[k]))
    return "\n".join(out) or "No contradictions or connections detected in the student's work yet."


# --------------------------------------------------------------------------
# Spoiler and verdict guard
# --------------------------------------------------------------------------
def _seen_text(case: Case, st: dict, locker_bytes: dict[str, bytes]) -> str:
    """What the student has actually collected: their locker items and their own timeline."""
    parts = [evidence.text_of(b) for b in locker_bytes.values()]
    parts += [f"{e['time']} {e['subject']} {e.get('note', '')}" for e in st["timeline"]]
    parts += [it["name"] for it in st["locker"]]
    return "\n".join(parts).lower()


def _secrets(case: Case, st: dict, locker_bytes: dict[str, bytes]) -> list[str]:
    """Answers the student has not found yet: names of hidden/deleted files and event times not seen."""
    seen = _seen_text(case, st, locker_bytes)
    out = []
    for f in case.files:
        if (f.relevant and f.fate != "active") or f.volume == 2:
            name = f.name.lower()
            if name not in seen:
                out.append(name)
    for ev in case.events:
        t = fmt(ev.time)[11:19]
        if t not in seen:
            out.append(t)
    for f in case.files:
        if f.tampered:
            t = fmt(f.tampered["true"])
            if t.lower() not in seen:
                out.append(t[:16])
    return [s for s in out if len(s) >= 5]


_VERDICT = re.compile(
    # "<something> is / was / has been / looks (not) genuine|faked|tampered|trustworthy ..."
    r"\b(is|are|was|were|has been|have been|looks|look|seems|seem|appears|appear)\s+(to be\s+|to have been\s+)?"
    r"(definitely\s+|probably\s+|clearly\s+|likely\s+|almost certainly\s+)?(not\s+)?"
    r"(trustworthy|untrustworthy|reliable|unreliable|genuine|authentic|legit|legitimate|fake|faked|forged|tampered|planted|credible|doctored)\b"
    r"|\b(that's|it's|this's)\s+(not\s+)?(fake|faked|genuine|tampered|trustworthy|real|authentic|planted)\b"
    r"|\byou\s+(can|can't|cannot|should|shouldn't|should not)\s+(safely\s+)?(trust|rely on|believe)\s+(it|this|that|the)\b"
    r"|\byour\s+(flag|guess|answer|conclusion|rating|assessment|hypothesis)s?\s+(is|are)\s+(right|correct|wrong|incorrect|true|false|spot on)\b",
    re.IGNORECASE,
)
# teaching language ("check whether it was tampered with") is fine; only flat statements are verdicts
_HEDGE = re.compile(r"\b(whether|if|decide|deciding|judge|judging|tell whether|ask yourself|could|might|may)\b[^.!?\n]{0,40}$", re.IGNORECASE)


def gives_verdict(reply: str) -> bool:
    """True if the reply rules on a specific item or conclusion instead of teaching how to check it."""
    for m in _VERDICT.finditer(reply):
        if not _HEDGE.search(reply[max(0, m.start() - 60):m.start()]):
            return True
    return False


def leaks(reply: str, secrets: list[str]) -> bool:
    low = reply.lower()
    return any(s in low for s in secrets)


# --------------------------------------------------------------------------
# Offline mentor (rule-based)
# --------------------------------------------------------------------------
TECHNIQUES = {
    "undelete": "When a file is deleted, the file table keeps its entry but wipes the first letter of the name, and the data stays on the disk. "
                "Example: '?eport.txt' was probably 'report.txt'. Restore the letter and recover it. The data comes back as long as nothing overwrote it.",
    "fragment": "Example: a report.txt should read 'The meeting is on Friday'. Undelete gives 'The meeting is o' followed by random words. "
                "The rest of the file is somewhere else on the disk. Search for a phrase you expect next (say 'Friday'), note that block, "
                "then rebuild the file from the first blocks followed by that block.",
    "signature": "Every file type starts with fixed bytes. A PDF starts with %PDF and ends with %%EOF. If a file's name entry is gone, "
                 "search the raw disk for its start marker, select that block and the blocks after it up to the end marker, and rebuild the file.",
    "timestomp": "Example: notes.docx says it was created in 2019, but inside the file core.xml says 2024. Tools can rewrite file-system dates, "
                 "but they often forget the dates stored inside the document. A disagreement like that is a red flag. Then look for a second source, "
                 "such as a log entry showing a date-changing program, before deciding which date is real.",
    "hidden": "A disk can have space outside every partition. Nothing lists files there, so check whether the partition ends before the disk does, "
              "then look for a volume header in that area and open it.",
    "timeline": "Build a timeline by lining up every source by time: logons, USB logs, proxy logs, audit logs, browser history and document dates. "
                "Each event needs a time, what happened, and which file or device it involved.",
    "trust": "To decide whether you can trust a piece of evidence, run its Evidence DNA checks: 1) Origin: live file, undelete, or rebuilt from free space? "
             "2) Integrity: complete, with its end marker and the right size? 3) Timestamps: do outside and inside dates agree? 4) Corroboration: "
             "does an independent source record the same thing? 5) Interference: do logs show date-changing tools? Example: a photo whose EXIF date "
             "matches a USB log entry is stronger than a photo with no other support.",
}

NUDGES = {
    "undelete": ("Have you looked through the file list for anything that was deleted?",
                 "Open Files and look for red entries: those are deleted files with the first letter missing. Work out the letter, recover them, then check the result in the Evidence locker."),
    "fragment": ("When a recovered file turns into nonsense halfway through, where do you think the rest of it went?",
                 "Open the half-recovered file and note the last readable words. In Disk blocks, search for text that should come next, then rebuild the file from both parts in order."),
    "signature": ("If a deleted file has no entry in the file list, what else about the file could you search for on the disk?",
                  "Go to Disk blocks and try the signature buttons. Each red corner marks where a file type starts. Select from there to the end marker and rebuild."),
    "timestomp": ("Is there a file whose dates look strange next to the day of the incident?",
                  "Copy suspicious files to the Evidence locker and open their Evidence DNA. The timestamp strand compares file-system dates with dates stored inside the file. Then look for a log that supports one date or the other."),
    "hidden": ("Does the partition cover the whole disk? What might be in the part it doesn't cover?",
               "In Disk blocks, look at the striped area after the partition. Search for a volume header there, view that block, then open it as a hidden volume."),
    "timeline": ("Which of your sources record times: logs, documents, browser history? Have you read all of them?",
                 "Open each log and use the + buttons next to lines. Kinds of events you haven't covered yet: {missing}."),
    "trust": ("Before you decide: where did this item come from, and does any other source you've found say the same thing?",
              "I can't tell you whether a specific item can be trusted, because that's your call and it's graded. Open its Evidence DNA and work through "
              "the facts: origin, completeness, whether outside and inside dates agree, and which other files mention it. The more checks it passes, "
              "and the more independent sources back it up, the more weight it can carry."),
}


def _pick_topic(p: dict, q: str) -> str:
    for key, words in (("trust", ("trust", "reliable", "genuine", "authentic", "believe", "legit", "planted", "is this real", "credible")),
                       ("undelete", ("start", "begin", "first", "red file", "recover")),
                       ("fragment", ("garbage", "garbled", "corrupt", "half", "broken", "fragment")),
                       ("signature", ("no name", "carve", "signature", "wiped", "missing file", "find file")),
                       ("timestomp", ("date", "time", "fake", "tamper", "stomp")),
                       ("hidden", ("hidden", "volume", "partition", "striped")),
                       ("timeline", ("timeline", "event", "order"))):
        if any(w in q for w in words):
            if key == "undelete" and not any("still has its directory entry" in g for g in p["not_recovered_yet"]):
                break
            return key
    if p["not_recovered_yet"]:
        easy = [g for g in p["not_recovered_yet"] if "still has its directory entry" in g]
        gap = easy[0] if easy else p["not_recovered_yet"][0]
        return "hidden" if "hidden volume" in gap else "signature" if "wiped" in gap else "fragment" if "fragmented" in gap else "undelete"
    if p["only_partly_recovered"]:
        return "fragment"
    if p["_dates_unchecked"] and not p["files_flagged"]:
        return "timestomp"
    return "timeline"


def _as_questions(items: list[str], lead: str, empty: str) -> str:
    if not items:
        return empty
    return lead + "\n" + "\n".join(f"- {x} What explains that?" if not x.endswith("?") else f"- {x}" for x in items[:4])


def offline_reply(case: Case, st: dict, p: dict, obs: dict, task: str, level: str, question: str, item: dict | None) -> str:
    q = question.lower()
    if task == "contradictions":
        return _as_questions(obs["contradictions"] + obs["integrity"],
                             "Here is what doesn't fit in your work so far:",
                             "I can't see any contradictions in your work yet. Try adding more timeline events from different logs, "
                             "then compare the order they imply.")
    if task == "correlate":
        return _as_questions(obs["correlations"], "Some things in your work may be connected:",
                             "Nothing in your work links up yet. Open an item's Evidence DNA and look at its relationships strand: "
                             "which other files mention it? Events a few minutes apart in different logs are often connected.")
    if task == "assumptions":
        return _as_questions(obs["assumptions"] + obs["corroboration_gaps"], "A few of your judgements could use more support:",
                             "Your judgements look supported so far, or you haven't made any yet. For each item you rate, ask yourself: "
                             "what fact supports this, and what else could explain it?")
    if task == "corroborate" and item is not None:
        dna = evidence.analyze(case, st, item)
        rel = [r["name"] for r in dna["relationships"]]
        kind = dna["integrity"]["type"]
        ideas = {
            "Word document": "an audit-log line that opens, copies or deletes it, a USB or proxy log that moves it, and the dates stored inside it",
            "PDF document": "a proxy or audit log that mentions the file name, and its /CreationDate compared with other events",
            "Photo (JPEG)": "the EXIF date compared with logons and device logs, and whether any log mentions the file",
        }.get(kind, "a different kind of source (another log, a document date, a device log) recording the same event at about the same time")
        return (f"To corroborate {item['name']}, look for an independent source: {ideas}. "
                + (f"Files that mention it already: {', '.join(rel[:4])}. Do they record the same thing, independently?" if rel
                   else "Nothing you can see mentions it yet. Which log would have recorded it if it really happened?"))
    if task == "hypothesis":
        words = [w for w in re.findall(r"[a-z0-9_.]{4,}", q) if w not in {"that", "then", "with", "from", "they", "this", "were", "before", "after"}]
        seen = [it["name"] for it in st["locker"] if any(w in evidence.text_of(evidence.item_bytes(it)).lower() for w in words)]
        return ("Test it both ways. What would you expect to find if it's true, such as log lines, dates, or a device connected at the right moment? "
                "And what would prove it wrong, such as events in the wrong order or a date that doesn't fit? "
                + (f"Items in your locker that touch on it: {', '.join(seen[:4])}. Do they support it, or contradict it? " if seen
                   else "None of your items mention those details yet. Which source would record them? ")
                + "Check the order of events in your timeline against it.")

    topic = _pick_topic(p, q)
    if level == "technique":
        return TECHNIQUES[topic]
    nudge, hint = NUDGES[topic]
    reply = nudge if level == "nudge" else hint.format(missing=", ".join(p["timeline_event_families_missing"]) or "none")
    if any(w in q for w in ("answer", "solution", "tell me", "just give", "which files", "what happened")):
        reply = "I can't give you the answer, since finding it is the exercise. Here's a pointer instead: " + reply
    return reply


# --------------------------------------------------------------------------
# Claude
# --------------------------------------------------------------------------
_client = None
_client_error: str | None = None


def _get_client():
    """Create the Anthropic client once. Returns None when the SDK is unavailable."""
    global _client, _client_error
    if _client is not None or _client_error is not None:
        return _client
    if os.getenv("SECTORZERO_MENTOR_OFFLINE"):
        _client_error = "offline mode forced by SECTORZERO_MENTOR_OFFLINE"
        return None
    try:
        import anthropic
        _client = anthropic.Anthropic(timeout=45.0, max_retries=1)
    except Exception as e:  # SDK missing or blocked by OS policy
        _client_error = f"{type(e).__name__}: {e}"
        _client = None
    return _client


def _has_credentials(client) -> bool:
    return bool(getattr(client, "api_key", None) or getattr(client, "auth_token", None))


def status() -> dict:
    client = _get_client()
    if client is not None and not _has_credentials(client):
        return {"ai": False, "model": None, "reason": "No Anthropic API key set (ANTHROPIC_API_KEY)"}
    return {"ai": client is not None, "model": MODEL if client else None,
            "reason": None if client else _client_error}


def ask(case: Case, st: dict, locker_bytes: dict[str, bytes], question: str, level: str, view: str,
        task: str = "guide", item_id: str | None = None) -> dict:
    global _client, _client_error
    level = level if level in LEVELS else "hint"
    task = task if task in TASKS else "guide"
    item = next((i for i in st["locker"] if i["id"] == item_id), None)
    p = progress(case, st, locker_bytes)
    obs = evidence.observations(case, st)
    secrets = _secrets(case, st, locker_bytes)
    history = st.setdefault("mentor", [])
    label = question or {"correlate": "Find connections in my evidence", "contradictions": "Spot contradictions in my work",
                         "assumptions": "Challenge my assumptions",
                         "corroborate": f"How can I corroborate {item['name'] if item else 'this item'}?"}.get(task, "")

    client = _get_client()
    source, reply = "offline", None
    if client is not None and _has_credentials(client):
        import anthropic
        messages = []
        for turn in history[-8:]:
            messages.append({"role": "user", "content": turn["q"]})
            messages.append({"role": "assistant", "content": turn["a"]})
        task_text = TASK_INSTRUCTIONS[task].format(level=level, question=question, item=item["name"] if item else "")
        messages.append({"role": "user", "content": (
            f"<progress>\n{_summary_text(p, view)}\n</progress>\n"
            f"<student_work>\n{evidence.workspace(case, st)}\n</student_work>\n"
            f"<observations>\n{_observations_text(obs)}\n</observations>\n"
            f"{task_text}\n\nStudent's message: {label}")})
        try:
            response = client.beta.messages.create(
                model=MODEL,
                max_tokens=4000,
                system=SYSTEM_PROMPT,
                output_config={"effort": "low"},
                betas=["server-side-fallback-2026-06-01"],
                fallbacks=[{"model": "claude-opus-4-8"}],
                messages=messages,
            )
            if response.stop_reason != "refusal":
                text = "".join(b.text for b in response.content if b.type == "text").strip()
                if text:
                    reply, source = text, "claude"
        except anthropic.AuthenticationError:
            _client, _client_error = None, "Anthropic API key missing or invalid"
        except (anthropic.RateLimitError, anthropic.APIStatusError, anthropic.APIConnectionError):
            pass  # fall back to the offline mentor for this question

    if reply is None:
        reply = offline_reply(case, st, p, obs, task, level, question, item)
    if leaks(reply, secrets) or gives_verdict(reply):
        reply = offline_reply(case, st, p, obs, task, level, question, item)
        if leaks(reply, secrets) or gives_verdict(reply):
            reply = NUDGES["trust"][1]
        source += "+guarded"

    history.append({"q": label[:500], "a": reply, "level": level, "task": task, "source": source})
    return {"reply": reply, "source": source, "level": level, "task": task}
