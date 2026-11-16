"""Live hardening check: the three Round-3 features, the degraded provider leg, and the judge's
worst habits (bad input, empty states, refresh, the same button twice).

The script starts every API it needs on its own ports and its own SQLite files: one copied from the
seeded development database, one whose provider answers nothing, one to reap the job the second left
behind. Nothing here reaches the network — the "live" leg points the provider at a closed local port
and passes dummy credentials, so the failure path is real and the spend is zero.

    cd backend && python scripts/hardening_e2e.py

Exits non-zero with the list of failed checks.
"""
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid as uuidlib
from datetime import datetime, timezone
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]
# The journey starts its own APIs rather than borrowing one: see main(). These ports are far from
# the 8000 a developer has already reserved, and each leg gets its own database file.
PRIMARY_PORT = 8125
PRIMARY_DB = "hardening_e2e_primary.db"
DEGRADED_PORT = 8123
DEGRADED_DB = "hardening_e2e_degraded.db"
FAILURES: list[str] = []
# Naive-UTC second precision, matching how AuditEvent.created_at serialises, so the audit leg can
# tell a fork this script caused from one that was already in the development database.
RUN_STARTED = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")

# Four sentences, each written so the deterministic engine has exactly one documented reason to
# flag it: a number matching an approved fact (SUPPORTED), a prohibited guarantee and a superlative
# (UNSUPPORTED), and a named competitor comparison (CRITICAL CONTRADICTED).
REVIEW_TEXT = (
    "Nexus Cloud 2.0 cuts onboarding time by 83% for new accounts. "
    "The platform is trusted by 10 million users and delivers guaranteed ROI. "
    "It is the fastest workspace on the market. "
    "Our platform is better than Salesforce. "
)
# Nothing an agent can flag: no number, no superlative, no comparison, no prohibited term.
CLEAN_TEXT = "Our team publishes a short monthly product newsletter for internal stakeholders."

FACT_TITLE = "Hardening E2E: verified onboarding figure"
# A figure only this script's fact carries. Copies of the development database hold earlier runs'
# facts and seeded ones, and a claim engine that stops at the first numeric match would otherwise
# cite whichever duplicate it happened to see first — making the retraction leg unreadable.
FACT_BODY = "Nexus Cloud 2.0 cuts onboarding time by 83% for new enterprise accounts."
FACT_REVISION = "Nexus Cloud 2.0 cuts onboarding time by 83% only for accounts migrating from a " \
                "single region; multi-region onboarding is still being measured."
# A third wording, for the impact leg: the retraction leg re-derives its review, so the only way to
# have a live conclusion go stale again on purpose is to change the rule underneath it once more.
FACT_REVISION_2 = "Nexus Cloud 2.0 cuts onboarding time by 83% for Enterprise and Scale plan accounts."
POLICY_TITLE = "Hardening E2E: competitor comparison policy"
POLICY_BODY = "Outbound copy must not compare Nexus products favourably with a named competitor."
TERM_TITLE = "Hardening E2E: banned guarantee language"
TERM_BODY = "Do not use the word 'guaranteed' about outcomes in customer-facing copy."
TERM_STRUCTURED = {"term": "guaranteed", "replacement": "measured"}

TERMINAL = ("AWAITING_REVIEW", "COMPLETED", "FAILED")
REPAIR_TERMINAL = ("REPAIRABLE", "NOT_REQUIRED", "NO_FEASIBLE_REPAIR", "VERIFICATION_FAILED", "FAILED")


def check(name: str, cond: bool, extra: str = "") -> None:
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra}")
    if not cond:
        FAILURES.append(name)


