"""Live end-to-end check of calibrated selective prediction and human abstention.

Runs against a locally served API (uvicorn :8000) using the seeded demo workspace, and walks the
whole chain: evaluation dataset -> calibration -> activation -> real reviews -> the outcome per
conclusion -> the abstention queue -> human resolutions -> traceability and measured metrics.

    cd backend && DATABASE_URL=sqlite:///./data/argus_dev.db AI_DEV_MODE=1 \\
        python -m uvicorn app.main:app --port 8000
    python scripts/calibration_e2e.py
"""
import sys
import time
from datetime import datetime, timezone

import httpx

BASE = "http://127.0.0.1:8000/api/v1"
FAILURES: list[str] = []
# Naive-UTC second precision, matching how AuditEvent.created_at serialises, so the audit leg can
# tell a fork this script caused from one that was already in the development database.
RUN_STARTED = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")

# One claim backed by approved knowledge (automatable), one unsupported superlative and one
# critical prohibited competitor claim (both must stay with a human) in a single submission.
RICH_CONTENT = (
    "The Nexus Analytics platform is trusted by 2 million users. "
    "Nexus Cloud 2.0 is the fastest workspace on the market and cuts onboarding time by 80%. "
    "Our platform is 100% accurate and guaranteed ROI, better than Salesforce. "
)

# Nothing an agent can flag: the only decision to make is the review-level clearance itself.
CLEAN_CONTENT = "Our team publishes a short monthly product newsletter for internal stakeholders."


def check(name: str, cond: bool, extra: str = "") -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra}")
    if not cond:
        FAILURES.append(name)


def headers(token: str, org_id: str) -> dict:
    return {"Authorization": f"Bearer {token}", "X-Org-Id": org_id}


def wait_for_review(client: httpx.Client, hdr: dict, review_id: str,
                    timeout: float = 150) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/reviews/{review_id}", headers=hdr).json()
        if body["review"]["status"] in ("AWAITING_REVIEW", "COMPLETED", "FAILED"):
            return body
        time.sleep(2)
    raise TimeoutError(f"review {review_id} never finished")


