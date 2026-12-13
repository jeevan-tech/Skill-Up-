"""Practice drills built from the candidate's own resume and the job they want, not a fixed track.

Targets come from what is known about this candidate, most useful first:
1. what their last interview showed: topics they answered weakly, and job requirements they never mentioned;
2. requirements in the job description that their resume does not show (gap drills, then deeper ones);
3. requirements their resume does claim, which an interviewer will test (technical, design, troubleshooting);
4. the skill area their last interview scored lowest (coding, design, communication).

Each drill is asked at a level that moves with the candidate: up a level after a strong answer on the same target,
down after a weak one, exactly as in the interview. Questions come from the interview bank and are scored with the
same rubric. A drill's question id carries everything needed to score it later ("drill|kind|level|topic"), so
nothing new is stored beyond the usual practice question record.
"""
import json
import re

from . import rounds
from .errors import ApiError
from .interview import question_hash
from .profile import AXIS_LABELS

KINDS = ("technical", "gap", "design", "scenario", "resume", "coding", "behavioral")
MAX_TARGETS = 8
WEAK_SCORE = 60
SQL_RE = re.compile(r"\b(sql|postgres(ql)?|mysql|sqlite|oracle|database|databases|data warehouse|bigquery|snowflake|"
                    r"redshift|query|queries|etl|dbt|data engineer)", re.I)
CODING_RE = re.compile(r"\b(engineer|developer|sde|swe|programmer|software|backend|back-end|frontend|front-end|"
                       r"full[- ]stack)\b", re.I)
REASONS = {
    "weak": "You found this hard in your last interview",
    "unmentioned": "The job asks for it and you didn't mention it in your last interview",
    "missing": "The job asks for it and your resume doesn't show it",
    "claimed": "On your resume and in the job: expect to be tested on it",
    "axis": "Your lowest-scoring area in your last interview",
}
TITLES = {"team": "Working with others", "algorithms": "Algorithms and data structures"}
KIND_LABELS = {
    "technical": "Technical depth", "gap": "Closing a gap", "design": "System design", "scenario": "Troubleshooting",
    "resume": "Your experience", "coding": "Coding", "behavioral": "Behavioural",
}


def _latest_audit(conn, user_id: str):
    return conn.execute(
        """SELECT id, company, role, jd_text, resume_text, missing_keywords_json, matched_keywords_json, created_at
           FROM resume_audits WHERE user_id = ? ORDER BY created_at DESC LIMIT 1""", (user_id,)).fetchone()


def _keywords(raw: str) -> list[str]:
    try:
        values = json.loads(raw or "[]")
    except ValueError:
        return []
    out = []
    for value in values:
        term = value if isinstance(value, str) else (value or {}).get("keyword") or (value or {}).get("term")
        if isinstance(term, str) and term.strip() and term.strip().lower() not in {t.lower() for t in out}:
            out.append(term.strip())
    return out


def _last_round(conn, user_id: str):
    return conn.execute(
        """SELECT id, company, role, jd_text, resume_text, summary_json, completed_at FROM interview_rounds
           WHERE user_id = ? AND completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1""",
        (user_id,)).fetchone()


def _weak_topics(conn, round_id: str) -> list[str]:
    rows = conn.execute(
        """SELECT kind, topic, score FROM interview_turns
           WHERE round_id = ? AND score IS NOT NULL AND score < ? ORDER BY score ASC""",
        (round_id, WEAK_SCORE)).fetchall()
    topics = []
    for row in rows:
        topic = str(row["topic"] or "").strip()
        if row["kind"] in ("technical", "gap", "design", "scenario", "resume") and topic \
                and not topic.startswith("the core") and topic not in topics:
            topics.append(topic)
    return topics


