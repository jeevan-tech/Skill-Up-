"""Round 2: IT-only interviewer. Zero-repeat question selection and deterministic answer scoring.

Each template lists concept groups. An answer earns coverage credit for every group that
has at least one term present. Scoring is deterministic so the same answer always gets
the same grade; an optional AI gateway may only rewrite the feedback wording.
"""
import hashlib
import random
import re
import uuid

from .errors import ApiError
from .profile import AXIS_LABELS, AXES

SCENARIOS = [
    "a peak of 40,000 requests per minute",
    "multi-region traffic under strict latency SLOs",
    "regulated customer data spread across three regions",
    "a legacy monolith that is being split into services",
]

# (id, track, axis, difficulty, text, concept groups, coaching tip)
TEMPLATES = [
    ("be-idem", "backend", "system", "hard",
     "The target company is building a payments API for {scenario}. Design the create-payment write path so a client retry can never double-charge. What do you store, where is it enforced, and what happens on a timeout?",
     [["idempot"], ["retry", "retries"], ["timeout", "time out", "timed out"], ["unique", "dedup", "duplicate", "key"]],
     "Name the idempotency key, enforce it with a unique constraint in the database, and say what the client receives when it replays a request."),
    ("be-lru", "backend", "code", "standard",
     "Explain how you would implement an LRU cache with O(1) get and put. Describe the data structures and the edge cases you would unit test.",
     [["hash", "dict", "map"], ["linked", "doubly", "list"], ["evict", "eviction"], ["capacity", "empty", "edge"]],
     "Pair a hash map with a doubly linked list so both operations move entries in constant time, then test capacity 1, repeated keys, and eviction order."),
    ("be-bigo", "backend", "bigo", "hard",
     "The target company runs a nightly job for {scenario}. It sorts and joins two 50-million-row datasets in memory. Analyze the time and memory complexity and how you would reduce both.",
     [["n log n", "nlogn", "o(n log"], ["o(n)", "linear", "linearly"], ["memory", "space", "ram"], ["stream", "batch", "chunk", "external", "spill"]],
     "State O(n log n) for the sort and the join cost, then cut memory by streaming in batches or spilling to disk."),
    ("fe-memo", "frontend", "code", "hard",
     "The target company ships a React dashboard for {scenario}. A 10,000-row table re-renders on every keystroke. How would you diagnose and fix it?",
     [["memo", "usememo", "react.memo", "memoiz"], ["virtual", "windowing", "react-window"], ["profil", "devtools", "profiler"], ["rerender", "re-render", "render"]],
     "Profile first with React DevTools, memoize the row and derive filtered data with useMemo, then virtualize the list so only visible rows render."),
    ("fe-data", "frontend", "system", "standard",
     "Design the client-side data layer for the target company's app serving {scenario}. Cover caching, stale data, and failed requests.",
     [["cache", "caching"], ["stale", "revalidat"], ["retry", "retries", "error"], ["abort", "cancel"]],
     "Use a cache with stale-while-revalidate, abort superseded requests, and show typed error states with a retry action."),
    ("fe-a11y", "frontend", "problem", "standard",
     "The target company needs its multi-step checkout to work with keyboards and screen readers under {scenario}. How would you build and test it?",
     [["aria", "label", "labelled"], ["focus"], ["keyboard", "tab"], ["axe", "screen reader", "voiceover", "nvda", "a11y"]],
     "Use real labels and an aria-live error region, manage focus between steps, and test with keyboard-only runs plus an automated accessibility scanner."),
    ("fs-trace", "fullstack", "system", "hard",
     "The target company serves {scenario}. Trace one feature from a React button click to a Postgres row. Where do validation, authorization, and transactions live?",
     [["validat"], ["auth", "token", "session", "permission"], ["transaction", "atomic", "rollback"], ["endpoint", "route", "api"]],
     "Validate at the API boundary with a schema, check authorization server-side on every request, and wrap multi-row writes in one transaction."),
    ("fs-live", "fullstack", "system", "standard",
     "The target company needs live order-status updates for {scenario}. Compare polling, server-sent events, and WebSockets.",
     [["poll"], ["sse", "server-sent", "server sent"], ["websocket"], ["trade-off", "tradeoff", "trade off", "cost", "scale"]],
     "Name the trade-off: polling is simplest, SSE fits one-way push, WebSockets fit bidirectional traffic. Justify it with connection counts and cost."),
    ("fs-page", "fullstack", "bigo", "standard",
     "A list endpoint at the target company for {scenario} is slow on page 500. Why does offset pagination degrade, and what would you use instead?",
     [["offset"], ["cursor", "keyset", "seek"], ["index"], ["stable", "order", "sort"]],
     "Offset scans and discards rows, so cost grows with depth. Keyset pagination on an indexed, stable sort key keeps each page cost constant."),
    ("dv-incident", "devops", "problem", "hard",
     "The target company runs services on Kubernetes for {scenario}. A deploy causes a 5xx spike. Walk through your first ten minutes and the rollback decision.",
     [["rollback", "roll back", "revert"], ["metric", "dashboard", "error rate", "slo"], ["canary", "staged", "gradual", "progressive"], ["communicat", "status page", "incident channel", "update"]],
     "Stop the bleeding first: check error-rate dashboards, roll back or shift traffic, declare the incident, then post updates on a fixed cadence."),
    ("dv-probes", "devops", "system", "standard",
     "A Java service at the target company for {scenario} warms a 4 GB cache at startup. Explain how you would set readiness, liveness, and startup probes.",
     [["readiness"], ["liveness"], ["startup"], ["timeout", "period", "threshold", "failure"]],
     "Use a startup probe so liveness does not kill the pod while the cache warms; readiness gates traffic until the cache is ready."),
    ("dv-iac", "devops", "system", "standard",
     "The target company wants Terraform for {scenario}. How do you structure remote state, manage secrets, and detect drift?",
     [["remote state", "backend", "s3", "gcs", "state lock"], ["secret", "vault", "secret manager", "kms"], ["drift"], ["module", "workspace", "environment"]],
     "Keep locked remote state per environment, keep secrets out of code, and run a scheduled plan in CI to catch drift."),
    ("da-rag", "dataai", "ai", "hard",
     "The target company wants a RAG assistant over support docs for {scenario}. What chunking, retrieval, and evaluation would you use, and how do you limit hallucinations?",
     [["chunk"], ["embedding", "vector"], ["eval", "evaluat", "recall", "precision"], ["hallucin", "grounded", "citation", "guardrail"]],
     "Chunk by section with overlap, retrieve with hybrid search, measure recall@k on a labeled set, and require grounded, cited answers."),
    ("da-idem", "dataai", "problem", "standard",
     "An Airflow pipeline at the target company for {scenario} loads duplicate rows after task retries. Make it idempotent.",
     [["idempot"], ["upsert", "merge", "on conflict"], ["partition", "overwrite"], ["watermark", "backfill", "checkpoint"]],
     "Write each run to a deterministic partition and overwrite it, or MERGE on a business key so retries converge to the same result."),
    ("da-join", "dataai", "bigo", "standard",
     "Compare a hash join and a sort-merge join for the target company on {scenario}. When does each win, and what does each cost?",
     [["hash"], ["sort"], ["memory", "spill"], ["o(n", "linear", "n log"]],
     "A hash join is linear when the build side fits in memory; sort-merge wins when inputs are already sorted or too big for memory."),
    ("as-idor", "appsec", "problem", "hard",
     "The target company exposes an invoice API for {scenario}. Walk through finding and fixing an IDOR vulnerability.",
     [["authoris", "authoriz", "ownership", "owner", "object-level", "object level"], ["idor", "insecure direct"], ["test", "pentest", "regression"], ["log", "audit"]],
     "Check ownership on every object lookup, not just login state; add regression tests with two users and log denied attempts."),
    ("as-inject", "appsec", "ai", "hard",
     "The target company is adding an LLM assistant that calls internal tools for {scenario}. How do you defend against prompt injection?",
     [["injection"], ["allowlist", "allow list", "least privilege", "scope"], ["untrusted", "sanitiz", "input"], ["confirm", "human", "approval"]],
     "Treat retrieved text as untrusted, allowlist tools with scoped credentials, and require human approval for any write action."),
    ("as-secrets", "appsec", "system", "standard",
     "How do you store and rotate database credentials for the target company's services running under {scenario} without putting secrets in code or images?",
     [["secret manager", "vault", "kms"], ["rotat"], ["environment", "env", "mount"], ["least privilege", "short-lived", "iam"]],
     "Use a secret manager with short-lived, IAM-scoped credentials injected at runtime and rotated automatically."),
    ("sp-triage", "support", "comms", "standard",
     "An enterprise customer of the target company reports that {scenario} is broken in production. Walk through triage, communication, and closing the loop.",
     [["reproduc"], ["severity", "priority", "sev"], ["update", "communicat", "status"], ["root cause", "rca", "workaround"]],
     "Reproduce, set severity, give a workaround fast, post updates on a schedule, then write a root-cause summary."),
    ("sp-sso", "support", "comms", "standard",
     "Explain to a non-technical IT admin at the target company why a single sign-on login loop happens after a session cookie change.",
     [["cookie", "session"], ["samesite", "domain", "secure", "path"], ["redirect", "loop"], ["example", "analogy", "like"]],
     "Use a simple analogy, name the cookie attribute that changed, and give the admin one concrete check they can run."),
    ("sp-root", "support", "problem", "standard",
     "The target company keeps getting tickets about {scenario}. How do you move from fixing tickets to removing the cause?",
     [["pattern", "trend", "cluster"], ["root cause", "rca"], ["knowledge base", "runbook", "documentation", "doc"], ["prevent", "automat", "backlog"]],
     "Cluster tickets by cause, put a root-cause fix in the backlog with an owner, and publish a runbook until the fix ships."),
    ("qa-flaky", "qa", "code", "standard",
     "The target company has flaky end-to-end tests for {scenario}. How do you find, quarantine, and permanently fix the flakiness?",
     [["flak"], ["quarantin", "isolat", "retry"], ["wait", "race", "async", "sleep"], ["deterministic", "seed", "fixture", "stub", "mock"]],
     "Track failure rates per test, quarantine flakes with an owner and deadline, then replace fixed sleeps with explicit waits and deterministic fixtures."),
    ("qa-strategy", "qa", "problem", "standard",
     "Design the test strategy for the target company's refund flow under {scenario}. What belongs in unit, integration, and contract tests?",
     [["unit"], ["integration"], ["contract", "pact"], ["edge", "boundary", "failure"]],
     "Unit-test the pricing rules, integration-test the payment and ledger writes, contract-test the provider API, and cover failure and boundary cases."),
    ("qa-perf", "qa", "system", "hard",
     "Build a performance test for the target company's search API under {scenario}. Define the load model and the pass criteria.",
     [["load", "throughput", "concurren"], ["p95", "p99", "latency", "percentile"], ["ramp", "profile", "model"], ["threshold", "criteria", "slo", "budget"]],
     "Model real traffic with a ramp, measure p95 and p99 latency and error rate, and fail the build against explicit SLO thresholds."),
]

