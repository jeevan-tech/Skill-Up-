"""Gap-to-Offer roadmap (14 days) and the Verified Talent Passport."""
import hashlib
import json
import re
from datetime import datetime, timezone
from itertools import cycle

from .errors import ApiError
from .profile import AXES, AXIS_LABELS, STAFF_BAR

ROADMAP_DAYS = 14
TASKS_PER_DAY = 3
PASSPORT_MIN_EVALUATIONS = 3
PASSPORT_MIN_AXES = 3
_ITEM_KEY = re.compile(r"^d(\d{1,2})t(\d)$")


def lagging_axes(skill_scores: dict, limit: int = 3) -> list[dict]:
    ordered = sorted(AXES, key=lambda a: skill_scores[a])
    return [
        {"axis": a, "label": AXIS_LABELS[a], "score": skill_scores[a], "gap": max(0, STAFF_BAR - skill_scores[a])}
        for a in ordered[:limit]
    ]


def build_roadmap(board_items: list[dict], skill_scores: dict) -> list[dict]:
    """Return a fixed-shape plan: 14 days with 3 tasks each. Open board items come first."""
    work = []
    for item in board_items:
        if item["column_state"] == "critical":
            work.append({"kind": "fix", "label": f"Fix: {item['title']}"})
    for item in board_items:
        if item["column_state"] == "improve":
            work.append({"kind": "improve", "label": f"Work on: {item['title']}"})
    for lag in lagging_axes(skill_scores):
        work.append({"kind": "drill", "axis": lag["axis"],
                     "label": f"Drill {lag['label']} until it reaches {STAFF_BAR} (gap {lag['gap']})"})

    total = ROADMAP_DAYS * TASKS_PER_DAY
    axes_cycle = cycle([lag["axis"] for lag in lagging_axes(skill_scores)] or list(AXES))
    filler_templates = [
        lambda: {"kind": "drill", "axis": next(axes_cycle), "label": "Timed drill, 3 questions"},
        lambda: {"kind": "review", "label": "Rewrite your 3 lowest-scoring answers with a number and a trade-off"},
        lambda: {"kind": "mock", "label": "Full mock: one question from each weak axis, scored"},
    ]
    filler_index = 0
    while len(work) < total:
        work.append(filler_templates[filler_index % len(filler_templates)]())
        filler_index += 1

    days = []
    for day in range(1, ROADMAP_DAYS + 1):
        start = (day - 1) * TASKS_PER_DAY
        tasks = []
        for slot, item in enumerate(work[start:start + TASKS_PER_DAY]):
            tasks.append({"key": f"d{day}t{slot}", **item})
        days.append({"day": day, "tasks": tasks})
    return days


def roadmap_payload(conn, user_id: str, board_items: list[dict], skill_scores: dict) -> dict:
    days = build_roadmap(board_items, skill_scores)
    progress = {r["item_key"]: bool(r["done"]) for r in conn.execute(
        "SELECT item_key, done FROM roadmap_progress WHERE user_id = ?", (user_id,))}
    total = sum(len(d["tasks"]) for d in days)
    done = sum(1 for d in days for t in d["tasks"] if progress.get(t["key"]))
    return {"days": days, "progress": progress, "total": total, "done": done}


def set_progress(conn, user_id: str, item_key: str, done: bool) -> None:
    if not isinstance(item_key, str) or not _ITEM_KEY.match(item_key):
        raise ApiError(400, "Unknown roadmap item.")
    day, slot = _ITEM_KEY.match(item_key).groups()
    if not (1 <= int(day) <= ROADMAP_DAYS and 0 <= int(slot) < TASKS_PER_DAY):
        raise ApiError(400, "Unknown roadmap item.")
    conn.execute(
        """INSERT INTO roadmap_progress (user_id, item_key, done) VALUES (?, ?, ?)
           ON CONFLICT(user_id, item_key) DO UPDATE SET done = excluded.done""",
        (user_id, item_key, 1 if done else 0),
    )


# ---- Passport -------------------------------------------------------------

def passport_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def passport_eligibility(skill_scores: dict, readiness: int, evaluations: int) -> dict:
    at_bar = [a for a in AXES if skill_scores[a] >= STAFF_BAR]
    reasons = []
    if evaluations < PASSPORT_MIN_EVALUATIONS:
        reasons.append(f"Answer at least {PASSPORT_MIN_EVALUATIONS} interview questions ({evaluations} so far).")
    if len(at_bar) < PASSPORT_MIN_AXES:
        reasons.append(f"Reach {STAFF_BAR}+ on at least {PASSPORT_MIN_AXES} axes ({len(at_bar)} so far).")
    if readiness < STAFF_BAR:
        reasons.append(f"Raise your Digital Readiness Index to {STAFF_BAR} ({readiness} now).")
    return {"eligible": not reasons, "reasons": reasons, "axes_at_bar": at_bar}


def build_passport_payload(name: str, track_label: str, skill_scores: dict, readiness: int,
                           evaluations: int, now: datetime | None = None) -> dict:
    issued = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat()
    return {
        "version": 1,
        "holder": name,
        "track": track_label,
        "readiness_index": readiness,
        "skill_scores": {a: skill_scores[a] for a in AXES},
        "answers_evaluated": evaluations,
        "staff_bar": STAFF_BAR,
        "issued_at": issued,
    }