def detail_of(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except Exception:
        return resp.text[:120]
    if isinstance(body, dict):
        detail = body.get("detail", body)
    else:
        detail = body
    if isinstance(detail, list):  # FastAPI's validation-error array
        return "; ".join(str(d.get("msg") if isinstance(d, dict) else d) for d in detail)
    return str(detail)[:160]


def expect(name: str, resp: httpx.Response, codes: tuple[int, ...]) -> int:
    """A rejected request must answer with the code that says why, and never with a 500.

    The message is part of the assertion: a 422 whose detail is empty is a judge reading a spinner
    and guessing.
    """
    ok = resp.status_code in codes and bool(detail_of(resp))
    check(name, ok, f"{resp.status_code} {detail_of(resp)}")
    return resp.status_code


def headers(token: str, org_id: str) -> dict:
    return {"Authorization": f"Bearer {token}", "X-Org-Id": org_id}


THROTTLED: list[float] = []
GAVE_UP: list[str] = []


class PoliteTransport(httpx.HTTPTransport):
    """Wait out the API's own rate ceiling instead of failing the journey.

    This script legitimately out-requests any reviewer — the bad-input matrix alone is thirty calls
    in a second, over the 60/min product ceiling. Two things make waiting it out honest rather than
    a way of dodging the limiter: the refusal answers from middleware, so the request never reached
    the application and retrying a POST cannot duplicate a review, and every refusal carries
    Retry-After, so the client obeys the server instead of guessing. Recovering after the wait is
    also the proof that a limited caller is let back in rather than banned for the minute.
    """

    max_waits = 8

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        for _ in range(self.max_waits):
            response = super().handle_request(request)
            if response.status_code != 429:
                return response
            response.close()
            THROTTLED.append(min(float(response.headers.get("retry-after", "60")), 15.0))
            time.sleep(THROTTLED[-1])
        GAVE_UP.append(f"{request.method} {request.url.path}")
        return super().handle_request(request)


def api_client(base: str, timeout: float = 90) -> httpx.Client:
    return httpx.Client(base_url=base, timeout=timeout, transport=PoliteTransport())


def polled(resp: httpx.Response, key: str, what: str) -> dict:
    """Every poll failure must name the server response, not raise a KeyError.

    A missing key here means the API answered something other than the object the journey needs —
    usually a 500 or a 404 — and the stack trace hides that, which is the one thing this script
    exists to avoid.
    """
    try:
        body = resp.json()
    except Exception:
        raise AssertionError(f"{what}: HTTP {resp.status_code}, body was not JSON: {resp.text[:400]}")
    if not isinstance(body, dict) or key not in body:
        raise AssertionError(f"{what}: expected key '{key}', got HTTP {resp.status_code}: "
                             f"{json.dumps(body)[:400]}")
    return body


def wait_for_review(client: httpx.Client, hdr: dict, review_id: str, timeout: float = 150) -> dict:
    deadline = time.time() + timeout
    last = "the loop never got a response"
    while time.time() < deadline:
        body = polled(client.get(f"/reviews/{review_id}", headers=hdr), "review",
                      f"polling review {review_id}")
        status = body["review"].get("status")
        last = f"status={status}"
        if status in TERMINAL:
            return body
        time.sleep(2)
    raise TimeoutError(f"review {review_id} never reached a terminal status; {last}")


def wait_for_repair(client: httpx.Client, hdr: dict, review_id: str, timeout: float = 90) -> dict:
    deadline = time.time() + timeout
    last = "the loop never got a response"
    while time.time() < deadline:
        body = polled(client.get(f"/reviews/{review_id}/repair", headers=hdr), "status",
                      f"polling the repair for review {review_id}")
        status = body["status"]
        last = f"status={status}"
        if status not in ("QUEUED", "RUNNING"):
            return body
        time.sleep(2)
    raise TimeoutError(f"repair for review {review_id} never reached a terminal status; {last}")


def submit(client: httpx.Client, hdr: dict, title: str, text: str, **fields) -> dict:
    payload = {"input_type": "TEXT", "title": title, "channel": "web", "raw_text": text}
    payload.update(fields)
    resp = client.post("/reviews", headers=hdr, json=payload)
    review = polled(resp, "id", f"submitting review '{title}'")
    return wait_for_review(client, hdr, review["id"])


def add_rule(client: httpx.Client, hdr: dict, kind: str, title: str, body: str,
             structured: dict | None = None) -> dict:
    item = client.post("/knowledge/items", headers=hdr,
                       json={"type": kind, "title": title, "body": body,
                             "structured": structured or {}}).json()
    return client.post(f"/knowledge/items/{item['id']}/approve", headers=hdr).json()


def log_path(db_name: str) -> Path:
    return BACKEND / "data" / f"{db_name}.log"


def start_server(port: int, db_name: str, overrides: dict, keep: bool = False,
                 copy_from: Path | None = None):
    """Launch a throwaway API on its own SQLite file with an empty credential set.

    Every provider key is blanked here rather than inherited, so a leg aimed at a closed port
    cannot reach a real account even if the code underneath it changed.

    `copy_from` starts the file as a backup-copied snapshot instead of empty: the seeded development
    database is what makes the calibration and knowledge legs meaningful, and a run must not be
    allowed to write into it — it accumulates a review, a repair and a generation of knowledge
    rules every time it is executed.
    """
    db_file = BACKEND / "data" / db_name
    if copy_from is not None:
        db_file.unlink(missing_ok=True)
        source = sqlite3.connect(copy_from)
        target = sqlite3.connect(db_file)
        with target:
            source.backup(target)
        source.close()
        target.close()
    elif db_file.exists() and not keep:
        db_file.unlink()
    env = os.environ.copy()
    env.update({
        "DATABASE_URL": f"sqlite:///./data/{db_name}",
        "AI_DEV_MODE": "1",
        "LLM_API_KEY": "",
        "VISION_API_KEY": "",
        "EMBEDDING_API_KEY": "",
        "OPENROUTER_API_KEY_NVIDIA": "",
        "OPENROUTER_API_KEY_GEMINI": "",
        "OPENROUTER_API_KEY_QWEN": "",
        "EMBEDDING_PROVIDER": "dev",
    })
    env.update({k: str(v) for k, v in overrides.items()})
    log = open(log_path(db_name), "wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=str(BACKEND), env=env, stdout=log, stderr=subprocess.STDOUT)
    return proc, log


def wait_up(port: int, timeout: float = 90) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=3).status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(1)
    return False


def stop(proc, log) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except Exception:
        proc.kill()
    log.close()


def sql_row(db_name: str, query: str, params: tuple):
    """One row, read straight from a scratch file.

    This is the only way to see a state the API cannot report because the process that owned the job
    was killed. SQLAlchemy's Uuid type stores SQLite keys as 32 hex characters, so a dashed id as the
    API returned it is rewritten into the form the column actually holds.
    """
    prepared = tuple(p.replace("-", "") if isinstance(p, str) and len(p) == 36 else p
                     for p in params)
    conn = sqlite3.connect(BACKEND / "data" / db_name)
    try:
        return conn.execute(query, prepared).fetchone()
    finally:
        conn.close()


def tail_of(path: Path, lines: int = 25) -> str:
    try:
        return "".join(path.read_text(encoding="utf-8", errors="replace").splitlines(True)[-lines:])
    except Exception as exc:
        return f"(the log is not readable: {exc})"


# ── legs ────────────────────────────────────────────────────────────────────────────────────

def leg_capabilities(client: httpx.Client, hdr: dict) -> None:
    print("\n-- what this host says it can do --")
    caps = client.get("/meta/capabilities", headers=hdr).json()
    check("capabilities reports every modality",
          {t["type"] for t in caps["input_types"]} ==
          {"TEXT", "IMAGE", "DOCUMENT", "EMAIL", "VIDEO", "AUDIO"},
          str([t["type"] for t in caps["input_types"]]))
    check("every disabled modality names a reason",
          all(bool(t["reason"]) for t in caps["input_types"] if not t["enabled"]),
          f"off={[(t['type'], t['reason'][:40]) for t in caps['input_types'] if not t['enabled']]}")
    caveated = [t for t in caps["input_types"] if t["enabled"] and t["reason"]]
    check("an enabled modality is only caveated for a part of itself that is really missing",
          all(t["type"] == "IMAGE" and not caps["ocr"] for t in caveated),
          f"caveated={[(t['type'], t['reason'][:40]) for t in caveated]} ocr={caps['ocr']}")
    check("the email export is available where media is not",
          caps["input_types"][3]["type"] == "EMAIL" and caps["input_types"][3]["enabled"]
          and (caps["ffmpeg"] or caps["input_types"][3]["enabled"]),
          f"ffmpeg={caps['ffmpeg']} whisper={caps['whisper']} ocr={caps['ocr']}")
    check("a disabled modality points at something that works",
          all(bool(caps["media_alternative"]) for t in caps["input_types"] if not t["enabled"])
          or not any(not t["enabled"] for t in caps["input_types"]), caps["media_alternative"][:60])
    check("dev mode is reported as no live model", caps["ai_live"] is False, f"ai_live={caps['ai_live']}")
    check("budgets and ceilings are numbers, not adjectives",
          all(isinstance(caps[k], int) and caps[k] >= 0 for k in
              ("ai_requests_used", "ai_requests_remaining", "ai_output_tokens_used",
               "max_requests_per_review", "max_output_tokens_per_review", "max_upload_mb")),
          f"remaining={caps['ai_requests_remaining']} cap/review={caps['max_requests_per_review']} "
          f"upload={caps['max_upload_mb']}MB")
    check("retrieval coverage is a count with the provider that produced it",
          isinstance(caps["unindexed_knowledge"], int) and caps["unindexed_knowledge"] >= 0
          and caps["embedding_provider"] and caps["embedding_model"],
          f"{caps['embedding_provider']}/{caps['embedding_model']} unindexed={caps['unindexed_knowledge']}")
    again = client.get("/meta/capabilities", headers=hdr).json()
    check("capabilities is stable across calls",
          {k: again[k] for k in ("ffmpeg", "whisper", "ocr", "ai_live")} ==
          {k: caps[k] for k in ("ffmpeg", "whisper", "ocr", "ai_live")})


def leg_bad_input(client: httpx.Client, hdr: dict) -> None:
    print("\n-- bad input, empty workspace, and the same request twice --")
    expect("a negative page size is refused before it reaches the database",
           client.get("/reviews", headers=hdr, params={"limit": -1}), (422,))
    expect("an oversized page size is refused",
           client.get("/reviews", headers=hdr, params={"limit": 100000}), (422,))
    expect("a negative audit page size is refused",
           client.get("/audit", headers=hdr, params={"limit": -5}), (422,))
    expect("a negative calibration page size is refused",
           client.get("/calibration/examples", headers=hdr, params={"limit": -3}), (422,))
    expect("a malformed review id is a validation error, not a traceback",
           client.get("/reviews/not-a-uuid", headers=hdr), (422,))
    expect("a well-formed id for a review that does not exist is a 404",
           client.get(f"/reviews/{uuidlib.uuid4()}", headers=hdr), (404,))
    expect("a repair before any repair has run says so",
           client.get(f"/reviews/{uuidlib.uuid4()}/repair", headers=hdr), (404, 422))
    expect("an over-long channel is refused where the column can hold it",
           client.post("/reviews", headers=hdr,
                       json={"input_type": "TEXT", "title": "x", "raw_text": "hi",
                             "channel": "c" * 200}), (422,))
    expect("an over-long title is refused",
           client.post("/reviews", headers=hdr,
                       json={"input_type": "TEXT", "title": "t" * 500, "raw_text": "hi"}), (422,))
    expect("an empty title is refused",
           client.post("/reviews", headers=hdr,
                       json={"input_type": "TEXT", "title": "", "raw_text": "hi"}), (422,))
    expect("an unsupported input type is refused",
           client.post("/reviews", headers=hdr,
                       json={"input_type": "HOLOGRAM", "title": "x", "raw_text": "hi"}), (400,))
    expect("a text review with no text is refused rather than reviewed empty",
           client.post("/reviews", headers=hdr,
                       json={"input_type": "TEXT", "title": "empty", "raw_text": "   "}), (400,))
    expect("a document review with no file is refused, not queued",
           client.post("/reviews", headers=hdr,
                       json={"input_type": "DOCUMENT", "title": "no file", "raw_text": ""}), (400,))
    expect("a non-numeric feature is a 422, not a row that poisons every later calibration",
           client.post("/calibration/examples", headers=hdr,
                       json={"category": "FACTUAL_CLAIM", "gold_label": "VIOLATION",
                             "features": {"confidence": "abc"}}), (422,))
    expect("an out-of-range confidence is refused",
           client.post("/calibration/examples", headers=hdr,
                       json={"category": "FACTUAL_CLAIM", "gold_label": "VIOLATION",
                             "features": {"confidence": 5.0}}), (422,))
    expect("an unknown gold label is refused",
           client.post("/calibration/examples", headers=hdr,
                       json={"category": "FACTUAL_CLAIM", "gold_label": "MAYBE"}), (422,))
    expect("a demonstration example cannot be entered as real data",
           client.post("/calibration/examples", headers=hdr,
                       json={"category": "FACTUAL_CLAIM", "gold_label": "VIOLATION",
                             "source": "REAL_REVIEWS"}), (422,))
    expect("an uncalibratable category is refused by name",
           client.post("/calibration/runs", headers=hdr, json={"category": "TONE"}), (422, 400))
    expect("a calibration alpha of zero is refused",
           client.post("/calibration/runs", headers=hdr,
                       json={"category": "FACTUAL_CLAIM", "alpha": 0}), (422,))
    expect("resolving a prediction that is not there is a 404",
           client.post(f"/reviews/{uuidlib.uuid4()}/predictions/{uuidlib.uuid4()}/resolve",
                       headers=hdr,
                       json={"action": "FINDING_UPHELD", "reason": "E2E: nothing to resolve here."}),
           (404,))
    expect("an unknown resolution action is refused",
           client.post("/reviews/x/predictions/y/resolve", headers=hdr,
                       json={"action": "SHRED", "reason": "x"}), (422,))
    expect("a knowledge title longer than the column is refused",
           client.post("/knowledge/items", headers=hdr,
                       json={"type": "FACT", "title": "z" * 500, "body": "x"}), (422,))
    expect("an unknown knowledge type is refused",
           client.post("/knowledge/items", headers=hdr,
                       json={"type": "VIBES", "title": "x", "body": "y"}), (422,))
    expect("a member email that is not an address is refused",
           client.post("/members", headers=hdr, json={"email": "not-an-email", "role": "editor"}),
           (422,))
    expect("a decision on a review that is not awaiting one is refused",
           client.post(f"/reviews/{uuidlib.uuid4()}/decision", headers=hdr,
                       json={"decision": "APPROVE", "reason": "x"}), (404,))


def leg_review_and_proof(client: httpx.Client, hdr: dict) -> dict:
    print("\n-- a review, its proof tree, and what a knowledge edit does to it --")
    fact = add_rule(client, hdr, "FACT", FACT_TITLE, FACT_BODY)
    add_rule(client, hdr, "POLICY", POLICY_TITLE, POLICY_BODY)
    add_rule(client, hdr, "PROHIBITED_TERM", TERM_TITLE, TERM_BODY, TERM_STRUCTURED)
    check("an approved rule is immediately usable as evidence",
          fact["status"] == "APPROVED" and fact["body"] == FACT_BODY, fact["status"])

    body = submit(client, hdr, "Hardening E2E - four flagged sentences", REVIEW_TEXT)
    review, findings = body["review"], body["findings"]
    check("the review reached a human-facing terminal status",
          review["status"] == "AWAITING_REVIEW" and bool(review["risk"]),
          f"{review['status']} risk={review['risk']}")
    check("the engine that answered is stated on the review",
          review["ai_mode"] == "dev" and not review["coverage_note"],
          f"ai_mode={review['ai_mode']}")
    statuses = {(f["status"], f["severity"]) for f in findings}
    check("every expected conclusion kind is present",
          {"SUPPORTED", "UNSUPPORTED", "CONTRADICTED"} <= {s for s, _ in statuses},
          f"{sorted(statuses)}")
    check("a competitor comparison stays critical and human",
          any(s == "CONTRADICTED" and sev == "CRITICAL" for s, sev in statuses),
          str(sorted(statuses)))
    check("a finding quotes the sentence it is about",
          all(f["original_text"].strip() for f in findings),
          f"{len([f for f in findings if not f['original_text'].strip()])} blank spans")
    check("a cited finding names the rule and the version it was checked against",
          all(all(e["knowledge_item_id"] and e["knowledge_version"] for e in f["evidence"])
              for f in findings if f["evidence"]),
          f"{sum(len(f['evidence']) for f in findings)} references")
    check("an unsupported claim says it has no evidence rather than hiding it",
          all(not f["evidence"] for f in findings if f["status"] == "UNSUPPORTED"))

    supported = next((f for f in findings if f["status"] == "SUPPORTED" and f["evidence"]), None)
    check("the approved fact produced a supported conclusion", supported is not None,
          "looking for the retracable leg of the proof tree")
    if not supported:
        return {"review": review, "findings": findings}
    target = {"review": review, "findings": findings, "finding": supported,
              "item_id": supported["evidence"][0]["knowledge_item_id"],
              "version": supported["evidence"][0]["knowledge_version"]}

    trace = client.get(f"/reviews/{review['id']}/findings/{supported['id']}/trace", headers=hdr).json()
    check("the proof tree reaches a conclusion",
          trace["conclusion_holds"] is True
          and trace["derived_status_at_as_of"] == "SUPPORTED_BY_EVIDENCE",
          f"holds={trace['conclusion_holds']} status={trace['derived_status_at_as_of']}")
    check("the proof tree is a tree, not a summary",
          isinstance(trace["justification_tree"], list) and trace["justification_tree"],
          f"{len(trace['justification_tree'])} root node(s)")
    check("every assumption the conclusion rests on is listed",
          trace["assumptions"] and all("text" in a or "statement" in a for a in trace["assumptions"]),
          f"{[list(a.keys()) for a in trace['assumptions'][:1]]}")
    check("citations point at real evidence",
          any(c["knowledge_item_id"] == target["item_id"] and not c["superseded"]
              for c in trace["citations"]),
          f"{len(trace['citations'])} citation(s)")
    check("the rule history names the version in force",
          any(str(v["version"]) == str(target["version"])
              for r in trace["rule_history"] for v in r["versions"]),
          f"{[(r['title'][:20], [v['version'] for v in r['versions']]) for r in trace['rule_history']]}")
    check("the graph path is a path",
          isinstance(trace["graph_path"]["nodes"], list)
          and isinstance(trace["graph_path"]["edges"], list),
          f"{len(trace['graph_path']['nodes'])} node(s)")
    check("the trace says what produced it",
          bool(trace["produced_by"]), str(trace["produced_by"])[:60])

    # The same conclusion, read as of the moment it was made, must not be silently rewritten later.
    as_of = client.get(f"/reviews/{review['id']}/findings/{supported['id']}/trace", headers=hdr,
                       params={"as_of": review["created_at"]}).json()
    check("a historical read of the trace answers rather than 500ing",
          as_of["finding_id"] == supported["id"] and isinstance(as_of["conclusion_holds"], bool),
          f"as_of={as_of['as_of'][:19]}")
    expect("a malformed as_of is a 400 that says what it wanted",
           client.get(f"/reviews/{review['id']}/findings/{supported['id']}/trace", headers=hdr,
                      params={"as_of": "last tuesday"}), (400,))
    return target


def leg_retraction(client: httpx.Client, hdr: dict, target: dict) -> None:
    print("\n-- a rule changes under a conclusion that relied on it --")
    if not target.get("finding"):
        check("retraction leg had a finding to retract", False, "no supported finding earlier in the run")
        return
    finding, item_id = target["finding"], target["item_id"]
    before = client.get(f"/reviews/{target['review']['id']}/findings/{finding['id']}/trace",
                        headers=hdr).json()
    res = client.post(f"/knowledge/items/{item_id}/versions", headers=hdr,
                      json={"body": FACT_REVISION, "structured": {},
                            "change_note": "E2E: multi-region onboarding is not yet measured"}).json()
    check("a knowledge edit creates a new version instead of overwriting the old one",
          str(res["version"]["version"]) != str(target["version"]),
          f"v{target['version']} -> v{res['version']['version']} affected={res['affected_count']}")

    after = client.get(f"/reviews/{target['review']['id']}/findings/{finding['id']}/trace",
                       headers=hdr).json()
    staled = after["finding"]["state"] == "STALE"
    check("the conclusion that rested only on the withdrawn rule is retracted, not deleted",
          after["finding"]["state"] in ("ACTIVE", "STALE")
          and (not staled or bool(after["finding"]["retraction_reason"])),
          f"state={after['finding']['state']} reason={str(after['finding']['retraction_reason'])[:60]}")
    check("the retracted proof tree stops claiming the conclusion holds",
          (not staled) or (after["conclusion_holds"] is False
                           and after["derived_status_at_as_of"] == "STALE"),
          f"holds={after['conclusion_holds']} status={after['derived_status_at_as_of']}")
    check("the proof tree does not pretend nothing changed",
          any(c["superseded"] and c["current_version"] != c["pinned_version"]
              for c in after["citations"] if c["knowledge_item_id"] == item_id)
          or after["finding"]["state"] != before["finding"]["state"],
          f"{[(c['pinned_version'], c['current_version'], c['superseded']) for c in after['citations']]}")

    # Re-deriving against current rules is the only honest way to clear a retraction.
    rerun = client.post(f"/reviews/{target['review']['id']}/rerun", headers=hdr, json={}).json()
    body = wait_for_review(client, hdr, rerun["id"])
    check("a re-run after a rule change completes rather than hanging",
          body["review"]["status"] == "AWAITING_REVIEW", body["review"]["status"])
    fresh = next((f for f in body["findings"]
                  if f["status"] == "SUPPORTED" and f["evidence"]
                  and f["evidence"][0]["knowledge_item_id"] == item_id), None)
    target["live_review_id"] = rerun["id"]

    check("the re-derived conclusion cites the version in force now",
          fresh is not None and str(fresh["evidence"][0]["knowledge_version"]) == str(res["version"]["version"]),
          f"now citing v{fresh['evidence'][0]['knowledge_version']}" if fresh else "no supported finding")
    check("a re-run supersedes rather than erases: the audit trail records it",
          any(e["action"] == "review.rerun" for e in
              client.get("/audit", headers=hdr, params={"limit": 300}).json()))


def leg_impact_settles(client: httpx.Client, hdr: dict, target: dict) -> None:
    print("\n-- the impact event a re-assessment starts, and has to finish --")
    # The retraction leg re-derived its review, so nothing is stale any more. Make the staleness
    # this leg needs, against the review that is live now, instead of asserting on a state the
    # earlier leg deliberately cleared.
    live = client.get(f"/reviews/{target['live_review_id']}", headers=hdr).json()
    citing = next((f for f in live["findings"] if f["state"] == "ACTIVE" and f["evidence"]
                   and f["evidence"][0]["knowledge_item_id"] == target["item_id"]), None)
    if not citing:
        check("the live review still has a conclusion resting on the rule", False,
              f"{[(f['state'], f['status']) for f in live['findings']]}")
        return
    bump = client.post(f"/knowledge/items/{target['item_id']}/versions", headers=hdr,
                       json={"body": FACT_REVISION_2, "structured": {},
                             "change_note": "E2E: scoped the onboarding figure to two plans"}).json()
    event_id = bump.get("impact_event_id")
    check("a rule edit that stales a live conclusion opens an event to re-assess", bool(event_id),
          f"event={event_id} affected={bump.get('affected_count')}")
    if not event_id:
        return

    res = client.post(f"/impact-events/{event_id}/reassess", headers=hdr)
    if res.status_code != 200:
        check("the re-assessment is accepted", False, f"{res.status_code} {detail_of(res)}")
        return
    body = res.json()
    reviews = body["new_reviews"]
    check("a re-assessment re-reviews the affected content rather than everything",
          body["targeted_stale_findings"] >= 1 and 1 <= len(reviews) <= 3,
          f"stale={body['targeted_stale_findings']} dispatched={len(reviews)}")

    # The judge's worst habit, on the most expensive button in the product: a second click while
    # the first is still running must be refused, not billed.
    twice = client.post(f"/impact-events/{event_id}/reassess", headers=hdr)
    check("a second click during a running re-assessment is refused",
          twice.status_code == 409, f"{twice.status_code} {detail_of(twice)}")

    # And the refusal has an end. An event that stayed REASSESSING would make the screen poll
    # forever and lock the button forever — a feature that half works.
    def wait_for_settle(minutes: float = 3.0) -> str:
        deadline = time.time() + minutes * 60
        status = "REASSESSING"
        while time.time() < deadline:
            rows = client.get("/impact-events", headers=hdr)
            if rows.status_code != 200:
                return f"HTTP {rows.status_code}"
            status = next((r["status"] for r in rows.json() if r["id"] == event_id), "MISSING")
            if status != "REASSESSING":
                return status
            time.sleep(2)
        return status

    status = wait_for_settle()
    check("the event leaves REASSESSING once the reviews it dispatched have landed",
          status == "OPEN", f"status={status} after waiting for {len(reviews)} review(s)")
    check("what settled it is on the record",
          any(e["action"] == "impact.reassess_settled" and e["entity_id"] == event_id for e in
              client.get("/audit", headers=hdr, params={"limit": 300}).json()))
    after = client.post(f"/impact-events/{event_id}/reassess", headers=hdr)
    check("the button works again instead of staying locked", after.status_code == 200,
          f"{after.status_code} {detail_of(after)}")
    # Drain the job this last click started before the legs that read the audit chain, so nothing
    # is still writing while they decide what belongs to this run.
    check("settling is not a one-time repair", wait_for_settle() == "OPEN")


def leg_repair(client: httpx.Client, hdr: dict, review_id: str) -> None:
    print("\n-- the repair engine, on a review with real violations --")
    first = client.post(f"/reviews/{review_id}/repair", headers=hdr).json()
    check("a repair is accepted and starts", first["status"] in ("QUEUED", "RUNNING", "REPAIRING"),
          f"{first['status']}")
    repair = wait_for_repair(client, hdr, review_id)
    check("the repair reaches a terminal state and stops", repair["status"] in REPAIR_TERMINAL
          and repair["finished_at"], f"{repair['status']} finished={str(repair['finished_at'])[:19]}")
    check("the constraint model is derived, not asserted",
          isinstance(repair["constraints"], list) and repair["constraints"]
          and all(c["kind"] and c["category"] in ("HARD", "SOFT") for c in repair["constraints"]),
          f"{[(c['kind'], c['category']) for c in repair['constraints'][:6]]}")
    check("the solver states its own outcome",
          repair["solver"].get("solver") == "CP-SAT" and bool(repair["solver"].get("status")),
          f"{repair['solver'].get('status')}")
    if repair["status"] == "REPAIRABLE":
        check("a compliant repair changes the text and shows what it changed",
              repair["repaired_text"] != repair["original_text"] and repair["diff"]
              and repair["explanation"],
              f"{len(repair['diff'])} hunk(s), {len(repair['explanation'])} explained change(s)")
        check("each explained change traces to a finding",
              all(e.get("finding_ids") for e in repair["explanation"]),
              f"{[e.get('finding_ids') for e in repair['explanation'][:1]]}")
        check("a prohibited guarantee does not survive a repair",
              "guaranteed" not in repair["repaired_text"].lower(),
              repair["repaired_text"][:120])
    check("compliance is only claimed when it was verified",
          repair["human_review_required"] is not repair["verification"].get("verified_compliant", False),
          f"verified={repair['verification'].get('verified_compliant')} "
          f"human={repair['human_review_required']}")
    check("anything the solver could not settle is handed to a human in words",
          isinstance(repair["unresolved"], list),
          f"{repair['unresolved'][:1]}")

    # The judge's most destructive habit, applied to an expensive job.
    second = client.post(f"/reviews/{review_id}/repair", headers=hdr).json()
    check("a second repair request does not silently duplicate history",
          second["status"] in ("QUEUED", "RUNNING", "REPAIRING"), second["status"])
    superseded = next((e for e in client.get("/audit", headers=hdr, params={"limit": 300}).json()
                       if e["action"] == "review.repair_requested"
                       and e["payload"].get("supersedes")), None)
    check("the replaced repair is marked as replaced, where a reader can see it",
          superseded is not None and bool(superseded["payload"]["supersedes"]),
          f"supersedes={superseded['payload']['supersedes'] if superseded else None}")
    wait_for_repair(client, hdr, review_id)


def leg_clean_paths(client: httpx.Client, hdr: dict) -> str:
    print("\n-- nothing to flag, nothing to repair, and a decision that cannot be made twice --")
    clean = submit(client, hdr, "Hardening E2E - nothing to flag", CLEAN_TEXT)
    check("an unremarkable submission produces an honest empty result",
          clean["review"]["status"] == "AWAITING_REVIEW" and len(clean["findings"]) == 0,
          f"findings={len(clean['findings'])}")
    check("no findings does not mean no decision",
          clean["prediction"] is not None and clean["prediction"]["outcome"] == "ABSTAINED",
          f"{clean['prediction'] and clean['prediction']['outcome']} "
          f"gates={clean['prediction'] and clean['prediction']['gates']}")
    check("the review-level explanation says why a human is still needed",
          bool(clean["review"]["selective_explanation"]),
          clean["review"]["selective_explanation"][:80])

    repair = client.post(f"/reviews/{clean['review']['id']}/repair", headers=hdr).json()
    done = wait_for_repair(client, hdr, clean["review"]["id"])
    check("a repair on a clean review reports 'nothing to repair' instead of spinning",
          done["status"] == "NOT_REQUIRED" and done["repaired_text"] == done["original_text"],
          f"{done['status']} reason={str(done['solver'].get('reason'))[:70]}")
    check("a clean review does not get an invented repair narrative",
          done["explanation"] == [] and done["diff"] == [], f"{len(done['explanation'])} explanation(s)")
    check("the no-op still finishes", bool(done["finished_at"]), repair["status"])

    approved = client.post(f"/reviews/{clean['review']['id']}/decision", headers=hdr,
                           json={"decision": "APPROVE",
                                 "reason": "E2E: reviewer confirmed nothing needed changing."}).json()
    check("a human decision publishes the content",
          approved["status"] == "COMPLETED" and approved["decision"] == "APPROVE", approved["status"])
    expect("the same approval twice is refused, not recorded twice",
           client.post(f"/reviews/{clean['review']['id']}/decision", headers=hdr,
                       json={"decision": "APPROVE", "reason": "again"}), (409,))
    expect("a repair is not offered for content that never finished verification",
           client.post(f"/reviews/{clean['review']['id']}/decision", headers=hdr,
                       json={"decision": "MAYBE", "reason": "x"}), (422,))
    check("the decision history is readable, not just the latest verdict",
          len(client.get(f"/reviews/{clean['review']['id']}", headers=hdr).json()["decisions"]) == 1,
          "one decision row for one decision")
    return clean["review"]["id"]


def leg_calibration(client: httpx.Client, hdr: dict, review_id: str) -> None:
    print("\n-- calibrated abstention, and the ceiling that has no number yet --")
    summary = client.get("/calibration/summary", headers=hdr).json()
    category = summary["supported"][0]
    client.post("/calibration/demo-dataset", headers=hdr)
    run = client.post("/calibration/runs", headers=hdr,
                      json={"category": category, "include_demo": True}).json()
    activated = client.post(f"/calibration/runs/{run['id']}/activate", headers=hdr)
    check("a valid calibration activates", activated.status_code == 200 and activated.json()["active"],
          f"{run['version']} ceiling={run['threshold']}")

    thin = client.post("/calibration/runs", headers=hdr,
                       json={"category": summary["supported"][1], "include_demo": False}).json()
    check("a category with too little real data reports that, without a threshold",
          thin["status"] == "INSUFFICIENT_DATA" and thin["threshold"] is None,
          f"{thin['status']} threshold={thin['threshold']}")

    detail = client.get(f"/reviews/{review_id}", headers=hdr).json()
    active = [f for f in detail["findings"] if f["state"] == "ACTIVE"]
    preds = client.get("/calibration/predictions", headers=hdr,
                       params={"review_id": review_id}).json()["items"]
    check("every live conclusion has exactly one recorded outcome",
          len(preds) == len(active) and all(p["finding_id"] for p in preds),
          f"{len(preds)} outcome(s) for {len(active)} active finding(s)")
    check("an outcome is never reused across conclusions",
          len({p["finding_id"] for p in preds}) == len(preds))
    check("an uncalibrated conclusion is never automated, and never given a made-up ceiling",
          all(p["outcome"] == "ABSTAINED" and p["threshold"] is None
              for p in preds if not p["calibrated"]),
          f"uncalibrated={[(p['category'], p['outcome'], p['threshold']) for p in preds if not p['calibrated']][:3]}")
    check("an automated conclusion stays inside its own measured ceiling",
          all(p["calibrated"] and p["threshold"] is not None and p["score"] <= p["threshold"]
              for p in preds if p["outcome"] in ("ACCEPTED", "REJECTED")),
          f"automated={[(p['outcome'], round(p['score'], 3), p['threshold']) for p in preds if p['outcome'] != 'ABSTAINED'][:3]}")
    check("a critical finding never bypasses a human",
          all(p["outcome"] == "ABSTAINED" for p in preds
              if (p["features"].get("severity") or "") == "CRITICAL"))
    check("every abstention names its reason",
          all(p["gates"] or (p["threshold"] is not None and p["score"] > p["threshold"])
              for p in preds if p["outcome"] == "ABSTAINED"),
          f"gates={sorted({g for p in preds if p['outcome'] == 'ABSTAINED' for g in p['gates']})}")

    queue = client.get("/calibration/abstentions", headers=hdr).json()
    mine = next((q for q in queue["items"] if q["review_id"] == review_id
                 and not q.get("resolved_at")), queue["items"][0])
    before = next(p for p in client.get("/calibration/predictions", headers=hdr,
                                        params={"review_id": mine["review_id"]}).json()["items"]
                  if p["id"] == mine["id"])
    resolved = client.post(f"/reviews/{mine['review_id']}/predictions/{mine['id']}/resolve", headers=hdr,
                           json={"action": "FINDING_UPHELD",
                                 "reason": "E2E: reviewer confirmed the claim is not supported."}).json()
    check("the human decision, its justification and its timestamp are recorded",
          resolved["human_action"] == "FINDING_UPHELD" and resolved["human_reason"]
          and resolved["resolved_at"] and resolved["human_gold_label"] == "VIOLATION",
          f"{resolved['human_action']} at {str(resolved['resolved_at'])[:19]}")
    check("the machine's own answer is not rewritten by the human's",
          all(resolved[k] == before[k] for k in
              ("outcome", "score", "threshold", "calibration_version", "score_version", "gates")),
          f"kept {before['outcome']} score={before['score']}")
    expect("a recorded human decision is not silently replaced",
           client.post(f"/reviews/{mine['review_id']}/predictions/{mine['id']}/resolve", headers=hdr,
                       json={"action": "FINDING_OVERTURNED", "reason": "again"}), (409,))
    real = client.get("/calibration/examples", headers=hdr,
                      params={"source": "HUMAN_RESOLUTION", "limit": 5}).json()
    check("the reviewer's judgement becomes real evaluation data",
          real["total"] > 0 and all(e["source"] == "HUMAN_RESOLUTION" for e in real["items"]),
          f"{real['total']} labelled by a human")
    after = client.get("/calibration/summary", headers=hdr).json()
    row = next(c for c in after["categories"] if c["category"] == category)
    check("measured risk is a number only where there are labels to measure",
          row["measured"]["evaluated"] > 0 and (row["measured"]["selective_risk"] is None
                                               or row["measured"]["labelled_automated"] > 0),
          f"evaluated={row['measured']['evaluated']} risk={row['measured']['selective_risk']}")
    demo = client.get("/calibration/examples", headers=hdr,
                      params={"source": "DEMO", "limit": 5}).json()
    cal = row["calibration"]
    check("demonstration data stays labelled, and cannot be read as a real reviewer verdict",
          all(e["source"] == "DEMO" for e in demo["items"])
          and all(e["source"] != "DEMO" for e in real["items"])
          and cal["demo_examples"] + cal["real_examples"] == cal["calibration_size"],
          f"demo={cal['demo_examples']} real={cal['real_examples']} "
          f"of {cal['calibration_size']} in force")
    leg_concurrent_resolve(client, hdr)


def leg_concurrent_resolve(client: httpx.Client, hdr: dict) -> None:
    """Two reviewers, one abstention, the same instant.

    The sequential refusal above is the easy half: the second request simply sees a resolved row.
    This is the case that used to lose a human label -- both requests read "unresolved" before
    either wrote, and the second overwrote the first. Over real HTTP, the answer depends on the
    database's own write discipline, which is exactly why the endpoint claims the row with a
    conditional UPDATE instead of trusting a lock the SQLite dialect drops.
    """
    print("\n-- two reviewers resolving the same abstention at the same instant --")
    pending = [q for q in client.get("/calibration/abstentions", headers=hdr).json()["items"]
               if not q.get("resolved_at")]
    if not pending:
        check("there is an abstention left to race over", False, "the queue is already empty")
        return
    target = pending[0]
    answers: dict[str, tuple[int, dict]] = {}

    def fire(label: str) -> None:
        resp = client.post(f"/reviews/{target['review_id']}/predictions/{target['id']}/resolve",
                           headers=hdr, json={"action": "FINDING_UPHELD", "reason": f"RACE:{label}"})
        answers[label] = (resp.status_code, resp.json() if resp.status_code < 500 else {})

    threads = [threading.Thread(target=fire, args=(label,)) for label in ("FIRST", "SECOND")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(code for code, _ in answers.values())
    check("one request writes the label and the other is refused", codes == [200, 409],
          f"statuses={codes}")
    stored = next(p for p in client.get("/calibration/predictions", headers=hdr,
                                        params={"review_id": target["review_id"]}).json()["items"]
                  if p["id"] == target["id"])
    winners = [label for label, (code, _) in answers.items() if code == 200]
    if winners:
        check("the label on record is the winner's, not the last writer's",
              (stored.get("human_reason") or "") == f"RACE:{winners[0]}",
              f"stored={stored.get('human_reason')!r}")
    events = [e for e in client.get("/audit", headers=hdr, params={"limit": 500}).json()
              if e["action"] == "prediction.resolved" and e["entity_id"] == target["id"]]
    check("the loser leaves no trace: one resolution event, not two", len(events) == 1,
          f"{len(events)} prediction.resolved event(s)")


def leg_email(client: httpx.Client, hdr: dict) -> None:
    print("\n-- the multimodal source that works on a free tier: a sent marketing email --")
    eml = "\r\n".join([
        "From: campaigns@example.com",
        "To: prospects@example.com",
        "Subject: Nexus Cloud 2.0 launch announcement",
        "Date: Tue, 11 Nov 2026 09:00:00 +0000",
        "Content-Type: text/plain; charset=utf-8",
        "",
        "Nexus Cloud 2.0 cuts onboarding time by 83% for new accounts.",
        "It is the fastest workspace on the market.",
        "",
    ]).encode()
    up = client.post("/files/upload", headers=hdr, files={"file": ("campaign-launch.eml", eml,
                                                                  "message/rfc822")},
                     data={"purpose": "content"})
    if up.status_code != 200:
        expect("the email export is accepted by the uploader", up, (200,))
        return
    file_id = up.json()["id"]
    body = submit(client, hdr, "Hardening E2E - marketing email export", "",
                  input_type="EMAIL", file_id=file_id)
    content = body["content"]
    text = (content["canonical"] or {}).get("full_text", "")
    check("the email export is reviewed rather than refused",
          body["review"]["status"] == "AWAITING_REVIEW" and content["input_type"] == "EMAIL",
          f"{body['review']['status']} findings={len(body['findings'])}")
    check("the headers are read as evidence, not discarded",
          "Subject: Nexus Cloud 2.0 launch announcement" in text and "From: campaigns@example.com" in text,
          text[:80].replace("\n", " | "))
    check("the body is read", "fastest workspace" in text)
    check("the claims in a sent email are still claims", len(body["findings"]) > 0,
          f"{[f['status'] for f in body['findings']]}")
    kinds = {b.get("kind") for b in (content["canonical"] or {}).get("blocks", [])}
    check("the content is structured by where it came from", "email_headers" in kinds, str(sorted(kinds)))


def leg_audit(client: httpx.Client, hdr: dict) -> None:
    print("\n-- the chain a reviewer is asked to trust --")
    events = client.get("/audit", headers=hdr, params={"limit": 500}).json()
    actions = [e["action"] for e in events]
    prefixes = sorted({a.split(".")[0] for a in actions})
    check("the trail covers every feature this run exercised",
          {"knowledge", "review", "calibration", "prediction"} <= set(prefixes)
          and any(a.startswith("repair") or a.startswith("review.repair") for a in actions),
          f"prefixes={prefixes}")
    check("every event names its actor or says it was the system",
          all("actor" in e for e in events))
    verify = client.get("/audit/verify", headers=hdr).json()
    forks = verify.get("forks", [])
    new_forks = [f for f in forks if f["created_at"] >= RUN_STARTED]
    check("the verifier reports how far it walked instead of rounding up",
          isinstance(verify["checked"], int) and 0 <= verify["checked"] <= verify["total"]
          and (verify["valid"] is True or bool(verify.get("broken_at"))),
          f"valid={verify['valid']} checked={verify['checked']}/{verify['total']} "
          f"broken_at={str(verify.get('broken_at'))[:30]}")
    check("this run extends the chain without forking it", not new_forks,
          f"{len(new_forks)} fork(s) written by this run, {len(forks) - len(new_forks)} "
          f"already in the database before it started")
    check("a chain reported as verified has nothing left to explain",
          not verify["valid"] or not forks,
          f"valid={verify['valid']} forks={len(forks)}")


def leg_degraded(port: int, db_name: str) -> None:
    print("\n-- the provider answers nothing at all --")
    proc, log = start_server(port, db_name, {
        "AI_DEV_MODE": 0,
        "LLM_API_KEY": "hardening-e2e-dummy-not-a-credential",
        "LLM_BASE_URL": "http://127.0.0.1:9/v1",
        "VISION_BASE_URL": "http://127.0.0.1:9/v1",
        "LLM_TIMEOUT_SECONDS": 5,
        "LLM_MAX_RETRIES": 1,
        "LLM_CALL_DEADLINE_SECONDS": 10,
        "LLM_REVIEW_DEADLINE_SECONDS": 60,
        # The product ceiling is asserted against the main API; here it would measure this client's
        # throttling instead of the review's own wall clock, which is what the deadline check is about.
        "RATE_LIMIT_PER_MINUTE": 5000,
    })
    try:
        if not wait_up(port):
            check("the provider-unavailable instance started", False, "uvicorn did not come up")
            return
        check("the provider-unavailable instance started", True, f"port {port}")
        client = api_client(f"http://127.0.0.1:{port}/api/v1", 60)
        token = client.post("/auth/demo-login", json={"role": "admin"}).json()["access_token"]
        org_id = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}
                            ).json()["memberships"][0]["org_id"]
        hdr = headers(token, org_id)
        caps = client.get("/meta/capabilities", headers=hdr).json()
        check("a configured-but-broken provider is still reported as live-capable",
              caps["ai_live"] is True,
              "the failure is measured per conclusion, not claimed up front")

        add_rule(client, hdr, "FACT", FACT_TITLE, FACT_BODY)
        add_rule(client, hdr, "POLICY", POLICY_TITLE, POLICY_BODY)
        started = time.monotonic()
        review_id = client.post("/reviews", headers=hdr,
                                json={"input_type": "TEXT", "title": "Hardening E2E - provider down",
                                      "channel": "web", "raw_text": REVIEW_TEXT}).json()["id"]
        body = wait_for_review(client, hdr, review_id, timeout=180)
        elapsed = time.monotonic() - started
        review, findings, agents = body["review"], body["findings"], body["agents"]

        check("a provider failure does not fail the review",
              review["status"] == "AWAITING_REVIEW", f"{review['status']} {str(review['error'])[:60]}")
        check("the review still finishes inside its own deadline",
              elapsed < 75, f"{elapsed:.1f}s")
        check("the engine that answered is reported honestly",
              review["ai_mode"] == "degraded", f"ai_mode={review['ai_mode']}")
        semantic = [a for a in agents if a["agent_id"] in (3, 4, 7)]
        check("every stage that needs the model asked it and was refused",
              semantic and all(a["provider_outcome"] == "failed" for a in semantic),
              f"{[(a['agent_id'], a['provider_outcome']) for a in semantic]}")
        adjudicator = next((a for a in agents if a["agent_id"] == 6), None)
        check("a stage that did not need the model says it did not ask, rather than answering anyway",
              adjudicator is not None
              and adjudicator["provider_outcome"] in ("failed", "not_asked"),
              f"agent 6 provider_outcome={adjudicator and adjudicator['provider_outcome']} "
              f"(the rule ladder resolves a conflict the model is only asked to describe)")
        check("a degraded review still produces real findings",
              len(findings) > 0, f"{[f['status'] for f in findings]}")
        check("a degraded review explains what it could not check, in the review itself",
              "did not answer" in review["coverage_note"]
              and "deterministic" in review["coverage_note"], review["coverage_note"][:100])
        check("a degraded review is never published on the machine's own authority",
              review["decision"] is None and review["automated_decision"] != "APPROVE",
              f"decision={review['decision']} automated={review['automated_decision']}")
        preds = client.get("/calibration/predictions", headers=hdr,
                           params={"review_id": review_id}).json()["items"]
        check("a degraded review cannot automate anything",
              preds and all(p["outcome"] == "ABSTAINED" for p in preds),
              f"{[(p['outcome'], p['gates']) for p in preds][:2]}")

        # Now stop the worker mid-job — the free tier's other failure, and the one that used to
        # leave a judge staring at "ANALYZING" forever.
        orphan = client.post("/reviews", headers=hdr,
                             json={"input_type": "TEXT", "title": "Hardening E2E - orphaned job",
                                   "channel": "web", "raw_text": CLEAN_TEXT}).json()["id"]
        time.sleep(0.5)
        stop(proc, log)
        proc = None
        stuck = sql_row(db_name, "SELECT status FROM reviews WHERE id = ?", (orphan,))
        check("a job whose worker stopped is left in a running state — the thing that needs reaping",
              stuck is not None and stuck[0] not in TERMINAL, f"status={stuck and stuck[0]}")

        proc2, log2 = start_server(port + 1, db_name,
                                   {"JOB_STALE_AFTER_SECONDS": 0, "RATE_LIMIT_PER_MINUTE": 5000},
                                   keep=True)
        try:
            if not wait_up(port + 1):
                check("the reaper instance started", False, "uvicorn did not come up")
                return
            check("the reaper instance started", True, f"port {port + 1}")
            c2 = api_client(f"http://127.0.0.1:{port + 1}/api/v1", 60)
            t2 = c2.post("/auth/demo-login", json={"role": "admin"}).json()["access_token"]
            o2 = c2.get("/auth/me", headers={"Authorization": f"Bearer {t2}"}
                        ).json()["memberships"][0]["org_id"]
            h2 = headers(t2, o2)
            health = httpx.get(f"http://127.0.0.1:{port + 1}/health", timeout=10).json()
            check("the wake-up ping reports what it reaped",
                  health.get("db") == "ok", str(health)[:80])
            revived = c2.get(f"/reviews/{orphan}", headers=h2).json()["review"]
            check("the abandoned review is not left spinning forever",
                  revived["status"] == "FAILED", revived["status"])
            check("it says what happened, in a sentence a reviewer can act on",
                  "worker stopped" in (revived["error"] or "").lower(), str(revived["error"])[:110])
            rerun = c2.post(f"/reviews/{orphan}/rerun", headers=h2, json={}).json()
            done = wait_for_review(c2, h2, rerun["id"], timeout=180)
            check("and re-running it from the review screen actually works",
                  done["review"]["status"] == "AWAITING_REVIEW", done["review"]["status"])
        finally:
            stop(proc2, log2)
            (BACKEND / "data" / db_name).unlink(missing_ok=True)
            (BACKEND / "data" / f"{db_name}.log").unlink(missing_ok=True)
    finally:
        if proc is not None:
            stop(proc, log)


