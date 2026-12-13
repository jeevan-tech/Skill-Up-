"""Follow-up questions built from what the candidate just said, the way a human interviewer listens.

A good interviewer picks up one concrete thing from an answer and asks about it: a tool the candidate named, a number
they gave, something they built, a decision they made, a problem they hit, or "we" where the interviewer wants to hear
"I". This module finds those anchors in the answer (typed text or transcribed speech, which often has no punctuation),
picks the one most worth asking about for this kind of question, and writes the follow-up in plain spoken English.

How hard the follow-up pushes depends on the answer: a strong answer gets a harder "what breaks next" question, a
middling one a "how did you measure that" question, and a thin one a "make it concrete" question.

Everything here is deterministic: the same answer always gives the same follow-up.
"""
from __future__ import annotations

import re

from . import resume as resume_mod

STRONG = 75
WEAK = 45
MIN_WORDS = 25  # shorter answers are too thin to dig into; the interviewer moves on instead

WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9+#./%'’-]*")
STOP = {"and", "but", "so", "because", "which", "then", "while", "where", "when", "that", "who", "also", "plus",
        "um", "uh", "like", "using", "with", "for", "to", "in", "on", "at", "by", "from", "into", "across", "over",
        "after", "before", "since", "until", "via", "through", "as", "it", "we", "i", "they", "he", "she", "was",
        "were", "is", "are", "had", "have", "has", "this", "these", "those", "there", "here", "about", "instead",
        "rather", "over", "last", "during", "yesterday", "today", "recently", "again", "before", "now", "first", "if"}
DETERMINERS = {"a", "an", "the", "our", "my", "their", "some", "this", "that", "its"}
PRONOUN_OBJECTS = {"it", "that", "this", "them", "those", "these", "something", "stuff", "things", "everything"}
BUILD_VERBS = {"built", "designed", "developed", "created", "implemented", "led", "launched", "migrated", "automated",
               "wrote", "owned", "architected", "shipped", "rebuilt", "redesigned", "introduced", "deployed", "scaled",
               "ran", "maintained", "managed", "delivered"}
DIRECTION = {"reduced": "reducing", "cut": "cutting", "lowered": "lowering", "decreased": "decreasing",
             "dropped": "dropping", "increased": "increasing", "improved": "improving", "raised": "raising",
             "grew": "growing", "boosted": "boosting", "saved": "saving", "doubled": "doubling",
             "halved": "halving", "sped": "speeding up", "shrank": "shrinking"}
MEASURABLE = {"latency", "cost", "costs", "time", "times", "deploy", "deployment", "deployments", "build", "builds",
              "errors", "error", "incidents", "downtime", "revenue", "throughput", "traffic", "load", "memory", "cpu",
              "conversion", "accuracy", "tickets", "drift", "uptime", "availability", "users", "customers", "speed",
              "performance", "spend", "bills", "failures", "outages", "churn", "storage", "queries", "response"}
METRIC_UNIT = re.compile(
    r"^(%|percent|x|times|ms|milliseconds|seconds|secs|minutes|mins|hours|hrs|days|weeks|months|k|million|billion|"
    r"users|customers|requests|rps|qps|engineers|services|servers|nodes|environments|teams|people|tb|gb|dollars|"
    r"crore|lakh)$", re.I)
PROBLEM_NOUNS = {"challenge", "problem", "issue", "bug", "outage", "incident", "failure", "bottleneck", "conflict",
                 "deadline", "risk", "regression", "leak", "spike"}
STRONG_PROBLEMS = {"outage", "incident", "bottleneck", "bug", "failure", "regression", "leak", "conflict"}
DECISION_RE = re.compile(r"\b(chose|decided to|went with|picked|opted for|switched to|moved to|migrated to|instead of)\b",
                         re.I)
VAGUE_RE = re.compile(r"\b(scalable|optimi[sz]ed|faster|efficient|reliable|robust|secure|highly available|performant|"
                      r"improved performance|better performance)\b", re.I)
PAST_ACTION_RE = re.compile(r"\b(i|we)\s+(\w+ed|built|led|ran|wrote|made|took|found|chose|set|cut|fixed|saw|did|"
                            r"had|was|were)\b", re.I)
COMPLEXITY_RE = re.compile(r"o\(|complexity|linear|log n|constant time|big o|big-o|quadratic", re.I)

# Which anchors are most worth asking about, for each kind of question.
PRIORITY = {
    "intro": ["project", "tech", "challenge", "metric", "decision", "ownership"],
    "resume": ["metric", "decision", "challenge", "ownership", "project", "tech", "vague", "example"],
    "technical": ["tech", "decision", "metric", "vague", "challenge", "example"],
    "design": ["decision", "vague", "tech", "metric", "challenge"],
    "scenario": ["challenge", "decision", "metric", "tech"],
    "behavioral": ["ownership", "challenge", "decision", "metric", "example"],
    "gap": ["tech", "project", "example"],
    "coding": ["coding"],
}


