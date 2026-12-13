"""Tailored resume tests. Uses a synthetic resume with the same layout as a real one (no personal data).

The model is always mocked, so these tests never touch the network.
"""
import base64
import io
import json
import re
import urllib.error
import zipfile

import docx  # python-docx: confirms the generated Word file opens in a real reader
import pytest

from apexhire import ai_gateway, resume, resume_structure, tailor
from tests.conftest import call

FAKE_KEY = "TEST-KEY-DO-NOT-LEAK-123"

RESUME = """ALEX MORGAN
Principal Engineer – Platform & Reliability  |  Cloud Architecture  |  Incident Leadership
Austin, TX  •  +1 555 0100  •  alex@example.com  •  github.com/alex-example
EXECUTIVE SUMMARY
Platform engineer with 9 years across payments and logistics, running reliable cloud systems on AWS and Google Cloud with Terraform and Kubernetes.
CORE TECHNICAL SKILLS
Cloud Platforms: AWS (EC2, VPC, EKS), Google Cloud (GKE, Cloud Build)
DevOps & Containers: Jenkins, Terraform, Docker, Kubernetes, Helm
SRE & Observability: Prometheus, Grafana, Opsgenie, Incident Management & RCA
Languages: Python, Java, Bash
PROFESSIONAL EXPERIENCE
Acme Cloud  |  Austin, TXMar 2021 – Present
Site Reliability Lead
Payments platform handling about 2M requests per day.
•  Built a Python payments service on PostgreSQL that cut p99 latency by 38% across 2M requests per day.
•  Responsible for maintaining internal scripts for the team.
•  Designed Redis-backed rate limiting for 12 services, reducing 429 incidents by 70%.
•  Operated Prometheus and Grafana observability for incident response.
Globex  |  Denver, CO, USAJan 2017 – Feb 2021
DevOps Engineer
•  Automated Terraform provisioning for 40 environments.
•  Worked on Jenkins pipelines.
EDUCATION & CERTIFICATIONS
B.Sc. in Computer Science — State University | 2016
Certified Kubernetes Administrator | Issued 2022
"""

JD = """Senior Site Reliability Engineer at Initech. Requirements: Google Cloud, Kubernetes, Terraform,
Prometheus, incident response, Python, PostgreSQL, and on-call ownership."""


def _audit(resume_text=RESUME, jd=JD, company="Initech", role="Senior Site Reliability Engineer"):
    return resume.audit(resume_text, jd, company, role)


def _numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def _terms(text):
    return {label for label in resume.lexicon_labels() if resume.term_present(label, text)}


# ---------- parsing ----------

def test_parser_finds_name_contact_sections_and_bullets():
    parsed = resume_structure.parse(RESUME)
    assert parsed.name == "ALEX MORGAN"
    assert "alex@example.com" in parsed.contact
    kinds = [s.kind for s in parsed.sections]
    assert kinds == ["summary", "skills", "experience", "other"]
    assert len(resume_structure.experience_bullets(RESUME)) == 6


def test_audit_counts_only_experience_bullets():
    assert len(resume._bullets(RESUME)) == 6  # not the summary, skills, headers or education


def test_glued_dates_are_separated():
    assert resume_structure.clean_line("Acme  |  Austin, TXMar 2021 – Present") == "Acme | Austin, TX | Mar 2021 – Present"
    assert resume_structure.clean_line("Globex | Denver, CO, USAJan 2017 – Feb 2021") == "Globex | Denver, CO, USA | Jan 2017 – Feb 2021"
    assert resume_structure.clean_line("Information Technology2014") == "Information Technology | 2014"
    assert resume_structure.clean_line("Certified Kubernetes Administrator | Issued 2022") == "Certified Kubernetes Administrator | Issued 2022"


# ---------- draft content ----------

def test_job_headers_are_copied_with_dates_separated():
    draft = tailor.build_draft(RESUME, _audit())
    jobheads = [b["text"] for b in draft["blocks"] if b["type"] == "jobhead"]
    assert "Acme Cloud | Austin, TX | Mar 2021 – Present" in jobheads
    assert "Globex | Denver, CO, USA | Jan 2017 – Feb 2021" in jobheads
    assert "Payments platform handling about 2M requests per day." in [
        b["text"] for b in draft["blocks"] if b["type"] == "desc"]