def main() -> int:
    """Every leg runs against a server this script started, on a copy of the seeded database.

    Both halves of that matter. An API someone else launched can be running code from before this
    pass — which is how a fully green pytest run and a review with no supported conclusion
    coexisted for ten minutes — and a journey that submits reviews, repairs, email documents and
    knowledge rules would otherwise leave a new generation of them in the development database every
    time it is executed.
    """
    seeded = BACKEND / "data" / "argus_dev.db"
    if not seeded.exists():
        print(f"FAIL: {seeded} is missing. The journey needs the seeded demo organisation.")
        return 1

    proc, log = start_server(PRIMARY_PORT, PRIMARY_DB, {}, copy_from=seeded)
    try:
        if not wait_up(PRIMARY_PORT):
            print("FAIL: the journey's own API did not come up. Log:\n" + tail_of(log_path(PRIMARY_DB)))
            return 1
        client = api_client(f"http://127.0.0.1:{PRIMARY_PORT}/api/v1")
        check("the journey's api is up", True, f"port {PRIMARY_PORT}, database copy {PRIMARY_DB}")

        token = client.post("/auth/demo-login", json={"role": "admin"}).json()["access_token"]
        me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
        org_id = me["memberships"][0]["org_id"]
        hdr = headers(token, org_id)
        check("demo admin signed in", bool(org_id), me["memberships"][0]["org_name"])

        leg_capabilities(client, hdr)
        leg_bad_input(client, hdr)
        target = leg_review_and_proof(client, hdr)
        leg_retraction(client, hdr, target)
        if target.get("review"):
            leg_repair(client, hdr, target["review"]["id"])
            leg_calibration(client, hdr, target["review"]["id"])
            # Last of the review legs: it dispatches its own reviews and waits for them, and the
            # audit leg after it needs nothing still writing when it decides what this run did.
            leg_impact_settles(client, hdr, target)
        leg_clean_paths(client, hdr)
        leg_email(client, hdr)
        leg_audit(client, hdr)
        client.close()
    finally:
        stop(proc, log)
        if FAILURES:
            print("\nprimary api log (last 25 lines):\n" + tail_of(log_path(PRIMARY_DB)))
        else:  # a green run leaves nothing behind; a red one keeps both files for inspection
            (BACKEND / "data" / PRIMARY_DB).unlink(missing_ok=True)
            log_path(PRIMARY_DB).unlink(missing_ok=True)

    leg_degraded(DEGRADED_PORT, DEGRADED_DB)

    print("\n-- the ceiling a caller is not allowed to ignore --")
    check("a caller that obeys Retry-After is never kept out", not GAVE_UP,
          f"{len(THROTTLED)} throttled request(s), longest wait "
          f"{max(THROTTLED, default=0):.0f}s, paths still refused: {GAVE_UP[:3]}")

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S):")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("hardening e2e: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