YOURS = {"our": "your", "my": "your", "we": "you", "i": "you", "us": "you", "me": "you", "ours": "yours",
         "mine": "yours", "myself": "yourself", "ourselves": "yourselves"}


def _yours(words: list[str]) -> list[str]:
    """The candidate's words as the interviewer says them back: 'our service' becomes 'your service'."""
    return [YOURS.get(_clean(w), w) for w in words]


def _words(text: str) -> list[str]:
    return WORD_RE.findall(text or "")


def _clean(token: str) -> str:
    return token.strip(".,;:!?\"'’").lower()


def _phrase(tokens: list[str], start: int, limit: int = 6) -> list[str]:
    """Words from `start` until a joining word, a pronoun object, or the limit."""
    out: list[str] = []
    for token in tokens[start:start + limit + 2]:
        low = _clean(token)
        if not low or (out and low in STOP) or low in {"um", "uh"}:
            break
        out.append(token.strip(".,;:!?\"'’"))
        if len(out) >= limit or token.endswith((".", ",", ";", "?", "!")):
            break
    return out


def _object(tokens: list[str], start: int) -> str | None:
    """The thing after a verb, as 'real-time fraud pipeline' (determiners dropped, 'our' made neutral)."""
    words = _phrase(tokens, start, 6)
    while words and _clean(words[0]) in DETERMINERS:
        words = words[1:]
    words = ["the" if _clean(w) in {"our", "my"} else w for w in words]
    if not words or _clean(words[0]) in PRONOUN_OBJECTS or _clean(words[0]) in STOP:
        return None
    if len(" ".join(words)) < 4:
        return None
    return " ".join(words)