def test_draft_adds_no_numbers_terms_or_names_the_resume_lacks():
    markdown = tailor.draft_payload(RESUME, _audit())["markdown"]
    assert _numbers(markdown) <= _numbers(RESUME)
    assert _terms(markdown) <= _terms(RESUME)
    assert "Initech" not in markdown  # the target company is never put into the resume
    assert "Kafka" not in markdown and "Spark" not in markdown


def test_every_experience_bullet_is_kept_exactly_once():
    draft = tailor.build_draft(RESUME, _audit())
    bullets = [b["text"] for b in draft["blocks"] if b["type"] == "bullet"]
    assert len(bullets) == 6
    assert len(set(bullets)) == 6


def test_within_a_job_the_most_relevant_bullet_comes_first():
    draft = tailor.build_draft(RESUME, _audit())
    acme = []
    current = None
    for block in draft["blocks"]:
        if block["type"] == "jobhead":
            current = block["text"]
        if block["type"] == "bullet" and current and current.startswith("Acme"):
            acme.append(block["text"])
    labels = _audit()["matched_keywords"] + _audit()["missing_keywords"]
    scores = [sum(1 for l in labels if resume.term_present(l, text)) for text in acme]
    assert scores == sorted(scores, reverse=True)


def test_body_has_no_placeholders_and_missing_results_go_to_the_checklist():
    payload = tailor.draft_payload(RESUME, _audit())
    assert "[" not in payload["markdown"]
    assert payload["placeholder_count"] == 0
    assert payload["results_needed"]
    # Same rule as the audit: a bullet needs a result unless it has both a number and an impact unit.
    assert all(not resume._is_quantified(text) for text in payload["results_needed"])
    assert any("Worked on Jenkins pipelines" in text for text in payload["results_needed"])
    assert any("Automated Terraform provisioning for 40 environments" in text for text in payload["results_needed"])


def test_skills_keep_the_same_items_and_put_matching_ones_first():
    draft = tailor.build_draft(RESUME, _audit())
    lines = {b["label"]: b["text"] for b in draft["blocks"] if b["type"] == "skill"}
    split = resume_structure._split_skill_items
    assert set(split(lines["Cloud Platforms"])) == {"AWS (EC2, VPC, EKS)", "Google Cloud (GKE, Cloud Build)"}
    assert lines["Cloud Platforms"].startswith("Google Cloud")  # the job's cloud comes first
    assert split(lines["DevOps & Containers"])[0] in {"Kubernetes", "Terraform"}
    original_items = {"Jenkins", "Terraform", "Docker", "Kubernetes", "Helm"}
    assert set(split(lines["DevOps & Containers"])) == original_items


def test_summary_is_kept_verbatim_without_ai():
    draft = tailor.build_draft(RESUME, _audit())
    assert "Platform engineer with 9 years across payments and logistics" in draft["markdown"]


def test_notes_are_honest_about_what_changed():
    notes = " ".join(tailor.draft_payload(RESUME, _audit())["notes"])
    assert "Nothing was added" in notes
    assert "Job titles, companies, dates" in notes


# ---------- Word file ----------

def test_docx_is_a_valid_template():
    draft = tailor.build_draft(RESUME, _audit())
    raw = tailor.to_docx(draft)
    assert zipfile.ZipFile(io.BytesIO(raw)).testzip() is None
    document = docx.Document(io.BytesIO(raw))
    text = "\n".join(p.text for p in document.paragraphs)
    assert "ALEX MORGAN" in text
    assert "PROFESSIONAL EXPERIENCE" in text
    assert "Acme Cloud | Austin, TX" in text and "Mar 2021 – Present" in text
    assert "Built a Python payments service" in text
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        document_xml = archive.read("word/document.xml").decode("utf-8")
        styles_xml = archive.read("word/styles.xml").decode("utf-8")
    assert 'w:tab w:val="right"' in document_xml  # dates sit on the right margin
    assert 'w:pgMar w:top="720"' in document_xml  # 0.5 inch top and bottom margins
    assert 'w:ascii="Calibri"' in styles_xml


