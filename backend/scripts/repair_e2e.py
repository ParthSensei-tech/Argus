"""Live end-to-end run of the constraint-based repair engine against the dev backend."""
import json
import time
import uuid

import requests

BASE = "http://127.0.0.1:8000/api/v1"
ORG = "e7e08637-1f83-48c3-ab82-a6a129d1e095"
TEXT = ("India's number one financial app. Trusted by 10 million users. "
        "Get guaranteed returns today.")

H = {"X-Org-Id": ORG}
tok = requests.post(f"{BASE}/auth/login",
                    json={"email": "admin@argus.demo", "password": "Demo1234!"}).json()["access_token"]
H["Authorization"] = f"Bearer {tok}"


def src(title, body, url):
    return requests.post(f"{BASE}/knowledge/sources", json={
        "title": title, "body": body, "url": url, "source_type": "DOCUMENT",
        "effective_date": "2026-01-01"}, headers=H).json()


def item(it_type, title, body, structured, source_id):
    r = requests.post(f"{BASE}/knowledge/items", json={
        "type": it_type, "title": title, "body": body,
        "structured": structured, "source_id": source_id}, headers=H)
    d = r.json()
    requests.post(f"{BASE}/knowledge/items/{d['id']}/approve", headers=H)
    return d


import sys

seed = "--no-seed" not in sys.argv
if seed:
    s1 = src("Approved user metrics 2026", "Our app is trusted by 2 million users.", "https://brand.example/metrics")
    s2 = src("Brand language policy", "Superlative ranking claims such as 'number one' are not approved.", "https://brand.example/policy")
    s3 = src("Regulatory disclosures", "Guaranteed return promises are prohibited in marketing copy.", "https://brand.example/disclosure")

    kb_fact = item("FACT", "Approved user count", "Trusted by 2 million users.", {"value": "2 million"}, s1["id"])
    kb_rank = item("POLICY", "No unapproved ranking claims", "Ranking claims need approval.", {}, s2["id"])
    kb_ban = item("PROHIBITED_TERM", "Guarantee wording ban", "Never use guaranteed returns.", {"term": "guaranteed"}, s3["id"])
    print("knowledge:", kb_fact["id"], kb_rank["id"], kb_ban["id"])

existing = [a for a in sys.argv[1:] if a.startswith("--review=")]
if existing:
    rid = existing[0].split("=", 1)[1]
else:
    rev = requests.post(f"{BASE}/reviews", json={"input_type": "TEXT", "raw_text": TEXT,
                                                 "title": "Repair engine acceptance scenario"}, headers=H)
    review = rev.json()
    if "id" not in review:
        print("HTTP", rev.status_code, review)
        raise SystemExit(1)
    rid = review["id"]
print("review:", rid)

PENDING = ("QUEUED", "EXTRACTING", "LOADING_KNOWLEDGE", "ANALYZING", "RESOLVING", "CORRECTING")
for _ in range(120):
    time.sleep(2)
    detail = requests.get(f"{BASE}/reviews/{rid}", headers=H).json()
    st = detail["review"]["status"]
    if st not in PENDING:
        break
print("status:", st)
for f in detail["findings"]:
    print(f"  A{f['agent_id']} {f['category']} {f['status']}/{f['severity']}: {str(f['original_text'])[:60]!r}")

rep = None
for attempt in range(5):
    rr = requests.post(f"{BASE}/reviews/{rid}/repair", headers=H)
    print(f"POST repair (attempt {attempt + 1}) ->", rr.status_code, rr.json().get("status"),
          "" if rr.ok else rr.text[:200])
    if rr.status_code != 200:
        break
    rep = None
    for _ in range(150):
        time.sleep(2)
        rep = requests.get(f"{BASE}/reviews/{rid}/repair", headers=H).json()
        if rep["status"] not in ("QUEUED", "RUNNING"):
            break
    if rep and rep["status"] != "FAILED":
        break
    print("  provider error, retrying in 60s:", str(rep.get("error"))[:140] if rep else "timeout")
    time.sleep(60)
print("=" * 70)
print("status:", rep["status"], "| verified_compliant:", rep.get("verified_compliant"),
      "| human_review_required:", rep["human_review_required"])
print("model:", rep.get("model"), "tokens:", rep.get("tokens_in"), rep.get("tokens_out"))
print("original:", rep["original_text"])
print("repaired:", rep["repaired_text"])
print("solver:", json.dumps(rep.get("solver"), indent=2)[:800])
print("constraints:")
for c in rep.get("constraints", []):
    print(f"  {c['id']} {c['category']} {c['kind']} segs={c.get('segment_indexes')} src={c.get('source_knowledge')} :: {c['explanation'][:80]}")
print("verification:", json.dumps(rep.get("verification"), indent=2)[:1200])
print("explanations:")
for e in rep.get("explanation", []):
    print(f"  seg {e['segment_index']} via {e.get('option_source')}: '{e['original']}' -> '{e['replaced']}' why={e.get('why_preferred','')[:90]}")
print("unresolved:", rep.get("unresolved"))
print("diff:", json.dumps(rep.get("diff"))[:600])
print("failure_reason:", rep.get("failure_reason"), "| error:", rep.get("error"))
with open("data/repair_live.json", "w", encoding="utf-8") as fh:
    json.dump({"review_id": rid, "repair": rep}, fh, indent=2, default=str)
print("review_id:", rid)