def _history(conn, user_id: str) -> dict:
    """From answered drills: the last level and score per topic and per (kind, topic), and the count per topic."""
    rows = conn.execute(
        """SELECT question_id, score FROM qa_items
           WHERE user_id = ? AND track_id = 'drill' AND answered_at IS NOT NULL ORDER BY answered_at ASC""",
        (user_id,)).fetchall()
    last: dict[tuple, dict] = {}
    by_topic: dict[str, dict] = {}
    attempts: dict[str, int] = {}
    for row in rows:
        parsed = parse_id(row["question_id"])
        if not parsed:
            continue
        kind, level, topic = parsed
        last[(kind, topic.lower())] = {"level": level, "score": row["score"]}
        by_topic[topic.lower()] = {"level": level, "score": row["score"]}
        attempts[topic.lower()] = attempts.get(topic.lower(), 0) + 1
    return {"last": last, "topic": by_topic, "attempts": attempts}


def parse_id(question_id: str):
    parts = str(question_id or "").split("|", 3)
    if len(parts) != 4 or parts[0] != "drill" or parts[1] not in KINDS or parts[2] not in rounds.TIERS:
        return None
    return parts[1], parts[2], parts[3]


def template_for(question_id: str, text: str):
    """The scoring template of a drill, rebuilt from its id; None if the id is not a drill."""
    parsed = parse_id(question_id)
    if not parsed:
        return None
    kind, level, topic = parsed
    turn = {"idx": 0, "kind": kind, "topic": topic, "difficulty": level, "axis": rounds.AXIS_BY_KIND[kind]}
    return (question_id, "drill", turn["axis"], level, text, rounds._concepts(turn), rounds._tip(turn))


def _start_level(conn, user_id: str) -> str:
    return "medium" if rounds.recommended_level(conn, user_id) == "hard" else "easy"


def _level_for(history: dict, topic: str, start: str) -> str:
    previous = history["topic"].get(topic.lower())
    if not previous:
        return start
    return rounds._next_tier(previous["level"], previous["score"] or 0, None)


def plan(conn, user_id: str) -> dict:
    """The drill targets for this candidate, best first, with the level each will be asked at next."""
    audit = _latest_audit(conn, user_id)
    last_round = _last_round(conn, user_id)
    summary = json.loads(last_round["summary_json"] or "{}") if last_round else {}
    if not audit and not last_round:
        return {"source": None, "targets": [], "sql": False, "coding": False}

    company = (audit["company"] if audit else last_round["company"]) or ""
    role = (audit["role"] if audit else last_round["role"]) or ""
    jd_text = (audit["jd_text"] if audit and audit["jd_text"] else (last_round["jd_text"] if last_round else "")) or ""
    resume_text = (audit["resume_text"] if audit and audit["resume_text"] else
                   (last_round["resume_text"] if last_round else "")) or ""
    jd_terms = rounds._terms(jd_text)
    resume_terms = set(rounds._terms(resume_text))
    missing = _keywords(audit["missing_keywords_json"]) if audit else []
    matched = _keywords(audit["matched_keywords_json"]) if audit else []
    if not missing and not matched:
        missing = [t for t in jd_terms if t not in resume_terms]
        matched = [t for t in jd_terms if t in resume_terms]

    candidates: list[tuple[str, str, str]] = []  # (topic, kind, reason)
    if last_round:
        for topic in _weak_topics(conn, last_round["id"]):
            candidates.append((topic, "technical" if topic in resume_terms else "gap", "weak"))
        for topic in summary.get("unmentioned", [])[:3]:
            candidates.append((topic, "gap" if topic not in resume_terms else "technical", "unmentioned"))
    for topic in missing[:4]:
        candidates.append((topic, "gap", "missing"))
    claimed_kinds = ("technical", "design", "scenario", "resume")
    for index, topic in enumerate(matched[:5]):
        candidates.append((topic, claimed_kinds[index % len(claimed_kinds)], "claimed"))

    coding = bool(CODING_RE.search(role) or CODING_RE.search(jd_text[:4000]))
    weakest = summary.get("weakest_axis")
    if weakest in ("code", "bigo") or coding:
        candidates.insert(2 if weakest in ("code", "bigo") else len(candidates), ("algorithms", "coding", "axis" if weakest in ("code", "bigo") else "claimed"))
    if weakest == "comms":
        candidates.insert(2, ("team", "behavioral", "axis"))

    history = _history(conn, user_id)
    start = _start_level(conn, user_id)
    targets, seen = [], set()
    for topic, kind, reason in candidates:
        key = topic.lower()
        if key in seen:
            continue
        seen.add(key)
        # A gap closed with a strong answer turns into a deeper technical drill on the same topic.
        if kind == "gap":
            done = history["last"].get(("gap", key))
            if done and (done["score"] or 0) >= rounds.STRONG_SCORE:
                kind = "technical"
        level = _level_for(history, topic, start)
        last = history["topic"].get(key)
        targets.append({
            "topic": topic, "title": TITLES.get(key, topic), "kind": kind, "kind_label": KIND_LABELS[kind], "level": level,
            "reason": reason, "reason_text": REASONS[reason],
            "last_score": last["score"] if last else None, "attempts": history["attempts"].get(key, 0),
        })
        if len(targets) >= MAX_TARGETS:
            break
    # Practise what has been practised least first, keeping the order above among equals.
    order = {id(t): i for i, t in enumerate(targets)}
    targets.sort(key=lambda t: (min(t["attempts"], 3), order[id(t)]))
    return {
        "source": {"company": company, "role": role, "audit_id": audit["id"] if audit else None,
                   "audited_at": audit["created_at"] if audit else None,
                   "last_interview": last_round["completed_at"] if last_round else None},
        "targets": targets,
        "sql": bool(SQL_RE.search(jd_text) or SQL_RE.search(resume_text) or SQL_RE.search(role)),
        "coding": coding,
    }