def test_docx_text_matches_markdown_bullets():
    draft = tailor.build_draft(RESUME, _audit())
    document = docx.Document(io.BytesIO(tailor.to_docx(draft)))
    docx_text = "\n".join(p.text for p in document.paragraphs)
    for block in draft["blocks"]:
        if block["type"] == "bullet":
            assert block["text"] in docx_text


def test_special_characters_are_escaped_in_docx():
    text = "ALEX MORGAN\n\nPROFESSIONAL EXPERIENCE\nAcme | Austin, TX\n• Built <script> & a Python tool that cut build time by 30% for engineers.\n"
    draft = tailor.build_draft(text, _audit(text))
    document = docx.Document(io.BytesIO(tailor.to_docx(draft)))
    assert any("<script>" in p.text and "&" in p.text for p in document.paragraphs)


# ---------- AI step (model always mocked) ----------

def _ai_items(mapping):
    return json.dumps({"items": [{"id": k, "text": v} for k, v in mapping.items()]})


def _setup_gemini(monkeypatch, reply):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ai_gateway, "_call_model", lambda prompt, **_: reply)


GOOD = {
    "b0": "Built a Python payments service on PostgreSQL that cut p99 latency by 38% across 2M requests per day.",
    "b1": "Maintained internal scripts used by the team.",
    "b2": "Designed Redis-backed rate limiting for 12 services that reduced 429 incidents by 70%.",
    "b3": "Ran Prometheus and Grafana observability to lead incident response.",
    "b4": "Automated Terraform provisioning for 40 environments.",
    "b5": "Maintained Jenkins pipelines for the team.",
    "summary": "Platform engineer with 9 years across payments and logistics, running reliable AWS and Google Cloud systems with Terraform and Kubernetes.",
}


def test_valid_ai_rewrites_are_used(monkeypatch):
    _setup_gemini(monkeypatch, _ai_items(GOOD))
    payload = tailor.draft_payload(RESUME, _audit())
    assert payload["source"] == "ai"
    assert "Ran Prometheus and Grafana observability to lead incident response." in payload["markdown"]
    assert "reliable AWS and Google Cloud systems" in payload["markdown"]


def test_ai_invented_number_keeps_original_for_that_bullet(monkeypatch):
    reply = dict(GOOD, b0="Built a Python payments service that cut p99 latency by 60% across 5M requests.")
    _setup_gemini(monkeypatch, _ai_items(reply))
    markdown = tailor.draft_payload(RESUME, _audit())["markdown"]
    assert "60%" not in markdown and "5M" not in markdown
    assert "Built a Python payments service on PostgreSQL that cut p99 latency by 38%" in markdown


def test_ai_invented_skill_is_rejected(monkeypatch):
    reply = dict(GOOD, b0="Built a Python payments service on PostgreSQL and Kafka that cut p99 latency by 38%.")
    _setup_gemini(monkeypatch, _ai_items(reply))
    assert "Kafka" not in tailor.draft_payload(RESUME, _audit())["markdown"]


def test_ai_mentioning_the_target_company_is_rejected(monkeypatch):
    reply = dict(GOOD, summary="Platform engineer at Initech with 9 years across payments and logistics systems.")
    _setup_gemini(monkeypatch, _ai_items(reply))
    markdown = tailor.draft_payload(RESUME, _audit())["markdown"]
    assert "Initech" not in markdown
    assert "Platform engineer with 9 years" in markdown


def test_empty_or_contact_like_ai_output_is_rejected(monkeypatch):
    reply = {"b0": "ana@example.com | Alex", "b1": "x", "summary": ""}
    _setup_gemini(monkeypatch, _ai_items(reply))
    payload = tailor.draft_payload(RESUME, _audit())
    assert payload["source"] == "rules"
    assert "ana@example.com" not in payload["markdown"]


