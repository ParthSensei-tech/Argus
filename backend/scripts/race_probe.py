"""Concurrency probe: two reviewers press Resolve on the same abstention in the same instant.

The client guard is proven in the browser and the same assertion now runs inside
hardening_e2e.py against a SQLite backend. This script exists for the one thing that cannot be
proven locally: point it at a Postgres deployment -- `python scripts/race_probe.py
https://<host>/api/v1` -- and it says whether the write lock, and not just the conditional UPDATE,
is doing its work there. It talks to whatever backend is already running and never to a database
directly, so it only ever reports what that host actually does.
"""

import sys
import threading
import time
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000/api/v1"
TEXT = (
    "Nexus Cloud 2.0 cuts onboarding time by 83% for new accounts. "
    "The platform delivers guaranteed ROI and is the fastest workspace on the market. "
    "Our platform is better than Salesforce."
)

fails = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}{f'  [{detail}]' if detail else ''}")
    if not ok:
        fails.append(label)


def main():
    c = httpx.Client(base_url=BASE, timeout=60)
    token = c.post("/auth/demo-login", json={"role": "admin"}).json()["access_token"]
    tok_hdr = {"Authorization": f"Bearer {token}"}
    org = c.get("/auth/me", headers=tok_hdr).json()["memberships"][0]["org_id"]
    hdr = {"Authorization": f"Bearer {token}", "X-Org-Id": org}

    review = c.post("/reviews", headers=hdr, json={
        "title": f"RACE PROBE {uuid.uuid4().hex[:8]}", "input_type": "TEXT",
        "raw_text": TEXT, "channel": "web", "content_type": "landing page",
        "audience": "IT buyers", "campaign": "probe",
    }).json()
    rid = review["id"]
    for _ in range(60):
        time.sleep(1)
        s = c.get(f"/reviews/{rid}", headers=hdr).json()["review"]["status"]
        if s not in ("QUEUED", "ANALYZING"):
            break
    check("the probe review finished", s == "AWAITING_REVIEW", s)

    detail = c.get(f"/reviews/{rid}", headers=hdr).json()
    candidates = [f.get("prediction") for f in detail["findings"]] + [detail.get("prediction")]
    pending = [p for p in candidates
               if p and p["outcome"] == "ABSTAINED" and not p["human_resolved"]]
    if not pending:
        check("there is an abstention to race over", False,
              f"outcomes={[p['outcome'] for p in candidates if p]}")
        return 1
    pid = pending[0]["id"]

    results = {}

    def fire(label):
        r = c.post(f"/reviews/{rid}/predictions/{pid}/resolve", headers=hdr,
                   json={"action": "FINDING_UPHELD", "reason": f"RACE:{label}"})
        results[label] = (r.status_code, r.json() if r.status_code < 500 else r.text)

    a = threading.Thread(target=fire, args=("FIRST",))
    b = threading.Thread(target=fire, args=("SECOND",))
    start = time.perf_counter()
    a.start(); b.start()
    deadline = start + 45
    a.join(); b.join()
    print(f"      elapsed {time.perf_counter() - start:.2f}s -> {results}")

    codes = sorted(r[0] for r in results.values())
    check("exactly one request wrote the label",
          codes == [200, 409], f"statuses={codes}")

    final = c.get(f"/reviews/{rid}", headers=hdr).json()
    all_preds = [f.get("prediction") for f in final["findings"]] + [final.get("prediction")]
    stored = next(p for p in all_preds if p and p["id"] == pid)
    winner = [lab for lab, (code, _) in results.items() if code == 200]
    reason = stored.get("human_reason") or ""
    if codes == [200, 409]:
        check("the stored label is the winner's, not the loser's",
              f"RACE:{winner[0]}" == reason, f"stored={reason!r}")
    else:
        check("the stored label belongs to one reviewer only",
              reason.startswith("RACE:"), f"stored={reason!r}")

    print(f"\nrace probe: {'FAILED ' + str(fails) if fails else 'all checks passed'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