def next_drill(conn, user_id: str, body: dict, track_label: str = "") -> dict:
    """Serve the next drill question: the target asked for, or the first one in the plan."""
    current = plan(conn, user_id)
    if not current["targets"]:
        raise ApiError(409, "Run a resume audit with a job description first, so drills can be built for that job.")
    topic = body.get("topic")
    if topic is not None and not isinstance(topic, str):
        raise ApiError(400, "Unknown drill.")
    target = None
    if topic:
        target = next((t for t in current["targets"] if t["topic"].lower() == topic.lower()), None)
        if target is None:
            raise ApiError(404, "That drill is no longer in your plan. Refresh the page.")
    else:
        target = current["targets"][0]

    asked = {rounds._norm(r["question_text"]) for r in conn.execute(
        "SELECT question_text FROM qa_items WHERE user_id = ?", (user_id,))} | rounds._asked_questions(conn, user_id)
    source = current["source"]
    bank_topic = "team" if target["kind"] == "behavioral" else target["topic"]
    text = rounds.bank_question(target["kind"], target["level"], bank_topic, source["role"], source["company"], asked)
    question_id = f"drill|{target['kind']}|{target['level']}|{target['topic']}"
    digest = question_hash(user_id, text)
    if conn.execute("SELECT 1 FROM qa_items WHERE user_id = ? AND question_hash = ?", (user_id, digest)).fetchone():
        text = f"{text} Use a different example from last time."
        digest = question_hash(user_id, text)
    axis = rounds.AXIS_BY_KIND[target["kind"]]
    conn.execute(
        """INSERT INTO qa_items (user_id, question_hash, question_id, track_id, axis, question_text)
           VALUES (?, ?, ?, 'drill', ?, ?)""",
        (user_id, digest, question_id, axis, text))
    return {
        "question_hash": digest, "question_id": question_id, "track_id": "drill", "axis": axis,
        "axis_label": AXIS_LABELS[axis], "difficulty": target["level"], "text": text,
        "track_label": " at ".join(part for part in (source["role"], source["company"]) if part) or track_label,
        "drill": target, "focus_keyword": None,
    }