def test_no_provider_means_no_model_call(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "none")

    def boom(prompt, **_):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(ai_gateway, "_call_model", boom)
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"


def test_gemini_without_key_means_no_model_call(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def boom(prompt, **_):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(ai_gateway, "_call_model", boom)
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"


def test_network_failure_and_bad_json_fall_back_to_rules(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)

    def down(prompt, **_):
        raise urllib.error.URLError("unreachable")

    monkeypatch.setattr(ai_gateway, "_call_model", down)
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"
    _setup_gemini(monkeypatch, "not json at all")
    assert tailor.draft_payload(RESUME, _audit())["source"] == "rules"


def test_api_response_never_contains_the_key(user, monkeypatch):
    db, token, _ = user
    _setup_gemini(monkeypatch, _ai_items(GOOD))
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Initech", "role": "Senior SRE",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    status, body = call(db, "POST", f"/api/resume/audits/{audit['id']}/tailor", {"confirmed": True}, token=token)
    assert status == 200
    assert FAKE_KEY not in json.dumps(body)


# ---------- permission and ownership (API) ----------

def test_tailor_requires_explicit_permission(user):
    db, token, _ = user
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Initech", "role": "Senior SRE",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    path = f"/api/resume/audits/{audit['id']}/tailor"
    assert call(db, "POST", path, {}, token=token)[0] == 403
    assert call(db, "POST", path, {"confirmed": "yes"}, token=token)[0] == 403
    status, body = call(db, "POST", path, {"confirmed": True}, token=token)
    assert status == 200
    assert "ALEX MORGAN" in body["markdown"]
    assert base64.b64decode(body["docx_base64"])[:2] == b"PK"
    assert body["results_needed"]


def test_tailor_is_private_to_the_owner(user):
    db, token, _ = user
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Initech", "role": "Senior SRE",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    other = call(db, "POST", "/api/auth/register",
                 {"email": "eve@example.com", "name": "Eve", "password": "Other-pass-123"})[1]
    status, _ = call(db, "POST", f"/api/resume/audits/{audit['id']}/tailor", {"confirmed": True},
                     token=other["token"])
    assert status == 404


def test_old_audits_without_text_are_refused(user):
    db, token, _ = user
    from apexhire.db import connect
    _, audit = call(db, "POST", "/api/resume/audit", {"company": "Initech", "role": "Senior SRE",
                    "jd_text": JD, "resume_text": RESUME}, token=token)
    with connect(db) as conn:
        conn.execute("UPDATE resume_audits SET resume_text = '' WHERE id = ?", (audit["id"],))
    status, body = call(db, "POST", f"/api/resume/audits/{audit['id']}/tailor", {"confirmed": True}, token=token)
    assert status == 409
    assert "Run a new audit" in body["error"]


# ---------- quality gate and prompt standard ----------

def test_buzzwords_and_weak_openers_are_rejected():
    source = "Responsible for maintaining internal scripts for the team."
    assert tailor.accept_rewrite(source, "Responsible for maintaining internal scripts for the team.", "", "") is None
    assert tailor.accept_rewrite(source, "Built a results-driven team of internal scripts for the team.", "", "") is None
    assert tailor.accept_rewrite(source, "Maintained internal scripts used across the engineering team.", "", "")


def test_prompt_states_the_quality_standard(monkeypatch):
    seen = {}

    def capture(prompt, **_):
        seen["prompt"] = prompt
        return None

    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ai_gateway, "_call_model", capture)
    tailor.draft_payload(RESUME, _audit())
    prompt = seen["prompt"]
    assert "Facts only" in prompt
    assert "Never use these words" in prompt
    assert "responsible for" in prompt


def test_audit_suggestion_keeps_the_candidates_own_wording():
    audit = _audit()
    bullet = "Responsible for maintaining internal scripts for the team."
    rewrite = next(r for r in audit["rewrites"] if r["before"] == bullet)
    assert rewrite["after"].startswith("Responsible for maintaining internal scripts for the team, resulting in")
    assert "Accomplished" not in rewrite["after"]
