"""Provider-neutral AI gateway. Optional: AI only rewrites feedback wording, never the grade.

Configure with environment variables:
  AI_PROVIDER=none (default) | ollama | gemini
  OLLAMA_URL=http://localhost:11434   OLLAMA_MODEL=llama3.1:8b
  GEMINI_API_KEY=...                  GEMINI_MODEL=gemini-2.5-flash

If the provider is not configured or a call fails, the deterministic feedback is used.
"""
import json
import logging
import os
import urllib.error
import urllib.request

log = logging.getLogger("apexhire.ai")
TIMEOUT_SECONDS = 20
LIVE_TIMEOUT_SECONDS = 10  # a candidate is waiting in a live interview: give up sooner and use the fallback
MAX_FIELD_CHARS = 400


def provider() -> str:
    value = os.environ.get("AI_PROVIDER", "none").strip().lower()
    return value if value in {"ollama", "gemini"} else "none"


def status() -> dict:
    current = provider()
    if current == "ollama":
        configured = True  # local endpoint; reachability is checked when feedback is requested
    elif current == "gemini":
        configured = bool(os.environ.get("GEMINI_API_KEY"))
    else:
        configured = False
    return {"provider": current, "configured": configured}


def _post_json(url: str, payload: dict, headers: dict | None = None, timeout: float = TIMEOUT_SECONDS) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - configured endpoint
        return json.loads(response.read().decode("utf-8"))


def _call_model(prompt: str, timeout: float = TIMEOUT_SECONDS) -> str | None:
    current = provider()
    if current == "ollama":
        base = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
        model = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
        body = _post_json(f"{base}/api/generate",
                          {"model": model, "prompt": prompt, "format": "json", "stream": False}, timeout=timeout)
        return body.get("response")
    if current == "gemini":
        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            return None
        model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        config = {"responseMimeType": "application/json"}
        if "2.5-flash" in model:
            config["thinkingConfig"] = {"thinkingBudget": 0}  # short structured replies; thinking only adds delay
        body = _post_json(
            url,
            {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": config},
            headers={"x-goog-api-key": key},
            timeout=timeout,
        )
        return body["candidates"][0]["content"]["parts"][0]["text"]
    return None


def rewrite_items(items: list[dict], role: str, company: str, keywords: list[str]) -> dict[str, str] | None:
    """Return {id: reworded text} for the given items, or None if AI is unavailable.

    Items are resume bullets and an optional summary. The caller checks every rewrite against its
    original before using it; nothing returned here is trusted as-is.
    """
    if provider() == "none" or (provider() == "gemini" and not os.environ.get("GEMINI_API_KEY")):
        return None
    payload = [{"id": str(item["id"]), "text": str(item["text"])[:800]} for item in items[:45]]
    prompt = (
        "You are a senior technical recruiter who has placed engineers at top companies. Rewrite each item below "
        "so the candidate looks as strong as their real experience allows for this exact job.\n"
        "Rules, all required:\n"
        "1. Facts only. Every number, tool, skill, employer, title and date in your output must already appear "
        "in that item. Never add technology, scale or results.\n"
        "2. Bullets: one line under 200 characters. Start with a strong past-tense action verb such as Built, "
        "Designed, Led, Reduced, Automated, Migrated or Owned. Name what was built and the specific tools or systems "
        "from the item. Remove filler such as 'responsible for', 'helped', 'worked on', 'assisted', 'involved in', "
        "'various' and 'etc'.\n"
        "3. Match the job's language only where the item supports it. If the job says 'incident response' and the "
        "item describes incidents, use the job's term. Never use a term the item does not support.\n"
        "4. Summary: two or three plain sentences, no first person, leading with the candidate's strongest "
        "match for this job. Use only facts from the summary item.\n"
        "5. Never use these words: results-driven, passionate, dynamic, synergy, leveraged, spearheaded, seamless, "
        "robust, cutting-edge, proven track record, go-getter, guru, rockstar.\n"
        "Return JSON only, in this shape: {\"items\": [{\"id\": \"<same id>\", \"text\": \"<rewritten text>\"}]} "
        "with one entry per input id.\n"
        f"Target job: {role} at {company}. Job keywords: {', '.join(keywords) or 'none listed'}.\n"
        f"Items: {json.dumps(payload)}"
    )
    try:
        raw = _call_model(prompt)
        parsed = json.loads(raw) if raw else None
    except (OSError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
        log.warning("AI resume rewrite unavailable: %s", exc)
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("items"), list):
        return None
    result: dict[str, str] = {}
    for entry in parsed["items"]:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str) and isinstance(entry.get("text"), str):
            result[entry["id"]] = entry["text"]
    return result


def enrich_feedback(question: str, answer: str, deterministic: dict) -> dict | None:
    """Return reworded strength and improvement text, or None to keep the deterministic feedback."""
    if provider() == "none":
        return None
    prompt = (
        "You are a staff-level IT interview coach. Grade is already decided: "
        f"{deterministic['score']}/100. Rewrite the feedback in plain, specific English. "
        "Return JSON with keys strength_note and improvement_area, each under 300 characters.\n"
        f"Question: {question}\nCandidate answer: {answer[:3000]}\n"
        f"Deterministic strengths: {deterministic['strength_note']}\n"
        f"Deterministic improvement: {deterministic['improvement_area']}"
    )
    try:
        raw = _call_model(prompt, timeout=LIVE_TIMEOUT_SECONDS)
        parsed = json.loads(raw) if raw else None
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, IndexError) as exc:
        log.warning("AI feedback unavailable: %s", exc)
        return None
    if not isinstance(parsed, dict):
        return None
    strength = parsed.get("strength_note")
    improvement = parsed.get("improvement_area")
    if not (isinstance(strength, str) and isinstance(improvement, str)):
        return None
    return {"strength_note": strength[:MAX_FIELD_CHARS], "improvement_area": improvement[:MAX_FIELD_CHARS]}


def generate_question(prompt: str) -> str | None:
    """Return one interview question from the model, or None if AI is unavailable or the reply is unusable."""
    if provider() == "none" or (provider() == "gemini" and not os.environ.get("GEMINI_API_KEY")):
        return None
    try:
        raw = _call_model(prompt, timeout=LIVE_TIMEOUT_SECONDS)
        parsed = json.loads(raw) if raw else None
    except (OSError, TimeoutError, ValueError, KeyError, IndexError, TypeError) as exc:
        log.warning("AI interview question unavailable: %s", exc)
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("question"), str):
        return None
    return parsed["question"]
