import base64
import io
import json
import zipfile

import docx  # python-docx, used only to confirm the generated file opens in a real reader

from apexhire import resume, tailor
from tests.conftest import call

JD = """Senior Backend Engineer. Requirements: Python, PostgreSQL, Redis, Kubernetes, Kafka,
Prometheus observability, and OAuth/OIDC. You will own on-call incident response."""

RESUME = """Ana Rivera | ana@example.com | Senior Backend Engineer
- Built a Python payments service on PostgreSQL that cut p99 latency by 38% across 2M requests per day.
- Designed Redis-backed rate limiting for 12 services, reducing 429 incidents by 70%.
- Responsible for maintaining internal scripts for the team.
- Helped with database migrations and worked on dashboards.
"""


def _audit(resume_text=RESUME, jd=JD):
    return resume.audit(resume_text, jd, "Acme", "Senior Backend Engineer")


def test_draft_never_adds_skills_the_resume_lacks():
    audit = _audit()
    draft = tailor.build_draft(RESUME, audit)
    text = draft["markdown"]
    for missing in audit["missing_keywords"]:
        # Missing JD keywords may appear only in review notes, never in the resume body.
        body = text.split("## Summary")[1].split("## Skills")[0] + text.split("## Skills")[1]
        assert missing not in body, missing
    assert "Kafka" in " ".join(draft["notes"])
    for skill in audit["matched_keywords"]:
        assert skill in text


def test_numbers_come_only_from_the_resume():
    import re
    draft = tailor.build_draft(RESUME, _audit())
    source_numbers = set(re.findall(r"\d+", RESUME))
    for number in re.findall(r"\d+", draft["markdown"]):
        assert number in source_numbers, number


def test_unquantified_bullets_get_placeholders_and_weak_openers_are_tidied():
    draft = tailor.build_draft(RESUME, _audit())
    md = draft["markdown"]
    assert "Responsible for" not in md
    assert "Maintaining internal scripts" in md
    assert "Supported database migrations" in md
    assert tailor.RESULT_PLACEHOLDER in md
    assert draft["placeholder_count"] >= 2


def test_relevant_bullets_are_moved_first():
    draft = tailor.build_draft(RESUME, _audit())
    experience = [s for s in draft["sections"] if s["title"] == "Experience"][0]["lines"]
    assert experience[0].startswith("Built a Python payments service")


def test_header_parsing_keeps_name_and_email():
    draft = tailor.build_draft(RESUME, _audit())
    assert draft["name"] == "Ana Rivera"
    assert any("ana@example.com" in c for c in draft["contact"])


def test_missing_name_and_email_become_placeholders():
    text = "- Built a Python service that cut latency by 40 percent for customers."
    draft = tailor.build_draft(text, _audit(text))
    assert draft["name"] == tailor.NAME_PLACEHOLDER
    assert tailor.EMAIL_PLACEHOLDER in draft["contact"]


def test_docx_opens_in_a_real_reader():
    draft = tailor.build_draft(RESUME, _audit())
    raw = tailor.to_docx(draft)
    assert zipfile.ZipFile(io.BytesIO(raw)).testzip() is None
    document = docx.Document(io.BytesIO(raw))
    text = "\n".join(p.text for p in document.paragraphs)
    assert "Ana Rivera" in text
    assert "Experience" in text
    assert "Built a Python payments service" in text


def test_special_characters_are_escaped_in_docx():
    text = "- Built <script> & a Python tool that cut build time by 30% for engineers."
    draft = tailor.build_draft(text, _audit(text))
    document = docx.Document(io.BytesIO(tailor.to_docx(draft)))
    assert any("<script>" in p.text and "&" in p.text for p in document.paragraphs)


def test_tailor_requires_explicit_permission(user):
    db, token, _ = user
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Acme", "role": "R",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    path = f"/api/resume/audits/{audit['id']}/tailor"
    assert call(db, "POST", path, {}, token=token)[0] == 403
    assert call(db, "POST", path, {"confirmed": "yes"}, token=token)[0] == 403
    status, body = call(db, "POST", path, {"confirmed": True}, token=token)
    assert status == 200
    assert body["markdown"].startswith("# Ana Rivera")
    assert base64.b64decode(body["docx_base64"])[:2] == b"PK"


def test_tailor_is_private_to_the_owner(user):
    db, token, _ = user
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Acme", "role": "R",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    other = call(db, "POST", "/api/auth/register",
                 {"email": "eve@example.com", "name": "Eve", "password": "Other-pass-123"})[1]
    status, _ = call(db, "POST", f"/api/resume/audits/{audit['id']}/tailor", {"confirmed": True}, token=other["token"])
    assert status == 404


