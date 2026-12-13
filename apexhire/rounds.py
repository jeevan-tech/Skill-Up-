"""Interview rounds: an interview planned from the candidate's resume and a real job description.

Two kinds of round:
- A quick round: six turns, an intro, two technical questions, one gap question for a requirement the resume
  does not show, one behavioural question, and a closing question.
- A full interview of 45 or 60 minutes: 12 or 16 planned questions in sections (introduction, experience,
  technical depth, system design, problem solving, gaps, behavioural, closing), plus follow-up probes after
  answers that need more depth. It ends when the plan is done, when the candidate ends it, or when time is up.

What every round does:
- Asks each question with AI (Gemini) when it is configured, otherwise from a built-in bank. Both paths avoid
  any question the candidate has already been asked.
- Listens like a human interviewer in a full interview: after an answer it may ask one follow-up about something the
  candidate actually said (a tool, a number, a project, a decision, a problem, or "we" instead of "I"), within a
  budget paced across the interview so the planned questions still fit in the time.
- Adapts difficulty as it goes, on four levels (easy, medium, hard, expert): a strong answer moves the next question
  up a level, a weak one moves it down, and two solid answers in a row also move it up.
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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from . import ai_gateway
from . import interview
from . import probe as probe_mod
from . import resume as resume_mod
from .errors import ApiError
from .profile import AXIS_LABELS

LEVELS = ("easy", "hard")  # where a round starts
TIERS = ("easy", "medium", "hard", "expert")  # how hard each question is; moves with the candidate's answers
TIER_FALLBACK = {"medium": "easy", "expert": "hard"}
STRONG_SCORE = 75
STEADY_SCORE = 65
AI_WAIT_SECONDS = 12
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

AXIS_BY_KIND = {"intro": "comms", "technical": "system", "gap": "problem", "behavioral": "comms", "closing": "comms",
                "resume": "problem", "design": "system", "scenario": "problem", "coding": "code"}
LENSES = ["", "Imagine a hiring manager on a call. ", "In a short screen, ", "For this round, "]

# Full interviews: planned questions per length, follow-up probes allowed, and how late an answer may arrive.
DURATIONS = (45, 60)
FULL_QUESTIONS = {45: 12, 60: 16}
MAX_FOLLOWUPS = {45: 5, 60: 7}
MIN_SECONDS_FOR_FOLLOWUP = 4 * 60
SECONDS_PER_QUESTION = 150  # time kept free for each planned question still to come
MAX_ANSWER_SECONDS = 2 * 60 * 60
PROBE_KINDS = ("resume", "technical", "design", "scenario", "gap")
ADAPTIVE_KINDS = ("technical", "gap", "design", "scenario", "coding")
SECTION_BY_KIND = {
    "intro": "Introduction", "resume": "Your experience", "technical": "Technical depth",
    "design": "System design", "scenario": "Problem solving", "coding": "Problem solving", "gap": "Gaps",
    "behavioral": "Behavioural", "closing": "Closing",
}
AI_TOPICS = {"machine learning", "ml", "ai", "llm", "llms", "data science", "pytorch", "tensorflow", "spark",
             "pandas", "deep learning", "nlp", "genai", "generative ai", "mlops"}
AXIS_ADVICE = {
    "comms": "Practise answers in three parts: context, what you did, and the result. Keep them under two minutes.",
    "system": "Prepare one design you can explain end to end, including the main trade-off and a failure you handled.",
    "problem": "Practise talking through a problem out loud: what you check first, your hypothesis, the fix, and how you prevent a repeat.",
    "code": "Practise explaining a solution step by step in plain words, then name one edge case you would test.",
    "bigo": "After every solution, state its time and space complexity and what would change at 10x the input.",
    "ai": "Prepare one data or AI project you can explain end to end: the data, the model, how you measured it, and the result.",
}
RECOMMENDATIONS = ((80, "Strong hire"), (70, "Hire"), (55, "Borderline"), (0, "Not yet"))

BANK = {
    "intro": {
        "easy": ["Briefly walk me through your background and why you fit {role} at {company}.",
                 "Tell me about yourself in two minutes, focusing on what matters for {role}.",
                 "What in your background prepares you most for {role} at {company}?"],
        "medium": ["Walk me through your background, then pick one project that shows you can do {role} at {company}: what you did and what changed because of it.",
                   "Tell me about yourself, then the one result you are proudest of and why it matters for {role}."],
        "hard": ["Pitch yourself for {role} at {company}: the two experiences that best prove you can do this job, and the result of each.",
                 "Walk me through the project on your resume most relevant to {role}, and what you would change about it today."],
        "expert": ["Make the case for hiring you as {role} at {company} in two minutes: your strongest evidence, the gap a skeptic would point to, and why it won't hold you back."],
    },
    "technical": {
        "easy": ["What is {topic}, and when would you choose it for a {role} role?",
                 "Explain {topic} to a non-engineer, then give one place you have used it.",
                 "How have you used {topic} in production, and what did it do for your team?"],
        "medium": ["How does {topic} work under the hood, and what is one mistake teams commonly make with it?",
                   "Where have you seen {topic} go wrong, and how would you set it up to avoid that at {company}?",
                   "Compare {topic} with one alternative you know. When would you pick each for a {role} role?"],
        "hard": ["Design a production setup around {topic} for {company}. What would you monitor, and what is the main trade-off?",
                 "A system built on {topic} starts failing under load at {company}. Walk me through diagnosis, the fix, and how you prevent a repeat.",
                 "What are the main risks of {topic} in a regulated environment, and how would you reduce them?"],
        "expert": ["At {company}'s scale, {topic} becomes the bottleneck. How do you prove it, what are your options, and which would you choose given cost and risk?",
                   "How would you roll out a major change to {topic} across many teams at {company} with zero downtime? What could go wrong, and how do you contain it?",
                   "Which failure modes of {topic} do most engineers only meet in production, and how would you test for them before customers do?"],
    },
    "gap": {
        "easy": ["{topic} is part of this {role} role. Have you used it? If not, how would you become productive in it within a month?",
                 "The job asks for {topic}. Which of your past work is closest to it, and what would you need to learn first?"],
        "medium": ["{topic} is part of this role and isn't on your resume. What do you already know that transfers, and what would you build in your first two weeks to close the gap?",
                   "Explain what you understand about {topic} today, and how you would check that understanding in your first month at {company}."],
        "hard": ["You join {company} and must own {topic} within 30 days. What is your plan, and what would you deliver first?"],
        "expert": ["You're the only engineer at {company} who will own {topic}, and you haven't run it in production. How do you reach production quality fast without putting customers at risk?"],
    },
    "behavioral": {
        "incident": {
            "easy": ["Tell me about an incident you handled. What did you do in the first 15 minutes?"],
            "medium": ["Tell me about an incident you were part of. How did you find the cause, and what changed afterwards?"],
            "hard": ["Walk me through a production incident you led end to end: detection, communication, root cause, and the follow-up that prevented a repeat."],
            "expert": ["Describe the worst production incident you've been close to. Which decisions did you make under pressure, which would you change, and how did the organisation learn from it?"],
        },
        "team": {
            "easy": ["Describe a time you disagreed with a teammate on a technical choice. What happened?"],
            "medium": ["Tell me about a time you and a teammate wanted different approaches. How did you decide, and what was the result?"],
            "hard": ["Describe a time you had to push a risky change through a team that did not want it. How did you decide, and what happened?"],
            "expert": ["Describe a time you changed the direction of a team or a senior stakeholder without having authority over them. What was at stake, how did you build support, and what would you do differently?"],
        },
    },
    "closing": {
        "easy": ["Why {company}, and what would you deliver in your first 90 days as {role}?"],
        "medium": ["What would your first 30, 60 and 90 days look like as {role} at {company}, and how would you know you were on track?"],
        "hard": ["If we hired you as {role}, what would you change in the first 90 days, which risk would you address first, and how would you measure success?"],
        "expert": ["Six months into this {role} role at {company}, what does success look like, which hard trade-off would you have made, and what would you have said no to?"],
    },
    "resume": {
        "easy": ["Your resume shows {topic}. Walk me through one project where you used it: your part, the problem, and the result.",
                 "Pick the project on your resume that best shows {topic}. What did you build, and what changed because of it?",
                 "Tell me about the most recent work on your resume involving {topic}. What was hardest about it?"],
        "medium": ["Your resume mentions {topic}. Pick one piece of that work: what problem did it solve, what options did you weigh, and what was the result?",
                   "Walk me through a decision you made while working with {topic}, and what happened because of it."],
        "hard": ["Take the hardest problem on your resume involving {topic}. What options did you consider, why did you choose yours, and what was the measurable result?",
                 "On your resume you list {topic}. Describe something that went wrong with it, how you found the cause, and what you changed afterwards.",
                 "If your manager from the {topic} project were here, what would they say you did best and what you should improve?"],
        "expert": ["Take the work on your resume involving {topic}. What is the strongest argument that it was the wrong approach, and how would you answer it?",
                   "If you had to hand your {topic} work to a new team tomorrow, what would break first, and what would you write down so it doesn't?"],
    },
    "design": {
        "easy": ["Sketch how you would set up {topic} for a new service at {company}. Name the main parts and how they connect.",
                 "Design a simple, reliable setup around {topic} for a team at {company}. What would you build first?"],
        "medium": ["Design {topic} for a growing product at {company}. Cover the main components, how data flows, and what you would monitor.",
                   "How would you design {topic} at {company} so that a single failure doesn't take the product down?"],
        "hard": ["Design a production system around {topic} for {company} that must handle ten times today's traffic. Cover the components, data flow, scaling, failure handling, and the main trade-off.",
                 "Design {topic} for {company} across two regions with a strict uptime target. How do you handle failover, data consistency, and cost?",
                 "You are asked to replace a fragile {topic} setup at {company} without downtime. Design the target state and the migration plan."],
        "expert": ["Design {topic} for {company} at global scale with strict latency targets in every region. Cover data placement, consistency, failure handling, cost, and how you would migrate to it.",
                   "{company} needs {topic} to handle a hundred times today's traffic within a year. What is your design, what do you build first, and what do you deliberately not build?"],
    },
    "scenario": {
        "easy": ["After a release at {company}, something built on {topic} starts returning errors. What do you check first, and how do you narrow it down?",
                 "A teammate says {topic} is slow today. Walk me through how you would find out why."],
        "medium": ["Error rates on a service using {topic} at {company} creep up over a week. How do you find out why, and what do you fix first?",
                   "A deploy touching {topic} looks fine in staging but fails for some users in production. Walk me through your investigation."],
        "hard": ["At 2 a.m. latency doubles on a service that depends on {topic}, and the last deploy was six hours ago. Walk me through your investigation, the fix, and how you prevent it next time.",
                 "Your {topic} costs at {company} rose 40% this month with no traffic change. How do you find the cause and bring them back down?",
                 "Two dashboards about {topic} disagree during an incident. How do you decide which to trust and what to do next?"],
        "expert": ["During peak traffic at {company}, a failure in {topic} cascades into three other services. Walk me through the first hour: what you do, who you talk to, and how you stop it spreading.",
                   "Your team keeps fixing the same {topic} problem every few weeks. How do you find the real root cause and win the time to fix it properly?"],
    },
    "coding": {
        "easy": ["Describe, in words or pseudocode, how you would find duplicate entries in a large log file. What is the time and space complexity?",
                 "How would you check whether a string of brackets is balanced? Explain your approach and its complexity.",
                 "How would you return the five most frequent words in a document? Explain the steps and the complexity."],
        "medium": ["How would you find the first non-repeating character in a string in one pass? Explain the approach, its complexity, and the edge cases.",
                   "Given a list of meeting times, how would you find the minimum number of rooms needed? Explain the approach and its complexity.",
                   "How would you detect a cycle in a linked list without extra memory? Explain why it works and its complexity."],
        "hard": ["Design a rate limiter that allows 100 requests per minute per user. Describe the data structure, the algorithm, and its time and space complexity.",
                 "Explain how you would implement a least-recently-used cache with constant-time reads and writes, and name one edge case you would test.",
                 "Given millions of time intervals, how would you merge the overlapping ones? Walk through the approach, complexity, and edge cases."],
        "expert": ["Design a data structure that returns the median of a stream of numbers at any moment. Explain the operations, their complexity, and how you would test it.",
                   "How would you find the 100 most frequent search queries in a stream of billions using limited memory? Compare exact and approximate approaches.",
                   "How would you build a scheduler that runs millions of delayed jobs on time across several machines? Cover the data structures, failure handling, and complexity."],
    },
    "followup": {
        "easy": ["Let's go one level deeper on {topic}. Give me one specific example: what exactly did you do, and what was the result in numbers?",
                 "Coming back to {topic}: what was the hardest part, and how did you deal with it?"],
        "medium": ["On {topic}: what was one decision you made there, and what did it cost you?"],
        "hard": ["Staying with {topic}: what would break first at ten times the load, and what would you change?",
                 "On {topic}, what was the main trade-off you made, what did it cost you, and would you make it again?"],
        "expert": ["On {topic}: what would break first at a hundred times the load, and how would you know before customers did?"],
    },
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _utcnow().isoformat(timespec="seconds")


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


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
        turn["section"] = SECTION_BY_KIND[turn["kind"]]
    return turns


def plan_full(resume_text: str, jd_text: str, level: str, previous: dict | None, duration: int) -> list[dict]:
    """A 45- or 60-minute interview in sections. Follow-up probes are added during the interview."""
    long = duration >= 60
    jd_terms = _terms(jd_text)
    resume_terms = _terms(resume_text)
    matched = [term for term in jd_terms if term in resume_terms]
    missing = [term for term in jd_terms if term not in resume_terms]
    prior_missing = (previous or {}).get("summary", {}).get("unmentioned", [])
    prior_weak = (previous or {}).get("summary", {}).get("weakest_axis")
    ordered = [t for t in prior_missing if t in jd_terms] + [t for t in matched + missing if t not in prior_missing]
    fallback = "the core systems in this role"

    def pick(pool: list[str], count: int, default: str) -> list[str]:
        chosen = list(dict.fromkeys(pool))[:count]
        return chosen + [default] * (count - len(chosen))

    experience = pick(matched or resume_terms, 3 if long else 2, "your most relevant project")
    technical = pick(ordered, 4 if long else 3, fallback)
    design = pick(ordered, 2 if long else 1, fallback)
    scenario = (ordered[1:] or ordered or [fallback])[0]
    gap = next((t for t in missing if t not in technical), missing[0] if missing else technical[0])
    first_behaviour = "incident" if INCIDENT_RE.search(jd_text) else "team"
    behaviours = [first_behaviour] + ([{"incident": "team", "team": "incident"}[first_behaviour]] if long else [])

    turns = [{"kind": "intro", "topic": "background", "structure_hint": prior_weak == "comms"}]
    turns += [{"kind": "resume", "topic": t} for t in experience]
    turns += [{"kind": "technical", "topic": t} for t in technical]
    turns += [{"kind": "design", "topic": t} for t in design]
    turns += [{"kind": "scenario", "topic": scenario}, {"kind": "coding", "topic": "a coding task"}]
    turns += [{"kind": "gap", "topic": gap}]
    turns += [{"kind": "behavioral", "topic": b} for b in behaviours]
    turns += [{"kind": "closing", "topic": "first 90 days"}]
    for index, turn in enumerate(turns):
        turn["idx"] = index
        turn["difficulty"] = level
        axis = AXIS_BY_KIND[turn["kind"]]
        if turn["kind"] == "technical" and turn["topic"].lower() in AI_TOPICS:
            axis = "ai"
        turn["axis"] = axis
        turn["section"] = SECTION_BY_KIND[turn["kind"]]
    return turns


def _sections(plan: list[dict]) -> list[str]:
    return list(dict.fromkeys(p.get("section") or SECTION_BY_KIND.get(p["kind"], "Interview") for p in plan))


def _variants(kind: str, level: str, topic: str) -> list[str]:
    bank = BANK["behavioral"][topic] if kind == "behavioral" else BANK[kind]
    return bank.get(level) or bank[TIER_FALLBACK.get(level, "easy")]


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
    minutes = 4 if turn["kind"] in ("design", "coding", "scenario") else 2
    followup = ""
    if turn["kind"] == "followup" and last_answer:
        focus = turn.get("focus")
        angle = {"push": "The answer was strong, so push harder: scale, failure, or what they would change. ",
                 "depth": "Ask how they measured it, what they traded off, or what their own part was. ",
                 "clarify": "The answer was thin, so ask for one concrete example from their own work. "}.get(
            turn.get("angle", ""), "")
        followup = ("This is a follow-up to the previous question: "
                    f"{last_answer['question'][:300]!r}. The candidate answered: {last_answer['answer'][:1200]!r}. "
                    + (f"Ask about this specific thing they said: {focus!r}. " if focus
                       else "Ask one probing follow-up about the thinnest part of that answer. ")
                    + angle
                    + "Refer to their own words naturally, the way a human interviewer would. Under 220 characters.\n")
    prompt = (
        "You are a calm, fair senior interviewer for "
        f"{role} at {company}. Ask ONE interview question.\n"
        f"Question type: {turn['kind']}. Topic: {turn['topic']}. Difficulty: {turn['difficulty']}.\n"
        + followup
        + f"The question must help the candidate show they can do this job, and must be answerable in {minutes} minutes.\n"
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
    if turn["kind"] in ("technical", "gap", "design") and turn["topic"].lower() not in lowered \
            and not any(s in lowered for s in SYNONYMS.get(turn["topic"].lower(), [])):
        return None
    if turn["kind"] == "followup":
        return text  # a follow-up relates to the previous answer, not necessarily to a job keyword
    # Every question must relate to this job: the company, the role, or a requirement from the job description.
    role_words = [w for w in re.findall(r"[a-z]{4,}", role.lower())]
    related = (company.lower() and company.lower() in lowered) or any(w in lowered for w in role_words) \
        or any(term.lower() in lowered for term in _terms(jd_text))
    if not related:
        return None
    return text


def _concepts(turn: dict) -> list[list[str]]:
    kind, topic = turn["kind"], turn["topic"].lower()
    topic_group = [topic] + SYNONYMS.get(topic, [])
    if kind == "followup":
        focus = str(turn.get("focus") or "").lower()
        focus_words = [w for w in re.findall(r"[a-z0-9+#./-]{3,}", focus) if w not in {"the", "your", "and", "own"}]
        group = topic_group + focus_words + SYNONYMS.get(focus, []) if focus else topic_group
        return [group, ["for example", "for instance", "specifically", "we had", "i did", "number", "%",
                        "percent", "trade-off", "tradeoff", "would change", "instead", "because", "measured"]]
    if kind == "resume":
        return [["built", "led", "owned", "designed", "delivered", "implemented", "my part", "i was"],
                ["result", "reduced", "improved", "increased", "saved", "%", "percent", "faster"]]
    if kind == "design":
        return [topic_group,
                ["scale", "load", "latency", "throughput", "availability", "replica", "cache", "partition", "queue"],
                ["trade-off", "tradeoff", "cost", "risk", "consistency", "failover", "downside"]]
    if kind == "scenario":
        return [["metrics", "logs", "dashboard", "alert", "trace", "check", "graph"],
                ["root cause", "hypothesis", "isolate", "rollback", "roll back", "compare", "narrow"],
                ["fix", "mitigat", "restore", "prevent", "postmortem", "post-mortem", "runbook"]]
    if kind == "coding":
        return [["hash", "map", "set", "array", "list", "sort", "queue", "stack", "heap", "pointer", "loop",
                 "dictionary", "count"],
                ["o(", "complexity", "linear", "log n", "constant time", "big o", "big-o"],
                ["edge case", "empty", "null", "test", "invalid", "duplicate"]]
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
        "resume": "Say what you personally did, the problem it solved, and the result with a number.",
        "design": "Name the components, how data flows, how it scales, and the main trade-off.",
        "scenario": "Say what you check first, your hypothesis, the fix, and how you prevent a repeat.",
        "coding": "Explain the approach step by step, state the time and space complexity, and one edge case.",
        "followup": "Give one concrete example with a number, then the result.",
    }[turn["kind"]]


def _template(turn: dict, question: str) -> tuple:
    return (f"round-{turn['idx']}", "round", turn["axis"], turn["difficulty"], question, _concepts(turn), _tip(turn))


def _next_tier(current: str, score: int, previous: int | None) -> str:
    """The level of the next question: up after a strong answer or two solid ones in a row, down after a weak one."""
    index = TIERS.index(current) if current in TIERS else 0
    if score >= STRONG_SCORE or (score >= STEADY_SCORE and previous is not None and previous >= STEADY_SCORE):
        index += 1
    elif score < REVIEW_SCORE:
        index -= 1
    return TIERS[max(0, min(len(TIERS) - 1, index))]


def _avg(values: list[float]) -> int:
    return round(sum(values) / len(values)) if values else 0


def _summary(turns: list[dict], answers: list[str], level: str, jd_terms: list[str],
             started_at: str | None = None, finished_at: str | None = None, duration: int | None = None) -> dict:
    scored = [t for t in turns if t.get("score") is not None]
    total = _avg([t["score"] for t in scored])
    by_axis: dict[str, list[int]] = {}
    by_section: dict[str, list[int]] = {}
    for turn in scored:
        by_axis.setdefault(turn["axis"], []).append(turn["score"])
        by_section.setdefault(turn.get("section") or SECTION_BY_KIND.get(turn["kind"], "Interview"), []).append(turn["score"])
    axis_scores = {axis: _avg(v) for axis, v in by_axis.items()}
    weakest = min(axis_scores, key=axis_scores.get) if axis_scores else None
    mentioned = _terms(" ".join(answers))
    unmentioned = [term for term in jd_terms if term not in mentioned]
    band = ("Interview-ready for this role" if total >= PASS_SCORE + 10
            else "Close: tighten the gaps below" if total >= PASS_SCORE
            else "Not yet: build the gaps below before the next round")
    actions: list[str] = []
    for term in unmentioned[:2]:
        actions.append(f"Build or describe one piece of real work with {term}, and be ready to explain one measurable result.")
    if weakest in AXIS_ADVICE:
        actions.append(AXIS_ADVICE[weakest])
    if not actions:
        actions.append("Repeat the round at the next level to confirm the gains.")

    # How the answers were built, as a share of the most each part can earn in the rubric.
    maxima = {"concepts": 50, "structure": 20, "depth": 15, "communication": 15}
    breakdowns = [t["feedback"]["breakdown"] for t in scored if t.get("feedback") and t["feedback"].get("breakdown")]
    quality = {part: _avg([100 * b.get(part, 0) / top for b in breakdowns]) for part, top in maxima.items()}

    improvement_areas = []
    for axis, score in sorted(axis_scores.items(), key=lambda item: item[1])[:3]:
        if score >= PASS_SCORE + 10:
            continue
        weakest_turns = sorted((t for t in scored if t["axis"] == axis), key=lambda t: t["score"])[:2]
        improvement_areas.append({
            "axis": axis, "label": AXIS_LABELS.get(axis, axis), "score": score,
            "tip": AXIS_ADVICE.get(axis, "Practise this area with one more round."),
            "questions": [t["idx"] for t in weakest_turns],
        })
    strengths = [AXIS_LABELS.get(a, a) for a, s in sorted(axis_scores.items(), key=lambda i: -i[1]) if s >= PASS_SCORE][:3]
    recommendation = next(label for floor, label in RECOMMENDATIONS if total >= floor)
    start, end = _parse_time(started_at), _parse_time(finished_at)
    elapsed = round((end - start).total_seconds() / 60, 1) if start and end else None
    reached = [t["difficulty"] for t in scored if t.get("difficulty") in TIERS]
    return {
        "level": level,
        "level_reached": max(reached, key=TIERS.index) if reached else level,
        "followups": sum(1 for t in scored if t["kind"] == "followup"),
        "total_score": total,
        "band": band,
        "rating": round(max(0.0, min(5.0, total / 20)), 1),
        "recommendation": recommendation,
        "axis_scores": axis_scores,
        "weakest_axis": weakest,
        "section_scores": {section: _avg(v) for section, v in by_section.items()},
        "quality": quality,
        "strengths": strengths,
        "improvement_areas": improvement_areas,
        "unmentioned": unmentioned,
        "how_to_get_job": actions[:3],
        "answered": len(scored),
        "duration_minutes": duration,
        "elapsed_minutes": elapsed,
        "turn_scores": [{"idx": t["idx"], "kind": t["kind"], "score": t.get("score"),
                         "difficulty": t.get("difficulty"),
                         "section": t.get("section") or SECTION_BY_KIND.get(t["kind"], "Interview"),
                         "seconds": (t.get("feedback") or {}).get("seconds")} for t in turns],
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


def _setup(row) -> dict:
    return json.loads(row["setup_json"] or "{}")


def _duration(row) -> int | None:
    value = _setup(row).get("duration")
    return value if value in DURATIONS else None


def _ends_at(row) -> datetime | None:
    duration = _duration(row)
    start = _parse_time(row["created_at"])
    if not duration or not start:
        return None
    return start + timedelta(minutes=duration)


def _turns(conn, round_id: str, plan: list[dict] | None = None) -> list[dict]:
    rows = conn.execute("SELECT * FROM interview_turns WHERE round_id = ? ORDER BY idx", (round_id,)).fetchall()
    turns = [_turn_row(r) for r in rows]
    by_idx = {p["idx"]: p for p in (plan or [])}
    for turn in turns:
        planned = by_idx.get(turn["idx"], {})
        turn["section"] = planned.get("section") or SECTION_BY_KIND.get(turn["kind"], "Interview")
        for key in ("parent_kind", "focus", "angle"):
            if planned.get(key):
                turn[key] = planned[key]
    return turns


def _current_question(turns: list[dict], total: int, sections: list[str]) -> dict | None:
    for turn in turns:
        if turn["answer"] is None:
            section = turn.get("section", "")
            return {"idx": turn["idx"], "kind": turn["kind"], "question": turn["question"],
                    "difficulty": turn["difficulty"], "topic": turn["topic"], "total": total,
                    "section": section, "focus": turn.get("focus"),
                    "section_index": sections.index(section) if section in sections else 0}
    return None


def _audit_row(conn, user_id: str, audit_id: str):
    row = conn.execute(
        """SELECT id, company, role, created_at, resume_text, jd_text FROM resume_audits
           WHERE id = ? AND user_id = ?""", (audit_id, user_id)).fetchone()
    if row is None:
        raise ApiError(404, "Resume audit not found.")
    return row


def _audit_source(row) -> dict:
    return {"id": row["id"], "company": row["company"], "role": row["role"], "created_at": row["created_at"],
            "jd_text": row["jd_text"] or "", "resume_text": row["resume_text"] or ""}


def sources(conn, user_id: str) -> dict:
    """Resume audits an interview can start from, newest first, with the newest usable one in full.

    Round 1 (the resume and job description audit) already has the candidate's resume and the job they want, so
    the interview set-up fills itself in from it instead of asking for both again.
    """
    rows = conn.execute(
        """SELECT id, company, role, created_at, resume_text, jd_text FROM resume_audits
           WHERE user_id = ? ORDER BY created_at DESC LIMIT 10""", (user_id,)).fetchall()
    audits = [{"id": r["id"], "company": r["company"], "role": r["role"], "created_at": r["created_at"],
               "has_jd": bool((r["jd_text"] or "").strip()), "resume_words": len((r["resume_text"] or "").split())}
              for r in rows]
    latest = next((r for r in rows if (r["jd_text"] or "").strip() and (r["resume_text"] or "").strip()), None)
    previous = None
    if latest is None:
        # No usable audit yet: the job and resume from the candidate's last interview are the next best start.
        row = conn.execute(
            """SELECT company, role, created_at, jd_text, resume_text FROM interview_rounds
               WHERE user_id = ? ORDER BY created_at DESC LIMIT 1""", (user_id,)).fetchone()
        if row:
            previous = {"company": row["company"], "role": row["role"], "created_at": row["created_at"],
                        "jd_text": row["jd_text"] or "", "resume_text": row["resume_text"] or ""}
    return {"audits": audits, "latest": _audit_source(latest) if latest else None, "previous": previous}


def source(conn, user_id: str, audit_id: str) -> dict:
    return _audit_source(_audit_row(conn, user_id, audit_id))


def create_round(conn, user_id: str, body: dict) -> dict:
    audit = None
    if body.get("audit_id"):
        if not isinstance(body["audit_id"], str) or not re.fullmatch(r"[0-9a-f-]{36}", body["audit_id"]):
            raise ApiError(400, "Unknown resume audit.")
        audit = _audit_row(conn, user_id, body["audit_id"])
    company = str(body.get("company", "") or (audit["company"] if audit else "")).strip()[:120]
    role = str(body.get("role", "") or (audit["role"] if audit else "")).strip()[:120]
    jd_text = body.get("jd_text", "") or (audit["jd_text"] if audit else "")
    questionnaire = body.get("questionnaire") or {}
    if not isinstance(questionnaire, dict):
        raise ApiError(400, "The questionnaire must be an object.")
    confidence = questionnaire.get("confidence")
    if confidence is not None and (not isinstance(confidence, int) or not 1 <= confidence <= 5):
        raise ApiError(400, "Confidence must be a number from 1 to 5.")
    worry = questionnaire.get("worry", "")
    if not isinstance(worry, str) or len(worry) > 300:
        raise ApiError(400, "The worry note must be text under 300 characters.")
    duration = body.get("duration")
    if duration in (None, 0, ""):
        duration = None
    elif isinstance(duration, bool) or duration not in DURATIONS:
        raise ApiError(400, "The interview length must be 45 or 60 minutes.")
    show_scores = body.get("show_scores")
    if show_scores is None:
        show_scores = duration is None
    if not isinstance(show_scores, bool):
        raise ApiError(400, "show_scores must be true or false.")
    if body.get("level"):
        level = body["level"]
    elif confidence is not None:
        level = "easy" if confidence <= 2 else "hard" if confidence >= 4 else recommended_level(conn, user_id)
    else:
        level = recommended_level(conn, user_id)
    resume_text = body.get("resume_text") or (audit["resume_text"] if audit else "") or _latest_resume(conn, user_id)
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
    plan = plan_full(resume_text, jd_text, level, previous, duration) if duration \
        else plan_round(resume_text, jd_text, level, previous)
    round_id = str(uuid.uuid4())
    asked = _asked_questions(conn, user_id)
    with conn:
        setup = {"confidence": confidence, "worry": worry, "duration": duration, "show_scores": show_scores}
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
    probe_question = turn.get("probe_question")
    if probe_question and _norm(probe_question) not in asked:
        return probe_question, "probe"
    return bank_question(turn["kind"], turn["difficulty"], turn["topic"], role, company, asked,
                         structure_hint=bool(turn.get("structure_hint"))), "bank"


def _with_followup(plan: list[dict], after: dict, probe: dict) -> list[dict]:
    """The plan with a follow-up inserted right after `after`; later questions move down by one."""
    entry = {"kind": "followup", "topic": after["topic"], "difficulty": after["difficulty"], "axis": after["axis"],
             "section": after.get("section") or SECTION_BY_KIND.get(after["kind"], "Interview"),
             "parent_kind": after["kind"], "idx": after["idx"] + 1, "anchor": probe["anchor"],
             "focus": probe["focus"], "angle": probe["angle"], "probe_question": probe["question"]}
    shifted = [{**p, "idx": p["idx"] + 1} if p["idx"] > after["idx"] else p for p in plan]
    return sorted(shifted + [entry], key=lambda p: p["idx"])


def _maybe_probe(plan: list[dict], current: dict, answer: str, score: int, duration: int,
                 remaining: float | None, jd_text: str) -> dict | None:
    """A follow-up about what the candidate just said, if the budget and the clock allow one here.

    The budget is paced across the interview, so follow-ups early on cannot crowd out the planned questions, and
    one is only asked while enough time is left for every planned question still to come.
    """
    followups = [p for p in plan if p["kind"] == "followup"]
    main = [p for p in plan if p["kind"] != "followup"]
    budget = MAX_FOLLOWUPS[duration]
    done_main = sum(1 for p in main if p["idx"] <= current["idx"])
    if len(followups) >= min(budget, 1 + (budget * done_main) // max(1, len(main))):
        return None
    if remaining is not None:
        left_main = sum(1 for p in main if p["idx"] > current["idx"])
        if remaining < max(MIN_SECONDS_FOR_FOLLOWUP, (left_main + 1) * SECONDS_PER_QUESTION):
            return None
    probed = {p.get("anchor") for p in followups}
    return probe_mod.pick(current["kind"], answer, score, current.get("topic", ""), probed, _terms(jd_text))


def _enrich(question: str, answer: str, result: dict) -> dict | None:
    try:
        return ai_gateway.enrich_feedback(question, answer, result)
    except Exception:  # noqa: BLE001 - feedback wording is optional; the grade never depends on it
        return None


def _answer_seconds(body: dict) -> int | None:
    seconds = body.get("seconds")
    if seconds is None:
        return None
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 0 <= seconds <= MAX_ANSWER_SECONDS:
        raise ApiError(400, "seconds must be a whole number of seconds under two hours.")
    return seconds


def answer_round(conn, user_id: str, round_id: str, body: dict) -> dict:
    row = _load_round(conn, user_id, round_id)
    if row["completed_at"]:
        raise ApiError(409, "This round is already finished.")
    answer = body.get("answer", "")
    if not isinstance(answer, str):
        raise ApiError(400, "Answer must be text.")
    if len(answer) > MAX_ANSWER_CHARS:
        raise ApiError(400, "That answer is too long. Keep it under 4000 characters.")
    seconds = _answer_seconds(body)
    plan = json.loads(row["plan_json"])
    turns = _turns(conn, round_id, plan)
    current = next((t for t in turns if t["answer"] is None), None)
    if current is None:
        raise ApiError(409, "This round has no open question.")
    planned = next((p for p in plan if p["idx"] == current["idx"]), {})
    current = {**planned, **current}
    result = interview.score_answer(_template(current, current["question"]), answer)

    # AI rewords the feedback while the next question is being prepared, so the candidate only waits once.
    pool = ThreadPoolExecutor(max_workers=1) if answer.strip() and ai_gateway.provider() != "none" else None
    enrich_job = pool.submit(_enrich, current["question"], answer, result) if pool else None

    duration = _duration(row)
    ends_at = _ends_at(row)
    remaining = (ends_at - _utcnow()).total_seconds() if ends_at else None
    time_up = remaining is not None and remaining <= 0
    answered = [t for t in turns if t["answer"] is not None]
    previous_score = answered[-1]["score"] if answered else None

    # A full interview listens: it may follow up on something the candidate just said.
    probe = None
    if duration and not time_up and current["kind"] not in ("followup", "closing"):
        probe = _maybe_probe(plan, current, answer, result["score"], duration, remaining, row["jd_text"])
        if probe:
            plan = _with_followup(plan, current, probe)

    asked_level = current.get("difficulty") or row["level"]
    next_level = _next_tier(asked_level, result["score"], previous_score)
    nxt_plan = None if time_up else next((p for p in plan if p["idx"] == current["idx"] + 1), None)
    question = source = None
    if nxt_plan is not None:
        nxt_plan = {**nxt_plan, "difficulty": next_level}
        history = [{"question": t["question"], "answer": t["answer"]} for t in answered]
        history.append({"question": current["question"], "answer": answer})
        question, source = _ask(nxt_plan, row["role"], row["company"], row["resume_text"], row["jd_text"],
                                history, _asked_questions(conn, user_id), _setup(row).get("worry", ""))

    enriched = None
    if enrich_job is not None:
        try:
            enriched = enrich_job.result(timeout=AI_WAIT_SECONDS)
        except Exception:  # noqa: BLE001 - a slow or failed model keeps the deterministic feedback
            enriched = None
        pool.shutdown(wait=False)
    if enriched:
        result["strength_note"] = enriched["strength_note"]
        result["improvement_area"] = enriched["improvement_area"]
    feedback = {"strength_note": result["strength_note"], "improvement_area": result["improvement_area"],
                "breakdown": result["breakdown"], "category": result["category"], "seconds": seconds}

    with conn:
        conn.execute(
            """UPDATE interview_turns SET answer = ?, score = ?, feedback_json = ?, answered_at = ?
               WHERE round_id = ? AND idx = ?""",
            (answer, result["score"], json.dumps(feedback), _now(), round_id, current["idx"]))
        if probe:
            conn.execute("UPDATE interview_rounds SET plan_json = ? WHERE id = ?", (json.dumps(plan), round_id))
        if nxt_plan is not None:
            conn.execute(
                """INSERT INTO interview_turns (round_id, idx, kind, topic, difficulty, axis, question, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (round_id, nxt_plan["idx"], nxt_plan["kind"], nxt_plan["topic"], nxt_plan["difficulty"],
                 nxt_plan["axis"], question, source))
    change = TIERS.index(next_level) - (TIERS.index(asked_level) if asked_level in TIERS else 0)
    last = {"score": result["score"], "feedback": feedback,
            "ack": probe_mod.acknowledgement(answer, result["score"], current["idx"], probe is not None),
            "level": next_level, "level_change": "up" if change > 0 else "down" if change < 0 else "same"}

    if nxt_plan is None:  # the plan is done, or time is up: keep this answer, then end the interview
        payload = _finish(conn, user_id, round_id, row, _turns(conn, round_id, plan))
        payload["last"] = last
        if time_up:
            payload["time_up"] = True
        return payload
    payload = _round_payload(conn, user_id, round_id, include_current=True)
    payload["last"] = last
    return payload


