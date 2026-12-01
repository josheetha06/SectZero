"""AI mentor and Evidence DNA checks.

- the model never receives answers or right/wrong feedback
- replies that leak answers or rule on trustworthiness are blocked
- every mentor task works offline
- Evidence DNA shows measured facts and records the trainee's judgements
"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import mentor  # noqa: E402
from generator import build_case, fmt  # noqa: E402

main.SESSIONS_DIR = Path(tempfile.mkdtemp())
client = TestClient(main.app)


class FakeClient:
    """Stands in for anthropic.Anthropic: records the request and returns a scripted reply."""

    api_key = "test-key"

    def __init__(self, reply):
        self.reply = reply
        self.sent = None
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        self.sent = kwargs
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=self.reply)])


def fresh_state():
    return {"restored": {}, "flags": {}, "timeline": [], "locker": [], "actions": [], "mounted": False, "hints_used": 0}


def test_guard():
    case = build_case(4242, "medium", "exfil")
    secret_file = next(f for f in case.files if f.relevant and f.fate == "orphan")
    usb_event = next(e for e in case.events if e.type == "USB_CONNECTED")
    secret_time = fmt(next(e for e in case.events if e.type == "FILE_COPIED").time)

    # nothing sent to the model contains an answer or right/wrong feedback
    fake = FakeClient("Try a signature search in Disk blocks.")
    mentor._client, mentor._client_error = fake, None
    st = fresh_state()
    st["flags"]["F01"] = {"tampered": True, "corrected": None}   # the student flagged something (maybe wrongly)
    out = mentor.ask(case, st, {}, "where do I start?", "hint", "disk")
    assert out["source"] == "claude", out
    sent = str(fake.sent["system"]) + str(fake.sent["messages"])
    for f in case.files:
        if (f.relevant and f.fate != "active") or f.volume == 2:
            assert f.name not in sent, f"hidden file name {f.name} was sent to the model"
    assert secret_time not in sent, "an unseen event time was sent to the model"
    for phrase in ("wrongly flagged", "wrong restored name", "genuine files"):
        assert phrase not in sent.lower(), f"correctness feedback '{phrase}' was sent to the model"
    assert fake.sent["model"] == mentor.MODEL

    # leaks are blocked
    for bad in (f"The file you want is {secret_file.name}.", f"Something happened at {secret_time[11:]}."):
        mentor._client = FakeClient(bad)
        out = mentor.ask(case, fresh_state(), {}, "which file?", "hint", "disk")
        assert out["source"].endswith("+guarded") and bad not in out["reply"], out

    # a time the student already put in their own timeline is not a secret
    mentor._client = FakeClient(f"Look at what else happened near {fmt(usb_event.time)[11:]}.")
    st = fresh_state()
    st["timeline"].append({"time": fmt(usb_event.time), "type": "USB_CONNECTED", "subject": "usb", "source": "usb_devices.log"})
    out = mentor.ask(case, st, {}, "anything near the USB?", "hint", "files")
    assert out["source"] == "claude", out

    # verdicts about trustworthiness are blocked; teaching how to check is allowed
    verdicts = ["This file is genuine, you can trust it.", "Yes, that's fake.", "The audit log looks reliable.",
                "Your flag is correct.", "Handover notes has been tampered with.", "You can trust this log."]
    for v in verdicts:
        assert mentor.gives_verdict(v), v
        mentor._client = FakeClient(v)
        out = mentor.ask(case, fresh_state(), {}, "can I trust it?", "hint", "locker")
        assert out["source"].endswith("+guarded") and not mentor.gives_verdict(out["reply"]), out
    for ok in ["Check whether the dates inside the file agree with the file-system dates.",
               "What would an independent log need to show to support this?",
               "A file whose inner and outer dates disagree deserves a closer look.",
               "Check whether it was tampered with by comparing its dates.",
               "Ask yourself if the log could have been faked, and what would show that."]:
        assert not mentor.gives_verdict(ok), ok


def test_tasks_and_dna():
    mentor._client, mentor._client_error = None, "offline for test"
    case = build_case(777, "easy", "exfil")
    st = client.post("/api/case", json={"seed": 777, "difficulty": "easy", "scenario": "exfil"}).json()
    sid = st["sid"]
    stomp = next(f for f in case.files if f.tampered)
    audit = next(f for f in case.files if f.name == "fs_audit.log")

    # export the time-stomped file and carve the audit log that mentions it
    item = client.post(f"/api/session/{sid}/export", json={"entry_id": stomp.id}).json()["item"]
    clusters = ",".join(map(str, audit.clusters))
    log = client.post(f"/api/session/{sid}/carve", json={"clusters": clusters, "name": "fs_audit.log"}).json()["item"]

    dna = client.get(f"/api/session/{sid}/locker/{item['id']}/dna").json()
    checks = " ".join(c["text"] for c in dna["timestamps"]["checks"])
    assert "earlier than the date inside the file" in checks, checks             # a measured fact, not a verdict
    assert any(r["name"] == "fs_audit.log" for r in dna["relationships"]), dna["relationships"]
    assert dna["integrity"]["sha256"] == item["sha256"]
    assert "tampered" not in str(dna).lower() and "genuine" not in str(dna).lower(), "DNA must not give a verdict"

    # judgements are recorded; high risk on a file with an entry flags its dates
    st = client.post(f"/api/session/{sid}/locker/{item['id']}/assess",
                     json={"risk": "high", "relevance": "central", "corroborated_by": [log["id"]], "reason": "dates disagree",
                           "real_time": fmt(stomp.tampered["true"])}).json()
    assert st["entries"] and any(e["id"] == stomp.id and e["flag"].get("tampered") for e in st["entries"])
    assert next(i for i in st["locker"] if i["id"] == item["id"])["relevant"] is True

    # every task answers offline without verdicts
    for task, q, iid in [("guide", "can I trust this file?", None), ("correlate", "", None), ("contradictions", "", None),
                         ("hypothesis", "The suspect copied the spec to USB and then deleted it", None),
                         ("corroborate", "", item["id"]), ("assumptions", "", None)]:
        r = client.post(f"/api/session/{sid}/mentor", json={"question": q, "task": task, "item_id": iid, "level": "hint"}).json()
        assert r["reply"] and not mentor.gives_verdict(r["reply"]), (task, r)
    guide = client.post(f"/api/session/{sid}/mentor", json={"question": "is this evidence trustworthy?", "task": "guide"}).json()
    assert "can't tell you whether" in guide["reply"], guide

    rep = client.post(f"/api/session/{sid}/submit").json()["report"]
    row = next(r for r in rep["details"]["dna"] if r["name"] == stomp.name)
    assert row["truth_manipulated"] and row["risk_ok"], row


test_guard()
test_tasks_and_dna()
print("mentor + DNA OK")