def test_old_audits_without_text_are_refused(user):
    db, token, user_id = user
    from apexhire.db import connect
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Acme", "role": "R",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    with connect(db) as conn:
        conn.execute("UPDATE resume_audits SET resume_text = '' WHERE id = ?", (audit["id"],))
    status, body = call(db, "POST", f"/api/resume/audits/{audit['id']}/tailor", {"confirmed": True}, token=token)
    assert status == 409
    assert "Run a new audit" in body["error"]


# ---- AI rewrite path (model call is always mocked; no network) ----

import json as _json
import urllib.error

from apexhire import ai_gateway

FAKE_KEY = "TEST-KEY-DO-NOT-LEAK-123"


def _ai_reply(bullets):
    return _json.dumps({"bullets": [{"id": i, "text": t} for i, t in enumerate(bullets)]})


def _setup_gemini(monkeypatch, reply):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ai_gateway, "_call_model", lambda prompt: reply)


def test_valid_ai_rewrite_is_used(monkeypatch):
    source_bullets = resume.experience_bullets(RESUME)
    reply = _ai_reply([
        "Built a Python payments service on PostgreSQL that cut p99 latency by 38% across 2M requests per day.",
        "Designed Redis-backed rate limiting for 12 services that reduced 429 incidents by 70%.",
        "Maintained internal scripts for the engineering team.",
        "Supported database migrations and dashboard work.",
    ])
    _setup_gemini(monkeypatch, reply)
    payload = tailor.draft_payload(RESUME, _audit())
    assert payload["source"] == "ai"
    assert "Maintained internal scripts for the engineering team" in payload["markdown"]
    assert "Designed Redis-backed rate limiting for 12 services that reduced 429 incidents by 70%" in payload["markdown"]
    assert any("refined by AI" in n for n in payload["notes"])
    assert len(source_bullets) == 4


def test_ai_invented_number_falls_back_for_that_bullet_only(monkeypatch):
    reply = _ai_reply([
        "Built a Python payments service that cut p99 latency by 60% across 5M requests.",  # invented 60, 5
        "Designed Redis-backed rate limiting for 12 services that reduced 429 incidents by 70%.",
        "Maintained internal scripts for the engineering team.",
        "Supported database migrations and dashboard work.",
    ])
    _setup_gemini(monkeypatch, reply)
    markdown = tailor.draft_payload(RESUME, _audit())["markdown"]
    assert "60%" not in markdown and "5M" not in markdown
    assert "Built a Python payments service on PostgreSQL that cut p99 latency by 38%" in markdown
    assert "Designed Redis-backed rate limiting" in markdown


def test_ai_invented_skill_is_rejected(monkeypatch):
    reply = _ai_reply([
        "Built a Python payments service on PostgreSQL and Kafka that cut p99 latency by 38%.",
        "Designed Redis-backed rate limiting for 12 services that reduced 429 incidents by 70%.",
        "Maintained internal scripts for the engineering team.",
        "Supported database migrations and dashboard work.",
    ])
    _setup_gemini(monkeypatch, reply)
    markdown = tailor.draft_payload(RESUME, _audit())["markdown"]
    assert "Kafka" not in markdown
    assert "Built a Python payments service on PostgreSQL that cut p99 latency by 38%" in markdown


def test_ai_contact_text_or_empty_output_is_rejected(monkeypatch):
    reply = _ai_reply(["Ana Rivera | ana@example.com", "", "x", ""])
    _setup_gemini(monkeypatch, reply)
    payload = tailor.draft_payload(RESUME, _audit())
    assert payload["source"] == "rules"
    assert "ana@example.com | " not in payload["markdown"].split("## Summary")[1]


def test_no_provider_means_no_model_call(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "none")

    def boom(prompt):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(ai_gateway, "_call_model", boom)
    payload = tailor.draft_payload(RESUME, _audit())
    assert payload["source"] == "rules"


def test_gemini_without_key_means_no_model_call(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def boom(prompt):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(ai_gateway, "_call_model", boom)
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"


def test_network_failure_and_bad_json_fall_back_to_rules(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)

    def down(prompt):
        raise urllib.error.URLError("unreachable")

    monkeypatch.setattr(ai_gateway, "_call_model", down)
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"

    _setup_gemini(monkeypatch, "not json at all")
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"


def test_api_response_never_contains_the_key(user, monkeypatch):
    db, token, _ = user
    _setup_gemini(monkeypatch, _ai_reply(["Built a Python service on PostgreSQL that cut p99 latency by 38%."]))
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Acme", "role": "R",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    status, body = call(db, "POST", f"/api/resume/audits/{audit['id']}/tailor", {"confirmed": True}, token=token)
    assert status == 200
    assert FAKE_KEY not in _json.dumps(body)
    assert body["source"] in ("ai", "rules")
