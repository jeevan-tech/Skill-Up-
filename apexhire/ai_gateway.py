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


def _post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - configured endpoint
        return json.loads(response.read().decode("utf-8"))


def _call_model(prompt: str) -> str | None:
    current = provider()
    if current == "ollama":
        base = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
        model = os.environ.get("OLLAMA_MODEL", "llama3.1:8b")
        body = _post_json(f"{base}/api/generate",
                          {"model": model, "prompt": prompt, "format": "json", "stream": False})
        return body.get("response")
    if current == "gemini":
        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            return None
        model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        body = _post_json(
            url,
            {"contents": [{"parts": [{"text": prompt}]}],
             "generationConfig": {"responseMimeType": "application/json"}},
            headers={"x-goog-api-key": key},
        )
        return body["candidates"][0]["content"]["parts"][0]["text"]
    return None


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
        raw = _call_model(prompt)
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
