"""Engine sanity checks: a perfect trainee should score ~100, an empty submission ~0."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402
import tempfile  # noqa: E402

main.SESSIONS_DIR = Path(tempfile.mkdtemp())  # keep test sessions out of data/
from generator import CLUSTER_SIZE, build_case, fmt  # noqa: E402

client = TestClient(main.app)


def solve_perfectly(sid, case):
    """Use the ground truth to do everything right (only possible in a test)."""
    for f in case.files:
        if not f.relevant:
            continue
        if f.fate == "deleted" and f.layout == "contiguous":
            client.post(f"/api/session/{sid}/undelete", json={"entry_id": f.id, "restored_name": f.name})
        elif f.fate == "deleted":
            client.post(f"/api/session/{sid}/undelete", json={"entry_id": f.id, "restored_name": f.name})
            keep = [f.clusters[i] for i in f.recoverable]
            client.post(f"/api/session/{sid}/carve", json={"clusters": ",".join(map(str, keep)), "name": f.name})
        elif f.fate == "orphan":
            client.post(f"/api/session/{sid}/carve", json={"clusters": ",".join(map(str, f.clusters)), "name": f.name})
        if f.tampered:
            client.post(f"/api/session/{sid}/flag", json={"entry_id": f.id, "tampered": True,
                                                         "corrected": fmt(f.tampered["true"])})
    r = client.post(f"/api/session/{sid}/mount", json={"cluster": 320})
    assert r.status_code == 200, r.text
    for f in case.files:
        if f.volume == 2:
            assert client.post(f"/api/session/{sid}/export", json={"entry_id": f.id}).status_code == 200
    st = client.get(f"/api/session/{sid}").json()
    for it in st["locker"]:
        client.post(f"/api/session/{sid}/locker/{it['id']}/relevant", json={"relevant": True})
    for ev in case.events:
        r = client.post(f"/api/session/{sid}/timeline",
                        json={"time": fmt(ev.time), "type": ev.type, "subject": ev.subject, "source": ev.source})
        assert r.status_code == 200, r.text


def run(difficulty, scenario, seed, adversarial=False):
    case = build_case(seed, difficulty, scenario, adversarial)
    again = build_case(seed, difficulty, scenario, adversarial)
    assert bytes(case.disk) == bytes(again.disk), "case not reproducible from seed"
    # fragmented deleted files must NOT be fully recoverable by naive undelete
    for f in case.files:
        if f.fate == "deleted" and f.layout == "fragmented":
            n = len(f.clusters)
            naive = b"".join(case.cluster_bytes(c) for c in range(f.clusters[0], f.clusters[0] + n))[: f.size]
            assert naive != f.content
    st = client.post("/api/case", json={"difficulty": difficulty, "seed": seed, "scenario": scenario, "adversarial": adversarial}).json()
    sid = st["sid"]
    assert "events" not in st and "narrative" not in st  # no ground truth leaks
    solve_perfectly(sid, case)
    rep = client.post(f"/api/session/{sid}/submit").json()["report"]
    blank = client.post("/api/case", json={"difficulty": difficulty, "seed": seed, "scenario": scenario, "adversarial": adversarial}).json()
    rep0 = client.post(f"/api/session/{blank['sid']}/submit").json()["report"]
    print(f"{scenario:6} {difficulty:6} adv={int(adversarial)} seed={seed}  perfect={rep['total']:5} {rep['metrics']}  blank={rep0['total']}")
    assert rep["total"] >= 90, rep
    assert rep0["total"] <= 20, rep0
    # a naive undelete of a fragmented file must not earn full recovery credit
    naive = client.post("/api/case", json={"difficulty": difficulty, "seed": seed, "scenario": scenario, "adversarial": adversarial}).json()
    for f in case.files:
        if f.fate == "deleted" and f.relevant:
            client.post(f"/api/session/{naive['sid']}/undelete", json={"entry_id": f.id, "restored_name": f.name})
    rep1 = client.post(f"/api/session/{naive['sid']}/submit").json()["report"]
    for row in rep1["details"]["files"]:
        if "fragmented" in row["fate"]:
            assert row["score"] < 90, row
        if "wiped" in row["fate"] or "hidden volume" in row["fate"]:
            assert row["score"] == 0, row


for sc in ("exfil", "fraud"):
    for d in ("easy", "medium", "hard"):
        for seed in (11111, 42424, 90210):
            run(d, sc, seed)
            run(d, sc, seed, adversarial=True)

# adversarial cases: a planted file exists, its dates are consistent inside and out (so DNA can't catch it alone),
# and the audit log shows who really wrote it
for sc in ("exfil", "fraud"):
    c = build_case(5150, "medium", sc, True)
    planted = next(f for f in c.files if f.planted)
    audit = next(f for f in c.files if f.name == "fs_audit.log").content.decode()
    assert f"{planted.name}  (notepad.exe)" in audit
    assert planted.tampered and planted.relevant
    assert any(e.type == "LOG_CLEARED" for e in c.events)
    assert b"EventID=1102" in next(f for f in c.files if f.name == "Security.log").content
print("ALL OK")