def anchors(answer: str, topic: str = "", jd_terms: list[str] | None = None) -> dict[str, dict]:
    """Every kind of anchor found in the answer, the first one of each kind."""
    tokens = _words(answer)
    lows = [_clean(t) for t in tokens]
    found: dict[str, dict] = {}

    # Tools and technologies the candidate named, preferring ones the job asks for and not the question's own topic.
    mentioned = [label for label in resume_mod.lexicon_labels() if resume_mod.term_present(label, answer or "")]
    mentioned = [m for m in mentioned if m.lower() != (topic or "").lower()]
    if mentioned:
        wanted = set(jd_terms or [])
        mentioned.sort(key=lambda m: (m not in wanted, (answer or "").lower().find(m.lower())))
        found["tech"] = {"key": f"tech:{mentioned[0].lower()}", "tech": mentioned[0], "label": mentioned[0]}

    # A number with a unit, and what it measured.
    for i, low in enumerate(lows):
        number = re.fullmatch(r"\d[\d,.]*%?", low)
        if not number:
            continue
        unit = lows[i + 1] if i + 1 < len(lows) else ""
        if not (low.endswith("%") or METRIC_UNIT.match(unit or "")):
            continue
        metric = tokens[i].strip(".,;:") + ("" if low.endswith("%") else " " + tokens[i + 1].strip(".,;:"))
        after_unit = i + (1 if low.endswith("%") else 2)
        if after_unit < len(lows) and lows[after_unit].isalpha() and lows[after_unit] not in STOP | DETERMINERS \
                and unit not in {"percent", "x", "times"}:
            metric += " " + tokens[after_unit].strip(".,;:")  # "5 million rows", not just "5 million"
        verb_at = next((j for j in range(i - 1, max(-1, i - 8), -1) if lows[j] in DIRECTION), None)
        noun = ""
        if verb_at is not None:
            between = [tokens[k].strip(".,;:") for k in range(verb_at + 1, i)
                       if lows[k] not in DETERMINERS and lows[k] not in {"by", "about", "around", "roughly", "over"}]
            if between and all(_clean(w) not in STOP for w in between) and len(between) <= 3:
                noun = " ".join(between)
        if not noun:
            near = [tokens[k].strip(".,;:") for k in range(max(0, i - 4), i) if lows[k] in MEASURABLE]
            noun = near[-1] if near else ""
        if verb_at is not None and noun:
            lead = f"You mentioned {DIRECTION[lows[verb_at]]} {noun} by {metric}."
        elif noun:
            lead = f"You mentioned {metric} on {noun}."
        else:
            lead = f"You mentioned {metric}."
        found["metric"] = {"key": f"metric:{metric.lower()}", "lead": lead, "label": metric,
                           "directional": verb_at is not None}
        break

    # Something they built, designed, or led.
    for i, low in enumerate(lows):
        if low in BUILD_VERBS and i > 0 and lows[i - 1] in {"i", "we", "and", "also", "then", "personally"}:
            start = i + 2 if low in {"set"} and i + 1 < len(lows) and lows[i + 1] == "up" else i + 1
            obj = _object(tokens, start)
            if obj:
                found["project"] = {"key": f"project:{obj.lower()}", "object": obj, "verb": low, "label": obj}
                break

    # A problem they hit: prefer a named one ("a bottleneck in the connection pool") and a serious one.
    problems = []
    for i, low in enumerate(lows):
        base = low.rstrip("s")
        if base not in PROBLEM_NOUNS:
            continue
        rest = _phrase(tokens, i + 2, 5) if i + 1 < len(lows) and lows[i + 1] in {"with", "in", "on", "around"} else []
        while rest and _clean(rest[-1]) in DETERMINERS:
            rest = rest[:-1]
        modifier = lows[i - 1] if i > 0 else ""
        if base == "challenge" and modifier in {"biggest", "main", "hardest"}:
            phrase = f"the {modifier} challenge"
        elif modifier and modifier.isalpha() and modifier not in STOP | DETERMINERS and not modifier.endswith("ed") \
                and modifier not in {"an", "big", "huge", "small", "major", "minor", "real", "one", "any", "no"}:
            phrase = f"{'an' if modifier[0] in 'aeiou' else 'a'} {modifier} {base}"
        else:
            phrase = f"{'an' if base[0] in 'aeiou' else 'a'} {base}"
        if rest:
            phrase += f" {lows[i + 1]} " + " ".join(_yours(rest))
        problems.append((2 * bool(rest) + (base in STRONG_PROBLEMS), -i, phrase))
    if problems:
        phrase = max(problems)[2]
        found["challenge"] = {"key": f"challenge:{phrase.lower()}", "phrase": phrase, "label": phrase}

    # A decision.
    match = DECISION_RE.search(answer or "")
    if match:
        after = _words((answer or "")[match.end():])
        picked = _phrase(after, 0, 5)
        obj = " ".join(picked)
        verb = match.group(1).lower()
        # "X instead of Y" / "X rather than Y" / "X over Y": keep the alternative they turned down.
        rest = [_clean(w) for w in after[len(picked):len(picked) + 2]]
        skip = 2 if rest[:2] in (["instead", "of"], ["rather", "than"]) else 1 if rest[:1] == ["over"] else 0
        alternative = " ".join(_phrase(after, len(picked) + skip, 4)) if skip else ""
        if obj and _clean(obj.split()[0]) not in PRONOUN_OBJECTS:
            if verb == "instead of":
                lead = f"You mentioned doing it differently instead of {obj}."
            elif verb == "decided to":
                lead = f"You decided to {obj}."
            elif alternative:
                lead = f"You {verb} {obj} over {alternative}."
            else:
                lead = f"You {verb} {obj}."
            found["decision"] = {"key": f"decision:{obj.lower()}", "lead": lead, "label": obj}

    # "We" much more than "I".
    we = sum(1 for w in lows if w in {"we", "our", "us", "we're", "we've"})
    me = sum(1 for w in lows if w in {"i", "my", "me", "i'm", "i've", "myself"})
    if we >= 3 and we >= 2 * max(1, me):
        found["ownership"] = {"key": "ownership", "label": "your own part"}

    # A claim with no number behind it.
    vague = VAGUE_RE.search(answer or "")
    if vague and "metric" not in found:
        word = vague.group(1).lower()
        found["vague"] = {"key": f"vague:{word}", "word": word, "label": word}

    # No concrete past example at all.
    if not PAST_ACTION_RE.search(answer or ""):
        found["example"] = {"key": "example", "label": "a real example"}
    return found