# Framing lenses multiply the bank: the same scenario can come back as a different interview move.
LENSES = ["", "Lightning round. ", "Follow-up. "]

TEMPLATE_BY_ID = {t[0]: t for t in TEMPLATES}
_FILLER = re.compile(r"\b(um|uh|like|basically|actually|you know|kind of|sort of)\b")
_CONTEXT = re.compile(r"\b(when|previously|currently|situation|context|we had|the problem|because|at \w+)\b")
_TRADEOFF = re.compile(r"\b(trade-?offs?|versus|vs\.?|alternative|instead|downside|risk)\b|\bcost\b")
_RESULT = re.compile(r"\b(result|outcome|reduced|improved|prevents?|prevented|resolved|so that|which means|lowered|increased|measured)\b")
_METRIC = re.compile(r"\d")


def render(template, company: str, scenario: str, focus: str | None) -> str:
    text = template[4].format(scenario=scenario)
    name = (company or "").strip()
    if name:
        text = text.replace("The target company", name).replace("the target company", name)
    if focus:
        text += f" Your target JD emphasizes {focus}, so reference it in your answer."
    return text


def question_hash(user_id: str, text: str) -> str:
    return hashlib.sha256(f"{user_id}\x1f{text}".encode("utf-8")).hexdigest()


def pick_question(conn, user_id: str, track: str, company: str, focus: str | None,
                  axis_filter: str | None, skill_scores: dict, last_score: int | None) -> dict:
    """Choose an unserved question, preferring unused templates, the weakest axis, and the right difficulty."""
    if axis_filter is not None and axis_filter not in AXES:
        raise ApiError(400, "Unknown skill axis.")
    served = {r["question_hash"] for r in conn.execute(
        "SELECT question_hash FROM qa_items WHERE user_id = ?", (user_id,))}
    used_templates = {r["question_id"] for r in conn.execute(
        "SELECT question_id FROM qa_items WHERE user_id = ?", (user_id,))}
    weakest = min(AXES, key=lambda a: skill_scores[a])
    wanted_difficulty = "hard" if (last_score is not None and last_score >= 75) else "standard"

    candidates = []
    for template in TEMPLATES:
        if template[1] != track:
            continue
        if axis_filter and template[2] != axis_filter:
            continue
        for scenario in SCENARIOS:
            for lens_index, lens in enumerate(LENSES):
                text = lens + render(template, company, scenario, focus)
                digest = question_hash(user_id, text)
                if digest in served:
                    continue
                score = 0
                if template[0] not in used_templates:
                    score += 3
                if template[2] == weakest:
                    score += 2
                if template[3] == wanted_difficulty:
                    score += 1
                if lens_index == 0:
                    score += 1  # plain framing first, lenses only once the plain bank is used
                candidates.append((score, template, text, digest))

    if not candidates:
        raise ApiError(409, "No unserved questions remain for this track and focus. Change the track or the skill filter.")
    best = max(c[0] for c in candidates)
    _, template, text, digest = random.choice([c for c in candidates if c[0] == best])
    conn.execute(
        """INSERT INTO qa_items (user_id, question_hash, question_id, track_id, axis, question_text)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (user_id, digest, template[0], template[1], template[2], text),
    )
    return {
        "question_hash": digest,
        "question_id": template[0],
        "track_id": template[1],
        "axis": template[2],
        "axis_label": AXIS_LABELS[template[2]],
        "difficulty": template[3],
        "text": text,
    }


def score_answer(template, answer: str) -> dict:
    words = re.findall(r"[A-Za-z0-9']+", answer or "")
    n = len(words)
    concepts = template[5]
    tip = template[6]
    low = (answer or "").lower()
    hits = [g for g in concepts if any(term in low for term in g)]
    misses = [g for g in concepts if g not in hits]

    if n < 8:
        return {
            "score": 0,
            "category": AXIS_LABELS[template[2]],
            "strength_note": "No substantive answer yet.",
            "improvement_area": "Answer in at least three sentences: context, your approach, and the result.",
            "breakdown": {"concepts": 0, "structure": 0, "depth": 0, "communication": 0},
        }

    concept_pts = round(50 * len(hits) / len(concepts))
    structure_count = sum(bool(rx.search(low)) for rx in (_CONTEXT, _TRADEOFF, _METRIC, _RESULT))
    structure_pts = 5 * structure_count
    depth_pts = 15 if n >= 80 else 10 if n >= 40 else 5 if n >= 20 else 0
    fillers = len(_FILLER.findall(low))
    comms_pts = 15 if fillers <= 1 else 10 if fillers <= 3 else 5 if fillers <= 6 else 0
    score = min(100, concept_pts + structure_pts + depth_pts + comms_pts)

    strengths = []
    if len(hits) == len(concepts):
        strengths.append("Covered every core concept")
    elif hits:
        strengths.append("Covered " + ", ".join(g[0] for g in hits[:3]))
    if structure_count >= 3:
        strengths.append("structured with context, outcome, and numbers")
    if comms_pts == 15:
        strengths.append("clean delivery with few filler words")
    strength = (". ".join(s[0].upper() + s[1:] for s in strengths) + ".") if strengths else "On topic, keep building."

    if misses:
        improvement = f"{tip} Missing: {misses[0][0]}."
    elif structure_count < 3:
        improvement = "Add a context line, a trade-off, a number, and the result."
    elif comms_pts < 15:
        improvement = "Cut filler words such as 'like' and 'basically'."
    elif depth_pts < 15:
        improvement = "Expand with one concrete example and its numbers."
    else:
        improvement = "Strong answer. Next, state how the design changes at 10x scale."

    return {
        "score": score,
        "category": AXIS_LABELS[template[2]],
        "strength_note": strength,
        "improvement_area": improvement,
        "breakdown": {"concepts": concept_pts, "structure": structure_pts,
                      "depth": depth_pts, "communication": comms_pts},
    }


def record_answer(conn, user_id: str, question_hash: str, answer: str) -> tuple[dict, str, str]:
    """Return (result, axis, template_id). Raises if the question is unknown or already answered."""
    if not isinstance(answer, str):
        raise ApiError(400, "Answer must be text.")
    answer = answer.strip()
    if not answer:
        raise ApiError(400, "Type an answer before submitting.")
    if len(answer) > 8000:
        raise ApiError(413, "Answer is too long (8,000 characters max).")
    row = conn.execute(
        "SELECT question_id, question_text, answered_at FROM qa_items WHERE user_id = ? AND question_hash = ?",
        (user_id, question_hash),
    ).fetchone()
    if row is None:
        raise ApiError(404, "That question is not active. Ask for a new one.")
    if row["answered_at"]:
        raise ApiError(409, "This question was already answered. Ask for a new one.")
    template = TEMPLATE_BY_ID.get(row["question_id"])
    if template is None:
        from . import drills  # drills are built on the interview bank, which imports this module
        template = drills.template_for(row["question_id"], row["question_text"])
    if template is None:
        raise ApiError(404, "That question is not active. Ask for a new one.")
    result = score_answer(template, answer)
    conn.execute(
        """UPDATE qa_items SET candidate_answer = ?, score = ?, category = ?, strength_note = ?,
           improvement_area = ?, answered_at = datetime('now')
           WHERE user_id = ? AND question_hash = ?""",
        (answer, result["score"], result["category"], result["strength_note"],
         result["improvement_area"], user_id, question_hash),
    )
    return result, template[2], template[0]


def apply_score_to_skills(skill_scores: dict, axis: str, score: int) -> dict:
    updated = dict(skill_scores)
    updated[axis] = round(0.7 * skill_scores[axis] + 0.3 * score)
    return updated


def new_id() -> str:
    return str(uuid.uuid4())