def finish_round(conn, user_id: str, round_id: str) -> dict:
    """Ends a round early (the candidate chose to stop, or time ran out) and scores what was answered."""
    row = _load_round(conn, user_id, round_id)
    if row["completed_at"]:
        raise ApiError(409, "This round is already finished.")
    turns = _turns(conn, round_id, json.loads(row["plan_json"]))
    if not any(t["answer"] is not None for t in turns):
        raise ApiError(409, "Answer at least one question before ending the interview.")
    return _finish(conn, user_id, round_id, row, turns)


def _finish(conn, user_id: str, round_id: str, row, turns: list[dict]) -> dict:
    answers = [t["answer"] or "" for t in turns]
    jd_terms = _terms(row["jd_text"])
    finished_at = _now()
    summary = _summary(turns, answers, row["level"], jd_terms, started_at=row["created_at"],
                       finished_at=finished_at, duration=_duration(row))
    with conn:
        conn.execute("UPDATE interview_rounds SET completed_at = ?, total_score = ?, summary_json = ? WHERE id = ?",
                     (finished_at, summary["total_score"], json.dumps(summary), round_id))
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
    plan = json.loads(row["plan_json"])
    turns = _turns(conn, round_id, plan)
    sections = _sections(plan)
    setup = _setup(row)
    duration = _duration(row)
    ends_at = _ends_at(row)
    payload = {
        "id": row["id"],
        "company": row["company"],
        "role": row["role"],
        "level": row["level"],
        "mode": "full" if duration else "quick",
        "duration_minutes": duration,
        "show_scores": setup.get("show_scores", duration is None),
        "created_at": row["created_at"],
        "ends_at": ends_at.isoformat(timespec="seconds") if ends_at else None,
        "server_now": _now(),
        "completed_at": row["completed_at"],
        "total_score": row["total_score"],
        "summary": json.loads(row["summary_json"]) if row["summary_json"] else None,
        "feedback": json.loads(row["feedback_json"]) if row["feedback_json"] else None,
        "sections": sections,
        "turns": turns,
    }
    payload["current"] = _current_question(turns, len(plan), sections) if include_current else None
    return payload


def list_rounds(conn, user_id: str) -> dict:
    rows = conn.execute(
        """SELECT id, created_at, completed_at, company, role, level, total_score, feedback_json, setup_json
           FROM interview_rounds WHERE user_id = ? ORDER BY created_at DESC LIMIT 100""", (user_id,)).fetchall()
    return {
        "rounds": [{"id": r["id"], "created_at": r["created_at"], "completed_at": r["completed_at"],
                    "company": r["company"], "role": r["role"], "level": r["level"],
                    "total_score": r["total_score"], "duration_minutes": _duration(r),
                    "difficulty_felt": (json.loads(r["feedback_json"] or "{}")).get("difficulty_felt")}
                   for r in rows],
        "recommended_level": recommended_level(conn, user_id),
    }


def get_round(conn, user_id: str, round_id: str) -> dict:
    row = _load_round(conn, user_id, round_id)
    return _round_payload(conn, user_id, round_id, include_current=not row["completed_at"])