def _question(kind: str, anchor_kind: str, anchor: dict, angle: str, topic: str, answer: str) -> str:
    if anchor_kind == "tech":
        tech = anchor["tech"]
        return {
            "push": f"You mentioned {tech}. What breaks first with {tech} at ten times the load, and how would you catch it early?",
            "depth": f"You mentioned {tech}. Why was {tech} the right choice there, and what would you have used instead?",
            "clarify": f"You mentioned {tech}. Walk me through one specific thing you did with it, step by step.",
        }[angle]
    if anchor_kind == "metric" and anchor.get("directional"):
        return anchor["lead"] + " " + {
            "push": "What was the single biggest change behind that number, and what did it cost you?",
            "depth": "How did you measure that, and what was the starting point?",
            "clarify": "What exactly did you change to get there?",
        }[angle]
    if anchor_kind == "metric":  # a size or scale, not an improvement
        return anchor["lead"] + " " + {
            "push": "What would have to change if that grew ten times?",
            "depth": "What did that scale force you to do differently?",
            "clarify": "What was your own part in making that work?",
        }[angle]
    if anchor_kind == "project":
        obj, verb = anchor["object"], anchor["verb"]
        return {
            "push": f"Let's stay on the {obj} you {verb}. If you rebuilt it today, what would you do differently, and why?",
            "depth": f"Tell me more about the {obj} you {verb}. What was your part, and what was the hardest problem you solved?",
            "clarify": f"Tell me more about the {obj} you {verb}. What did it do, and what exactly was your role?",
        }[angle]
    if anchor_kind == "challenge":
        phrase = anchor["phrase"]
        return {
            "push": f"You mentioned {phrase}. What would have caught it earlier, and what did you change so it can't happen again?",
            "depth": f"You mentioned {phrase}. Walk me through how you found the root cause, step by step.",
            "clarify": f"You mentioned {phrase}. What did you do first when it happened, and why?",
        }[angle]
    if anchor_kind == "decision":
        return anchor["lead"] + " " + {
            "push": "What would make you reverse that decision today?",
            "depth": "What else did you consider, and what did you give up?",
            "clarify": "Why did that seem like the right call at the time?",
        }[angle]
    if anchor_kind == "ownership":
        return "You said “we” a lot there. Which part was yours personally, and which decision did you make yourself?"
    if anchor_kind == "vague":
        word = anchor["word"]
        if word == "scalable":
            return "You said it's scalable. Where is the limit, and what breaks first when you reach it?"
        if word == "highly available":
            return "You said it's highly available. What uptime are you aiming for, and which failure would still take it down?"
        return f"You said it's {word}. What numbers back that up, and how would you measure them?"
    if anchor_kind == "coding":
        if not COMPLEXITY_RE.search(answer or ""):
            return "What is the time and space complexity of that approach, and why?"
        if angle == "push":
            return "How would your approach change if the data didn't fit in memory?"
        return "Which edge cases would you test first, and what would each one catch?"
    return "Can you make that concrete? Give me one real example from your own work, and what happened."


def pick(kind: str, answer: str, score: int, topic: str = "", probed: set[str] | None = None,
         jd_terms: list[str] | None = None) -> dict | None:
    """The follow-up a human interviewer would ask next, or None to move on to a new question.

    Returns {"question", "anchor", "focus", "angle"}: `anchor` is a stable key so the same thing is never probed
    twice in one interview, `focus` is what the candidate said, in a few words, and `angle` is push, depth or clarify.
    """
    words = len(_words(answer))
    if kind not in PRIORITY or words < MIN_WORDS:
        return None
    probed = probed or set()
    angle = "push" if score >= STRONG else "depth" if score >= WEAK else "clarify"
    if kind == "coding":
        found = {"coding": {"key": f"coding:{angle}", "label": "your approach"}}
    else:
        found = anchors(answer, topic, jd_terms)
    for anchor_kind in PRIORITY[kind]:
        anchor = found.get(anchor_kind)
        if not anchor or anchor["key"] in probed:
            continue
        # A thin, general answer gets "make it concrete", never a push on a detail it barely touched.
        if anchor_kind == "example" and score >= STRONG:
            continue
        # A bare number ("5 million rows") is less worth asking about than a decision the candidate made.
        if anchor_kind == "metric" and not anchor.get("directional") and "decision" in found:
            continue
        return {"question": _question(kind, anchor_kind, anchor, angle, topic, answer), "anchor": anchor["key"],
                "focus": anchor["label"], "angle": angle, "anchor_kind": anchor_kind}
    return None


ACK_FOLLOW = ["Thanks. I'd like to go a little deeper on that.", "Okay, thank you. Let me follow up on one thing.",
              "Got it. One follow-up on that."]
ACK_STRONG = ["That's clear, thank you.", "Thanks, that's a thorough answer.", "Good, thank you for the detail."]
ACK_MID = ["Okay, thank you.", "Got it, thanks.", "Thanks for walking me through that."]
ACK_WEAK = ["Okay, thanks.", "Alright, thank you.", "Understood, thanks."]


def acknowledgement(answer: str, score: int, turn_index: int, following_up: bool) -> str:
    """What the interviewer says right after an answer, before the next question. Warm, short, never a grade."""
    pick_at = turn_index % 3
    if len(_words(answer)) < 8:
        return "That's okay. Let's keep going."
    if following_up:
        return ACK_FOLLOW[pick_at]
    if score >= STRONG:
        return ACK_STRONG[pick_at]
    if score >= WEAK:
        return ACK_MID[pick_at]
    return ACK_WEAK[pick_at]