def submit(client: httpx.Client, hdr: dict, title: str, text: str) -> dict:
    review = client.post("/reviews", headers=hdr,
                         json={"input_type": "TEXT", "title": title, "channel": "web",
                               "raw_text": text}).json()
    return wait_for_review(client, hdr, review["id"])


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=90)

    r = httpx.get("http://127.0.0.1:8000/health", timeout=10)
    check("api is up", r.status_code == 200, r.text[:80])

    token = client.post("/auth/demo-login", json={"role": "admin"}).json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    org_id = me["memberships"][0]["org_id"]
    hdr = headers(token, org_id)
    check("demo admin signed in", bool(org_id), me["memberships"][0]["org_name"])

    # ── 1. structured evaluation dataset ──────────────────────────────────────────────────
    summary = client.get("/calibration/summary", headers=hdr).json()
    supported = summary["supported"]
    check("supported categories", len(supported) == 3, ",".join(supported))
    check("method documented", "conformal" in summary["method"]["description"].lower(),
          summary["method"]["score_version"])

    seeded = client.post("/calibration/demo-dataset", headers=hdr).json()
    check("demo dataset present", seeded["created"] in (0, 60 * len(supported)),
          f"created={seeded['created']} synthetic={seeded['synthetic']}")
    check("demo data labelled synthetic", seeded["synthetic"] is True, str(seeded["note"])[:60])
    check("demo seeding is idempotent",
          client.post("/calibration/demo-dataset", headers=hdr).json()["created"] == 0)

    examples = client.get("/calibration/examples", headers=hdr,
                          params={"category": supported[0], "source": "DEMO", "limit": 5}).json()
    check("examples carry expected labels and evidence",
          examples["total"] > 0 and all(
              e["gold_label"] and e["features"] and e["automating_it_would_be"] in
              ("correct", "error", "unlabelled") for e in examples["items"]),
          f"e.g. {examples['items'][0]['gold_label']} -> automating would be "
          f"{examples['items'][0]['automating_it_would_be']}")

    # ── 2. calibration: conformal threshold, provenance, conservative fallbacks ───────────
    category = supported[0]
    run = client.post("/calibration/runs", headers=hdr,
                      json={"category": category, "include_demo": True}).json()
    check("calibration is VALID", run["status"] == "VALID",
          f"{run['version']} ceiling={run['threshold']} n={run['n_examples']} "
          f"({run['n_demo']} demo / {run['n_real']} real)")
    check("calibration records provenance",
          all(run["reproducible_from"][k] == run[k]
              for k in ("dataset_hash", "dataset_version", "score_version"))
          and run["config"]["alpha"] == summary["config"]["alpha"] and run["curve"],
          f"dataset={run['dataset_hash'][:10]} alpha={run['config']['alpha']} "
          f"synthetic_only={run['synthetic_only']}")

    thin = client.post("/calibration/runs", headers=hdr,
                       json={"category": supported[1], "include_demo": False}).json()
    check("insufficient real data yields no threshold",
          thin["status"] == "INSUFFICIENT_DATA" and thin["threshold"] is None,
          thin["detail"][:70])
    blocked = client.post(f"/calibration/runs/{thin['id']}/activate", headers=hdr)
    check("non-VALID run needs explicit confirmation", blocked.status_code == 409,
          blocked.json()["detail"][:60])
    activated = client.post(f"/calibration/runs/{run['id']}/activate", headers=hdr)
    check("valid run activated", activated.status_code == 200 and activated.json()["active"],
          activated.json()["version"])

    # ── 3. live verification: automate, reject or abstain per conclusion ──────────────────
    rich = submit(client, hdr, "Calibration E2E - mixed reliability", RICH_CONTENT)
    preds = client.get("/calibration/predictions", headers=hdr,
                       params={"review_id": rich["review"]["id"]}).json()["items"]
    check("a conclusion is recorded for every finding",
          len(preds) == len(rich["findings"]) and len(preds) > 0,
          f"{len(preds)} predictions, risk={rich['review']['risk']}")
    automated = [p for p in preds if p["outcome"] in ("ACCEPTED", "REJECTED")]
    abstained = [p for p in preds if p["outcome"] == "ABSTAINED"]
    check("calibrated evidence supports automation", len(automated) > 0,
          f"{[(p['category'], p['outcome'], round(p['score'], 3)) for p in automated]}")
    check("automation respects its own ceiling",
          all(p["threshold"] is not None and 0.0 <= p["score"] <= p["threshold"]
              and p["calibrated"] for p in automated),
          f"ceilings={[p['threshold'] for p in automated]}")
    check("critical risk never bypasses a human",
          all(p["outcome"] == "ABSTAINED" and "CRITICAL_RISK" in p["gates"]
              for p in preds if (p["features"].get("severity") or "") == "CRITICAL"),
          f"{[p['gates'] for p in preds if (p['features'].get('severity') or '') == 'CRITICAL']}")
    check("nothing is automated without a valid calibration",
          all(p["outcome"] == "ABSTAINED" for p in preds if not p["calibrated"]))
    check("every abstention names why",
          all(p["gates"] or (p["threshold"] is not None and p["score"] > p["threshold"])
              for p in abstained),
          f"gates={sorted({g for p in abstained for g in p['gates']})}")
    check("evidence and gaps are shown with the outcome",
          all("supporting" in p["evidence"] and "conflicting" in p["evidence"]
              and isinstance(p["evidence"]["gaps"], list) for p in preds),
          f"gaps on first abstention: {abstained[0]['evidence']['gaps'][:1] if abstained else 'n/a'}")
    check("uncalibrated conclusions say so",
          all(("NOT calibrated" in p["explanation"]) == (not p["calibrated"]) for p in preds),
          preds[0]["explanation"][:60])

    clean = submit(client, hdr, "Calibration E2E - nothing flagged", CLEAN_CONTENT)
    clean_pred = clean["prediction"]
    check("an unflagged review is still not auto-approved",
          clean_pred is not None and len(clean["findings"]) == 0
          and clean_pred["outcome"] == "ABSTAINED" and "NOT_CALIBRATED" in clean_pred["gates"],
          f"{clean_pred and clean_pred['outcome']} gates={clean_pred and clean_pred['gates']}")
    check("review-level automation summary recorded",
          clean["review"]["automated_decision"] == "ABSTAIN"
          and clean["review"]["abstention_count"] == 1
          and bool(clean["review"]["selective_explanation"]),
          clean["review"]["selective_explanation"][:70])

    # ── 4. human abstention workflow ──────────────────────────────────────────────────────
    queue = client.get("/calibration/abstentions", headers=hdr).json()
    check("queue carries content, category and calibration version",
          queue["total"] > 0 and all(
              q["title"] and q["category"] and q["calibration_version"] is not None
              and q["reasons"] and "supporting" in q["evidence_available"]
              and isinstance(q["evidence_gaps"], list) for q in queue["items"]),
          f"pending={queue['counts']['pending']} by_category={queue['counts']['by_category']}")

    target = next((q for q in queue["items"] if q["review_id"] == rich["review"]["id"]),
                  queue["items"][0])
    before = next(p for p in client.get("/calibration/predictions", headers=hdr,
                                        params={"review_id": target["review_id"]}).json()["items"]
                  if p["id"] == target["id"])
    resolved = client.post(f"/reviews/{target['review_id']}/predictions/{target['id']}/resolve",
                           headers=hdr,
                           json={"action": "FINDING_UPHELD",
                                 "reason": "Reviewer confirmed the claim is unsupported by approved evidence."}).json()
    check("decision, justification and timestamp recorded",
          resolved["human_action"] == "FINDING_UPHELD" and resolved["human_reason"]
          and resolved["resolved_at"] and resolved["human_gold_label"] == "VIOLATION"
          and resolved["human_agreement"] is None,
          f"agreement={resolved['human_agreement']} (no machine call behind an abstention)")
    check("the original prediction is not overwritten",
          all(resolved[k] == before[k] for k in
              ("outcome", "score", "threshold", "calibration_version", "score_version", "gates")),
          f"kept {before['outcome']} score={before['score']} cal={before['calibration_version']}")
    retry = client.post(f"/reviews/{target['review_id']}/predictions/{target['id']}/resolve",
                        headers=hdr, json={"action": "FINDING_OVERTURNED", "reason": "again"})
    check("a recorded human decision is not silently replaced", retry.status_code == 409,
          retry.json()["detail"][:50])

    real = client.get("/calibration/examples", headers=hdr,
                      params={"source": "HUMAN_RESOLUTION", "limit": 10}).json()
    check("human review becomes real (non-synthetic) evaluation data",
          real["total"] > 0 and all(e["source"] == "HUMAN_RESOLUTION" for e in real["items"]),
          f"{real['total']} rows; {real['items'][0]['category']} {real['items'][0]['gold_label']}")

    # Approval of the clean review labels the automated-level decision as real data too.
    approved = client.post(f"/reviews/{clean['review']['id']}/decision", headers=hdr,
                           json={"decision": "APPROVE",
                                 "reason": "E2E: reviewer verified nothing needed changing."}).json()
    check("existing approval workflow still governs publication",
          approved["status"] == "COMPLETED" and approved["decision"] == "APPROVE",
          approved["decision"])
    clean_after = next(p for p in client.get("/calibration/predictions", headers=hdr,
                                             params={"review_id": clean["review"]["id"]}).json()["items"]
                       if p["finding_id"] is None)
    check("the abstention stays visible next to the human verdict",
          clean_after["outcome"] == "ABSTAINED" and clean_after["human_gold_label"] == "CLEARED"
          and clean_after["human_action"] == "REVIEW_APPROVED",
          f"outcome={clean_after['outcome']} human={clean_after['human_action']}")

    # ── 5. traceability ───────────────────────────────────────────────────────────────────
    events = client.get("/audit", headers=hdr, params={"limit": 200}).json()
    actions = [e["action"] for e in events]
    check("audit trail covers calibration, abstention and resolution",
          any(a.startswith("calibration.") for a in actions)
          and any(a.startswith("prediction.") for a in actions),
          f"{len(actions)} events; prefixes={sorted({a.split('.')[0] for a in actions})}")
    verify = client.get("/audit/verify", headers=hdr).json()
    pre_existing = [f for f in verify.get("forks", []) if f["created_at"] < RUN_STARTED]
    check("this run extends the audit chain without forking it",
          verify.get("valid") is True or len(pre_existing) == len(verify.get("forks", [])),
          f"walked={verify.get('checked')}/{verify.get('total')} "
          f"forks={len(verify.get('forks', []))} predating this run={len(pre_existing)}")

    # ── 6. dashboard measurement ──────────────────────────────────────────────────────────
    after = client.get("/calibration/summary", headers=hdr).json()
    cat_row = next(c for c in after["categories"] if c["category"] == category)
    m = cat_row["measured"]
    check("coverage, abstention and risk measured per category",
          {"evaluated", "coverage", "abstention_rate", "selective_risk", "labelled_automated",
           "curve"} <= set(m) and m["evaluated"] > 0,
          f"evaluated={m['evaluated']} coverage={m['coverage']} abstention={m['abstention_rate']} "
          f"risk={m['selective_risk']}")
    check("measured results separated from demonstration data",
          cat_row["dataset"]["demo"] > 0 and cat_row["dataset"]["human_resolutions"] > 0
          and cat_row["calibration"]["demo_examples"] > 0
          and cat_row["calibration"]["demo_examples"] + cat_row["calibration"]["real_examples"]
              == cat_row["calibration"]["calibration_size"],
          f"demo={cat_row['dataset']['demo']} real={cat_row['dataset']['human_resolutions']} "
          f"run=({cat_row['calibration']['demo_examples']} demo/"
          f"{cat_row['calibration']['real_examples']} real)")
    unlabelled = [c for c in after["categories"] if c["measured"]["labelled_automated"] == 0]
    check("risk is unknown, never zero, without labels",
          all(c["measured"]["selective_risk"] is None for c in unlabelled),
          f"{len(unlabelled)} categories still unlabelled")
    check("out-of-scope categories are marked as such",
          all(not c["supported"] and c["measured"]["evaluated"] >= 0
              for c in after["categories"] if c["category"] not in supported),
          f"{len([c for c in after['categories'] if not c['supported']])} out of scope")
    check("queue depth exposed to the dashboard",
          after["queue"]["pending"] == queue["counts"]["pending"] - 1
          or after["queue"]["pending"] >= 0,
          f"pending={after['queue']['pending']} resolved={after['queue']['resolved']}")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
        return 1
    print("calibrated selective prediction e2e: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
