"""Interview rounds: a short interview planned from the candidate's resume and a real job description.

What a round does:
- Plans six turns from the resume and the job: an intro, two technical questions, one gap question for a
  requirement the resume does not show, one behavioural question, and a closing question.
- Asks each question with AI (Gemini) when it is configured, otherwise from a built-in bank. Both paths avoid
  any question the candidate has already been asked.
- Adapts difficulty within the round: a strong technical answer raises the next technical question, a weak one
  lowers it.
- Scores each answer with the deterministic rubric and records the score, feedback, and axis.
- Finishes with a summary: total score, weakest axis, requirements the candidate never mentioned, and a short
  plan for getting the job.
- Feeds the next round: weak axes and unmentioned requirements from the last completed round shape the next plan.

Recordings are not handled here. They stay in the candidate's browser.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone

from . import ai_gateway
from . import interview
from . import resume as resume_mod
from .errors import ApiError

LEVELS = ("easy", "hard")
DIFFICULTY_FEEDBACK = ("too_easy", "right", "too_hard")
MAX_ANSWER_CHARS = 4000
MAX_JD_CHARS = 30_000
MAX_RESUME_CHARS = 60_000
PASS_SCORE = 70
REVIEW_SCORE = 45
BANNED_WORDS = ["results-driven", "passionate", "dynamic", "synergy", "leveraged", "spearheaded", "seamless",
                "robust", "cutting-edge", "rockstar", "ninja", "guru"]

SYNONYMS = {
    "kubernetes": ["kubernetes", "k8s", "eks", "gke", "helm", "pods"],
    "ci/cd": ["ci/cd", "pipeline", "pipelines", "jenkins", "gitlab ci", "github actions", "cloud build"],
    "terraform": ["terraform", "infrastructure as code", "iac"],
    "observability": ["observability", "monitoring", "logging", "metrics", "tracing", "grafana", "prometheus"],
    "incident response": ["incident", "on-call", "outage", "rca", "root cause", "postmortem"],
}
INCIDENT_RE = re.compile(r"incident|on-call|on call|outage|production support|sev[- ]?\d", re.I)

AXIS_BY_KIND = {"intro": "comms", "technical": "system", "gap": "problem", "behavioral": "comms", "closing": "comms"}
LENSES = ["", "Imagine a hiring manager on a call. ", "In a short screen, ", "For this round, "]

BANK = {
    "intro": {
        "easy": ["Briefly walk me through your background and why you fit {role} at {company}.",
                 "Tell me about yourself in two minutes, focusing on what matters for {role}.",
                 "What in your background prepares you most for {role} at {company}?"],
        "hard": ["Pitch yourself for {role} at {company}: the two experiences that best prove you can do this job, and the result of each.",
                 "Walk me through the project on your resume most relevant to {role}, and what you would change about it today."],
    },
    "technical": {
        "easy": ["What is {topic}, and when would you choose it for a {role} role?",
                 "Explain {topic} to a non-engineer, then give one place you have used it.",
                 "How have you used {topic} in production, and what did it do for your team?"],
        "hard": ["Design a production setup around {topic} for {company}. What would you monitor, and what is the main trade-off?",
                 "A system built on {topic} starts failing under load at {company}. Walk me through diagnosis, the fix, and how you prevent a repeat.",
                 "What are the main risks of {topic} in a regulated environment, and how would you reduce them?"],
    },
    "gap": {
        "easy": ["{topic} is part of this {role} role. Have you used it? If not, how would you become productive in it within a month?",
                 "The job asks for {topic}. Which of your past work is closest to it, and what would you need to learn first?"],
        "hard": ["You join {company} and must own {topic} within 30 days. What is your plan, and what would you deliver first?"],
    },
    "behavioral": {
        "incident": {
            "easy": ["Tell me about an incident you handled. What did you do in the first 15 minutes?"],
            "hard": ["Walk me through a production incident you led end to end: detection, communication, root cause, and the follow-up that prevented a repeat."],
        },
        "team": {
            "easy": ["Describe a time you disagreed with a teammate on a technical choice. What happened?"],
            "hard": ["Describe a time you had to push a risky change through a team that did not want it. How did you decide, and what happened?"],
        },
    },
    "closing": {
        "easy": ["Why {company}, and what would you deliver in your first 90 days as {role}?"],
        "hard": ["If we hired you as {role}, what would you change in the first 90 days, which risk would you address first, and how would you measure success?"],
    },
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _terms(text: str) -> list[str]:
    return [label for label in resume_mod.lexicon_labels() if resume_mod.term_present(label, text)]


def _latest_resume(conn, user_id: str) -> str:
    row = conn.execute(
        "SELECT resume_text FROM resume_audits WHERE user_id = ? AND resume_text != '' ORDER BY created_at DESC LIMIT 1",
        (user_id,)).fetchone()
    return row["resume_text"] if row else ""


def _last_completed(conn, user_id: str) -> dict | None:
    row = conn.execute(
        """SELECT summary_json, feedback_json FROM interview_rounds
           WHERE user_id = ? AND completed_at IS NOT NULL ORDER BY completed_at DESC LIMIT 1""",
        (user_id,)).fetchone()
    if not row:
        return None
    summary = json.loads(row["summary_json"] or "{}")
    feedback = json.loads(row["feedback_json"] or "{}")
    return {"summary": summary, "feedback": feedback}


def _asked_questions(conn, user_id: str) -> set[str]:
    rows = conn.execute(
        """SELECT t.question FROM interview_turns t JOIN interview_rounds r ON r.id = t.round_id
           WHERE r.user_id = ?""", (user_id,)).fetchall()
    return {_norm(row["question"]) for row in rows}


def recommended_level(conn, user_id: str, fallback: str = "easy") -> str:
    last = _last_completed(conn, user_id)
    if not last:
        return fallback
    level = last["summary"].get("level", fallback)
    felt = last["feedback"].get("difficulty_felt")
    if felt == "too_easy" and level == "easy":
        return "hard"
    if felt == "too_hard" and level == "hard":
        return "easy"
    return level


def plan_round(resume_text: str, jd_text: str, level: str, previous: dict | None) -> list[dict]:
    jd_terms = _terms(jd_text)
    resume_terms = set(_terms(resume_text))
    matched = [term for term in jd_terms if term in resume_terms]
    missing = [term for term in jd_terms if term not in resume_terms]
    prior_missing = (previous or {}).get("summary", {}).get("unmentioned", [])
    prior_weak = (previous or {}).get("summary", {}).get("weakest_axis")

    # Reconsider: requirements the candidate skipped last time come first, so they get asked again.
    ordered = [t for t in prior_missing if t in jd_terms] + [t for t in matched + missing if t not in prior_missing]
    tech_topics = (ordered + ["the core systems in this role"] * 2)[:2]
    gap_topic = next((t for t in missing if t not in tech_topics), missing[0] if missing else (tech_topics[0]))
    behaviour = "incident" if INCIDENT_RE.search(jd_text) else "team"

    turns = [
        {"kind": "intro", "topic": "background", "difficulty": level,
         "structure_hint": prior_weak == "comms"},
        {"kind": "technical", "topic": tech_topics[0], "difficulty": level},
        {"kind": "technical", "topic": tech_topics[1], "difficulty": level},
        {"kind": "gap", "topic": gap_topic, "difficulty": level},
        {"kind": "behavioral", "topic": behaviour, "difficulty": level},
        {"kind": "closing", "topic": "first 90 days", "difficulty": level},
    ]
    for index, turn in enumerate(turns):
        turn["idx"] = index
        turn["axis"] = AXIS_BY_KIND[turn["kind"]]
    return turns


def _variants(kind: str, level: str, topic: str) -> list[str]:
    if kind == "behavioral":
        return BANK["behavioral"][topic][level]
    return BANK[kind][level]


def bank_question(kind: str, level: str, topic: str, role: str, company: str, asked: set[str],
                  structure_hint: bool = False) -> str:
    """A bank question not yet asked to this candidate. Varies phrasing by lens, then tries each variant."""
    base_variants = _variants(kind, level, topic)
    candidates: list[str] = []
    for lens in LENSES:
        for template in base_variants:
            text = template.format(role=role or "this role", company=company or "the company",
                                   topic=topic)
            if lens:
                text = lens + text[:1].lower() + text[1:]
            if structure_hint and kind == "intro":
                text = "Answer with context, what you did, and the result. " + text
            candidates.append(text)
    for text in candidates:
        if _norm(text) not in asked:
            return text
    # Every phrasing has been asked before: a numbered reframe keeps the question new and honest.
    return f"{candidates[0]} Give a different example from the last one you used."


def ai_question(turn: dict, role: str, company: str, resume_text: str, jd_text: str,
                history: list[dict], asked: set[str], concern: str = "") -> str | None:
    previous = [h["question"] for h in history[-4:]]
    last_answer = next((h for h in reversed(history) if h.get("answer")), None)
    prompt = (
        "You are a calm, fair senior interviewer for "
        f"{role} at {company}. Ask ONE interview question.\n"
        f"Question type: {turn['kind']}. Topic: {turn['topic']}. Difficulty: {turn['difficulty']}.\n"
        "The question must help the candidate show they can do this job, and must be answerable in 2 minutes.\n"
        "Use one focused question, not several. Under 280 characters. No first person.\n"
        "Never use these words: results-driven, passionate, dynamic, synergy, leveraged, spearheaded, seamless, robust.\n"
        f"Candidate resume (excerpt): {resume_text[:2500]}\n"
        f"Job description (excerpt): {jd_text[:2500]}\n"
        f"Earlier questions, do not repeat or paraphrase them: {json.dumps(previous)}\n"
        + (f"Last answer summary: {last_answer['answer'][:400]!r}\n" if last_answer else "")
        + (f"The candidate said this worries them about the interview: {concern[:300]!r}. "
           "Let the question give them a fair chance to show how they handle it.\n" if concern else "")
        + 'Return JSON only: {"question": "<the question>"}'
    )
    text = ai_gateway.generate_question(prompt)
    if not text:
        return None
    text = " ".join(text.split()).strip()
    if not (20 <= len(text) <= 300) or _norm(text) in asked:
        return None
    lowered = text.lower()
    if any(word in lowered for word in BANNED_WORDS):
        return None
    if turn["kind"] in ("technical", "gap") and turn["topic"].lower() not in lowered \
            and not any(s in lowered for s in SYNONYMS.get(turn["topic"].lower(), [])):
        return None
    # Every question must relate to this job: the company, the role, or a requirement from the job description.
    role_words = [w for w in re.findall(r"[a-z]{4,}", role.lower())]
    related = (company.lower() and company.lower() in lowered) or any(w in lowered for w in role_words) \
        or any(term.lower() in lowered for term in _terms(jd_text))
    if not related:
        return None
    return text


def _concepts(turn: dict) -> list[list[str]]:
    kind, topic = turn["kind"], turn["topic"].lower()
    if kind == "behavioral":
        if turn["topic"] == "incident":
            return [["incident", "outage", "on-call", "alert", "sev"],
                    ["root cause", "rca", "postmortem", "post-mortem", "why"],
                    ["fixed", "resolved", "restored", "mitigat", "prevent"]]
        return [["disagree", "conflict", "pushed back", "different view", "tension"],
                ["decided", "chose", "agreed", "compromise", "outcome"]]
    if kind == "intro":
        return [["experience", "built", "led", "owned", "delivered", "years"]]
    if kind == "closing":
        return [["first 30", "first 90", "30 days", "90 days", "first month", "first quarter"],
                ["measure", "metric", "success", "kpi", "outcome"]]
    group = [topic] + SYNONYMS.get(topic, [])
    return [group]


def _tip(turn: dict) -> str:
    return {
        "intro": "Lead with the two experiences that best fit this job, and end with the result.",
        "technical": "Explain the concept, where you used it, and one trade-off or failure you handled.",
        "gap": "Be honest about what you have not done, then give a concrete plan with a first deliverable.",
        "behavioral": "Use context, your action, the root cause, and the outcome.",
        "closing": "Name the first thing you would deliver and how you would measure it.",
    }[turn["kind"]]


def _template(turn: dict, question: str) -> tuple:
    return (f"round-{turn['idx']}", "round", turn["axis"], turn["difficulty"], question, _concepts(turn), _tip(turn))


def _next_difficulty(level: str, last_score: int | None) -> str:
    if last_score is None:
        return level
    if last_score >= PASS_SCORE:
        return "hard"
    if last_score < REVIEW_SCORE:
        return "easy"
    return level


def _summary(turns: list[dict], answers: list[str], level: str, jd_terms: list[str]) -> dict:
    scored = [t for t in turns if t.get("score") is not None]
    total = round(sum(t["score"] for t in scored) / len(scored)) if scored else 0
    by_axis: dict[str, list[int]] = {}
    for turn in scored:
        by_axis.setdefault(turn["axis"], []).append(turn["score"])
    axis_scores = {axis: round(sum(v) / len(v)) for axis, v in by_axis.items()}
    weakest = min(axis_scores, key=axis_scores.get) if axis_scores else None
    mentioned = _terms(" ".join(answers))
    unmentioned = [term for term in jd_terms if term not in mentioned]
    band = ("Interview-ready for this role" if total >= PASS_SCORE + 10
            else "Close: tighten the gaps below" if total >= PASS_SCORE
            else "Not yet: build the gaps below before the next round")
    actions: list[str] = []
    for term in unmentioned[:2]:
        actions.append(f"Build or describe one piece of real work with {term}, and be ready to explain one measurable result.")
    weakest_advice = {
        "comms": "Practise answers in three parts: context, what you did, and the result. Keep them under two minutes.",
        "system": "Prepare one design you can explain end to end, including the main trade-off and a failure you handled.",
        "problem": "Prepare an honest answer for a requirement you have not used, with a 30-day plan.",
    }
    if weakest in weakest_advice:
        actions.append(weakest_advice[weakest])
    if not actions:
        actions.append("Repeat the round at the next level to confirm the gains.")
    return {
        "level": level,
        "total_score": total,
        "band": band,
        "axis_scores": axis_scores,
        "weakest_axis": weakest,
        "unmentioned": unmentioned,
        "how_to_get_job": actions[:3],
        "turn_scores": [{"idx": t["idx"], "kind": t["kind"], "score": t.get("score")} for t in turns],
    }


def _turn_row(row) -> dict:
    return {
        "idx": row["idx"], "kind": row["kind"], "topic": row["topic"], "difficulty": row["difficulty"],
        "axis": row["axis"], "question": row["question"], "source": row["source"], "answer": row["answer"],
        "score": row["score"], "feedback": json.loads(row["feedback_json"]) if row["feedback_json"] else None,
        "answered_at": row["answered_at"],
    }


def _load_round(conn, user_id: str, round_id: str):
    row = conn.execute("SELECT * FROM interview_rounds WHERE id = ? AND user_id = ?", (round_id, user_id)).fetchone()
    if row is None:
        raise ApiError(404, "Interview round not found.")
    return row


def _turns(conn, round_id: str) -> list[dict]:
    rows = conn.execute("SELECT * FROM interview_turns WHERE round_id = ? ORDER BY idx", (round_id,)).fetchall()
    return [_turn_row(r) for r in rows]


def _current_question(turns: list[dict], total: int) -> dict | None:
    for turn in turns:
        if turn["answer"] is None:
            return {"idx": turn["idx"], "kind": turn["kind"], "question": turn["question"],
                    "difficulty": turn["difficulty"], "topic": turn["topic"], "total": total}
    return None


def create_round(conn, user_id: str, body: dict) -> dict:
    company = str(body.get("company", "")).strip()[:120]
    role = str(body.get("role", "")).strip()[:120]
    jd_text = body.get("jd_text", "")
    questionnaire = body.get("questionnaire") or {}
    if not isinstance(questionnaire, dict):
        raise ApiError(400, "The questionnaire must be an object.")
    confidence = questionnaire.get("confidence")
    if confidence is not None and (not isinstance(confidence, int) or not 1 <= confidence <= 5):
        raise ApiError(400, "Confidence must be a number from 1 to 5.")
    worry = questionnaire.get("worry", "")
    if not isinstance(worry, str) or len(worry) > 300:
        raise ApiError(400, "The worry note must be text under 300 characters.")
    if body.get("level"):
        level = body["level"]
    elif confidence is not None:
        level = "easy" if confidence <= 2 else "hard" if confidence >= 4 else recommended_level(conn, user_id)
    else:
        level = recommended_level(conn, user_id)
    resume_text = body.get("resume_text") or _latest_resume(conn, user_id)
    if not isinstance(jd_text, str) or not jd_text.strip():
        raise ApiError(400, "Paste the job description for this round.")
    if len(jd_text) > MAX_JD_CHARS:
        raise ApiError(400, "The job description is too long.")
    if not isinstance(resume_text, str) or not resume_text.strip():
        raise ApiError(400, "Paste your resume, or run a resume audit first so the round can use it.")
    if len(resume_text) > MAX_RESUME_CHARS:
        raise ApiError(400, "The resume is too long.")
    if level not in LEVELS:
        raise ApiError(400, "Level must be easy or hard.")
    if not company or not role:
        raise ApiError(400, "Enter the company and the role for this round.")

    previous = _last_completed(conn, user_id)
    plan = plan_round(resume_text, jd_text, level, previous)
    round_id = str(uuid.uuid4())
    asked = _asked_questions(conn, user_id)
    with conn:
        setup = {"confidence": confidence, "worry": worry}
        conn.execute(
            """INSERT INTO interview_rounds (id, user_id, created_at, company, role, level, jd_text, resume_text,
               plan_json, setup_json, feedback_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
            (round_id, user_id, _now(), company, role, level, jd_text, resume_text, json.dumps(plan),
             json.dumps(setup)))
        first = plan[0]
        question, source = _ask(first, role, company, resume_text, jd_text, [], asked, worry)
        conn.execute(
            """INSERT INTO interview_turns (round_id, idx, kind, topic, difficulty, axis, question, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (round_id, first["idx"], first["kind"], first["topic"], first["difficulty"], first["axis"],
             question, source))
    return _round_payload(conn, user_id, round_id, include_current=True)


def _ask(turn: dict, role: str, company: str, resume_text: str, jd_text: str, history: list[dict],
         asked: set[str], concern: str = "") -> tuple[str, str]:
    text = ai_question(turn, role, company, resume_text, jd_text, history, asked, concern)
    if text:
        return text, "ai"
    return bank_question(turn["kind"], turn["difficulty"], turn["topic"], role, company, asked,
                         structure_hint=bool(turn.get("structure_hint"))), "bank"


def answer_round(conn, user_id: str, round_id: str, body: dict) -> dict:
    row = _load_round(conn, user_id, round_id)
    if row["completed_at"]:
        raise ApiError(409, "This round is already finished.")
    answer = body.get("answer", "")
    if not isinstance(answer, str):
        raise ApiError(400, "Answer must be text.")
    if len(answer) > MAX_ANSWER_CHARS:
        raise ApiError(400, "That answer is too long. Keep it under 4000 characters.")
    turns = _turns(conn, round_id)
    current = next((t for t in turns if t["answer"] is None), None)
    if current is None:
        raise ApiError(409, "This round has no open question.")
    template = _template(current, current["question"])
    result = interview.score_answer(template, answer)
    if answer.strip():
        enriched = ai_gateway.enrich_feedback(current["question"], answer, result)
        if enriched:
            result["strength_note"] = enriched["strength_note"]
            result["improvement_area"] = enriched["improvement_area"]
    feedback = {"strength_note": result["strength_note"], "improvement_area": result["improvement_area"],
                "breakdown": result["breakdown"], "category": result["category"]}
    with conn:
        conn.execute(
            """UPDATE interview_turns SET answer = ?, score = ?, feedback_json = ?, answered_at = ?
               WHERE round_id = ? AND idx = ?""",
            (answer, result["score"], json.dumps(feedback), _now(), round_id, current["idx"]))
    turns = _turns(conn, round_id)
    answered = [t for t in turns if t["answer"] is not None]
    plan = json.loads(row["plan_json"])
    nxt_plan = next((p for p in plan if p["idx"] == current["idx"] + 1), None)
    if nxt_plan is None:
        payload = _finish(conn, user_id, round_id, row, turns)
        payload["last"] = {"score": result["score"], "feedback": feedback}
        return payload
    next_difficulty = _next_difficulty(row["level"], result["score"]) if nxt_plan["kind"] in ("technical", "gap") \
        else row["level"]
    nxt_plan = {**nxt_plan, "difficulty": next_difficulty}
    asked = _asked_questions(conn, user_id)
    concern = json.loads(row["setup_json"] or "{}").get("worry", "")
    question, source = _ask(nxt_plan, row["role"], row["company"], row["resume_text"], row["jd_text"],
                            [{"question": t["question"], "answer": t["answer"]} for t in answered], asked, concern)
    with conn:
        conn.execute(
            """INSERT INTO interview_turns (round_id, idx, kind, topic, difficulty, axis, question, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (round_id, nxt_plan["idx"], nxt_plan["kind"], nxt_plan["topic"], nxt_plan["difficulty"],
             nxt_plan["axis"], question, source))
    payload = _round_payload(conn, user_id, round_id, include_current=True)
    payload["last"] = {"score": result["score"], "feedback": feedback}
    return payload


def _finish(conn, user_id: str, round_id: str, row, turns: list[dict]) -> dict:
    answers = [t["answer"] or "" for t in turns]
    jd_terms = _terms(row["jd_text"])
    summary = _summary(turns, answers, row["level"], jd_terms)
    with conn:
        conn.execute("UPDATE interview_rounds SET completed_at = ?, total_score = ?, summary_json = ? WHERE id = ?",
                     (_now(), summary["total_score"], json.dumps(summary), round_id))
    payload = _round_payload(conn, user_id, round_id, include_current=False)
    payload["finished"] = True
    return payload


def save_feedback(conn, user_id: str, round_id: str, body: dict) -> dict:
    row = _load_round(conn, user_id, round_id)
    if not row["completed_at"]:
        raise ApiError(409, "Finish the round before giving feedback.")
    felt = body.get("difficulty_felt")
    if felt not in DIFFICULTY_FEEDBACK:
        raise ApiError(400, "Choose too easy, right, or too hard.")
    confidence = body.get("confidence")
    clarity = body.get("clarity")
    for name, value in (("confidence", confidence), ("clarity", clarity)):
        if not isinstance(value, int) or not 1 <= value <= 5:
            raise ApiError(400, f"{name.capitalize()} must be a number from 1 to 5.")
    notes = body.get("notes", "")
    if not isinstance(notes, str) or len(notes) > 500:
        raise ApiError(400, "Notes must be text under 500 characters.")
    feedback = {"confidence": confidence, "clarity": clarity, "difficulty_felt": felt, "notes": notes}
    with conn:
        conn.execute("UPDATE interview_rounds SET feedback_json = ? WHERE id = ?", (json.dumps(feedback), round_id))
    return {"feedback": feedback, "next_level": recommended_level(conn, user_id)}


def _round_payload(conn, user_id: str, round_id: str, include_current: bool) -> dict:
    row = _load_round(conn, user_id, round_id)
    turns = _turns(conn, round_id)
    payload = {
        "id": row["id"],
        "company": row["company"],
        "role": row["role"],
        "level": row["level"],
        "created_at": row["created_at"],
        "completed_at": row["completed_at"],
        "total_score": row["total_score"],
        "summary": json.loads(row["summary_json"]) if row["summary_json"] else None,
        "feedback": json.loads(row["feedback_json"]) if row["feedback_json"] else None,
        "turns": turns,
    }
    total = len(json.loads(row["plan_json"]))
    payload["current"] = _current_question(turns, total) if include_current else None
    return payload


def list_rounds(conn, user_id: str) -> dict:
    rows = conn.execute(
        """SELECT id, created_at, completed_at, company, role, level, total_score, feedback_json
           FROM interview_rounds WHERE user_id = ? ORDER BY created_at DESC LIMIT 100""", (user_id,)).fetchall()
    return {
        "rounds": [{"id": r["id"], "created_at": r["created_at"], "completed_at": r["completed_at"],
                    "company": r["company"], "role": r["role"], "level": r["level"],
                    "total_score": r["total_score"],
                    "difficulty_felt": (json.loads(r["feedback_json"] or "{}")).get("difficulty_felt")}
                   for r in rows],
        "recommended_level": recommended_level(conn, user_id),
    }


def get_round(conn, user_id: str, round_id: str) -> dict:
    return _round_payload(conn, user_id, round_id, include_current=False)
