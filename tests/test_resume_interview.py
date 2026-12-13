import base64
import io
import zipfile

from apexhire import interview, resume
from apexhire.db import connect
from tests.conftest import call

JD = """Senior Backend Engineer at a payments company.
Requirements: Python, PostgreSQL, Redis, Kubernetes, Kafka, observability with Prometheus, and OAuth/OIDC.
You will design distributed systems and own on-call incident response."""

STRONG = """Ana Rivera | ana@example.com | Senior Backend Engineer
Experience
- Built a Python payments service on PostgreSQL that cut p99 latency by 38% across 2M requests per day.
- Designed Redis-backed rate limiting for 12 services, reducing 429 incidents by 70% in one quarter.
- Migrated 14 workloads to Kubernetes with Helm, lowering monthly cloud cost by $42k.
- Implemented Kafka consumers with idempotent handlers; processed 90M events with zero duplicate writes.
- Led on-call incident response and wrote postmortems that shortened MTTR from 90 to 25 minutes.
- Added Prometheus and Grafana observability; alert noise dropped 60% after tuning SLO burn rates.
- Shipped OAuth/OIDC single sign-on used by 40,000 enterprise users with a 99.95% uptime SLA.
Skills: Python, PostgreSQL, Redis, Kubernetes, Kafka, Prometheus, OAuth, system design.
"""

WEAK = """Sam Lee
Hard-working team player, passionate about technology. Responsible for backend stuff.
- Responsible for maintaining some Python scripts for the team.
- Helped with database tasks and worked on various projects.
- Assisted with deployments as needed.
"""


def _docx_bytes(paragraphs):
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_strong_resume_outscores_weak_one():
    strong = resume.audit(STRONG, JD, "Acme", "Senior Backend Engineer")
    weak = resume.audit(WEAK, JD, "Acme", "Senior Backend Engineer")
    assert strong["match_score"] > weak["match_score"]
    assert strong["verdict"] == "STRONG MATCH"
    assert weak["verdict"] == "HIGH RISK"
    assert "Python" in strong["matched_keywords"]
    assert "Kafka" in strong["matched_keywords"]
    assert "Kubernetes" in weak["missing_keywords"]


def test_weak_resume_gets_specific_mistakes_and_rewrites():
    weak = resume.audit(WEAK, JD, "Acme", "Senior Backend Engineer")
    titles = {m["title"] for m in weak["mistakes"]}
    assert "No contact email detected" in titles
    assert "Most bullets lack measurable impact" in titles
    assert any("Responsible" in t for t in titles)
    assert weak["rewrites"], "bullets without metrics must get XYZ rewrites"
    assert "[measurable outcome" in weak["rewrites"][0]["after"]  # no invented numbers


def test_rewrites_never_invent_numbers():
    weak = resume.audit(WEAK, JD, "Acme", "Senior Backend Engineer")
    for rewrite in weak["rewrites"]:
        assert "[" in rewrite["after"]
        assert not any(ch.isdigit() for ch in rewrite["after"])


def test_jd_without_it_keywords_is_flagged_not_guessed():
    result = resume.audit(STRONG, "We need a friendly person to help customers with parcels and returns.", "Acme", "Helper")
    assert any(m["title"].startswith("Job description has no recognised") for m in result["mistakes"])


def test_too_short_inputs_rejected():
    import pytest
    from apexhire.errors import ApiError

    with pytest.raises(ApiError):
        resume.audit("tiny", JD, "Acme", "Role")
    with pytest.raises(ApiError):
        resume.audit(STRONG, "short", "Acme", "Role")


def test_docx_upload_is_parsed():
    raw = _docx_bytes(["Ana Rivera", "Built a Python service that cut latency by 40%."])
    text = resume.decode_upload("resume.docx", base64.b64encode(raw).decode())
    assert "Ana Rivera" in text and "Python service" in text


def test_text_upload_and_unsupported_format():
    import pytest
    from apexhire.errors import ApiError

    text = resume.decode_upload("cv.md", base64.b64encode(b"# Ana\nBuilt Redis caching").decode())
    assert "Redis caching" in text
    with pytest.raises(ApiError) as err:
        resume.decode_upload("evil.exe", base64.b64encode(b"MZ").decode())
    assert err.value.status == 400


def test_board_sync_adds_items_once_and_resolves_gaps(user):
    db, token, _ = user
    status, result = call(db, "POST", "/api/resume/audit", {
        "company": "Acme", "role": "Senior Backend Engineer", "jd_text": JD, "resume_text": WEAK,
    }, token=token)
    assert status == 200
    counts_first = result["board"]["items"]
    assert counts_first["critical"] + counts_first["improve"] > 0

    _, board = call(db, "GET", "/api/board", token=token)
    before = sum(board["counts"].values())
    call(db, "POST", "/api/resume/audit", {
        "company": "Acme", "role": "Senior Backend Engineer", "jd_text": JD, "resume_text": WEAK,
    }, token=token)
    _, board_again = call(db, "GET", "/api/board", token=token)
    assert sum(board_again["counts"].values()) == before, "re-auditing must not duplicate board items"

    # A resume that now mentions Kubernetes resolves the Kubernetes gap item.
    call(db, "POST", "/api/resume/audit", {
        "company": "Acme", "role": "Senior Backend Engineer", "jd_text": JD,
        "resume_text": WEAK + "\n- Deployed services on Kubernetes with rolling updates and health checks.",
    }, token=token)
    _, board_final = call(db, "GET", "/api/board", token=token)
    fixed_titles = [i["title"] for i in board_final["columns"]["fixed"]]
    assert "Show evidence of Kubernetes" in fixed_titles


def test_board_move_and_ownership(user):
    db, token, _ = user
    call(db, "POST", "/api/resume/audit", {"company": "A", "role": "R", "jd_text": JD, "resume_text": WEAK}, token=token)
    _, board = call(db, "GET", "/api/board", token=token)
    item_id = board["columns"]["critical"][0]["id"]
    assert call(db, "PATCH", f"/api/board/{item_id}", {"column_state": "fixed"}, token=token)[0] == 200
    assert call(db, "PATCH", f"/api/board/{item_id}", {"column_state": "nope"}, token=token)[0] == 400
    other = call(db, "POST", "/api/auth/register",
                 {"email": "bo@example.com", "name": "Bo", "password": "Other-pass-123"})[1]
    assert call(db, "PATCH", f"/api/board/{item_id}", {"column_state": "critical"}, token=other["token"])[0] == 404


def test_zero_repeat_questions_until_bank_is_exhausted(user):
    db, token, _ = user
    call(db, "PUT", "/api/profile", {"track_id": "backend", "target_company": "Acme"}, token=token)
    seen = set()
    backend_templates = [t for t in interview.TEMPLATES if t[1] == "backend"]
    # Templates without a {scenario} slot render identically, so count distinct texts only.
    distinct_texts = {interview.LENSES[0] + interview.render(t, "Acme", s, None)
                      for t in backend_templates for s in interview.SCENARIOS}
    expected = len(distinct_texts) * len(interview.LENSES)
    for _ in range(expected):
        status, q = call(db, "POST", "/api/interview/next", {}, token=token)
        assert status == 200
        assert q["text"] not in seen, "a question must never repeat for the same user"
        seen.add(q["text"])
        assert "target company" not in q["text"].lower(), "placeholder must be replaced with the company name"
    assert len(seen) == expected
    status, body = call(db, "POST", "/api/interview/next", {}, token=token)
    assert status == 409
    assert "No unserved questions" in body["error"]


def test_answer_scoring_orders_strong_above_weak_and_updates_skills(user):
    db, token, _ = user
    call(db, "PUT", "/api/profile", {"track_id": "backend"}, token=token)
    _, q1 = call(db, "POST", "/api/interview/next", {}, token=token)
    strong_answer = (
        "Previously at our payments company we had duplicate charges during retries. "
        "I added an idempotency key on every create request, enforced by a unique constraint in PostgreSQL. "
        "The client retries with the same key, so a replay returns the stored response instead of charging twice. "
        "For timeouts, the write is atomic, so either the row exists or the request never happened, which means we "
        "trade a little extra latency for correctness. The result was zero duplicate charges across 40 million requests."
    )
    status, weak = call(db, "POST", "/api/interview/answer",
                        {"question_hash": q1["question_hash"], "answer": "um like you just retry it I guess"}, token=token)
    assert status == 200
    assert weak["score"] < 40
    assert weak["feedback_source"] == "deterministic"

    _, q2 = call(db, "POST", "/api/interview/next", {}, token=token)
    status, strong = call(db, "POST", "/api/interview/answer",
                          {"question_hash": q2["question_hash"], "answer": strong_answer}, token=token)
    assert status == 200
    assert strong["score"] > weak["score"] + 20
    assert strong["improvement_area"]
    _, dashboard = call(db, "GET", "/api/dashboard", token=token)
    assert dashboard["answered"] == 2
    assert len(dashboard["trajectory"]) == 2


def test_answer_guards(user):
    db, token, _ = user
    _, q = call(db, "POST", "/api/interview/next", {}, token=token)
    assert call(db, "POST", "/api/interview/answer", {"question_hash": q["question_hash"], "answer": "   "}, token=token)[0] == 400
    assert call(db, "POST", "/api/interview/answer", {"question_hash": "f" * 64, "answer": "anything here"}, token=token)[0] == 404
    assert call(db, "POST", "/api/interview/answer", {"question_hash": "bad", "answer": "x"}, token=token)[0] == 400
    assert call(db, "POST", "/api/interview/answer", {"question_hash": q["question_hash"], "answer": "A proper answer with several words in it."}, token=token)[0] == 200
    assert call(db, "POST", "/api/interview/answer", {"question_hash": q["question_hash"], "answer": "Trying again now with more words."}, token=token)[0] == 409


def test_focus_keyword_from_audit_tailors_question(user):
    db, token, _ = user
    call(db, "POST", "/api/resume/audit", {"company": "Acme", "role": "R", "jd_text": JD, "resume_text": WEAK}, token=token)
    expected_focus = resume.audit(WEAK, JD, "Acme", "R")["missing_keywords"][0]
    _, q = call(db, "POST", "/api/interview/next", {}, token=token)
    assert q["focus_keyword"] == expected_focus
    assert f"Your target JD emphasizes {expected_focus}" in q["text"]


def test_render_keeps_company_name_and_scenario():
    template = interview.TEMPLATES[0]
    text = interview.render(template, "Stripe Clone", interview.SCENARIOS[0], None)
    assert text.startswith("Stripe Clone is building")
    assert "40,000 requests per minute" in text
    assert "{" not in text


def test_score_answer_empty_and_perfect_paths():
    template = interview.TEMPLATE_BY_ID["be-lru"]
    assert interview.score_answer(template, "idk")["score"] == 0
    perfect = (
        "When the cache is full I need the least recently used entry removed. I would use a hash map for constant "
        "time lookup and a doubly linked list so that moving an entry to the head and evicting the tail are both O(1). "
        "Edge cases to unit test: capacity of one, repeated keys updating recency, an empty cache, and eviction order "
        "after many gets. The result is predictable latency under load, which means a stable 99.9 percent hit rate "
        "on our 2 GB benchmark instead of the trade-off of a slower sorted structure, versus a naive list."
    )
    assert interview.score_answer(template, perfect)["score"] >= 85


def test_answers_are_stored_for_the_ledger(user):
    db, token, _ = user
    _, q = call(db, "POST", "/api/interview/next", {}, token=token)
    call(db, "POST", "/api/interview/answer", {"question_hash": q["question_hash"],
         "answer": "We had a retry storm, so I added jittered backoff and a circuit breaker with a timeout budget."}, token=token)
    _, ledger = call(db, "GET", "/api/ledger", token=token)
    assert len(ledger["items"]) == 1
    assert ledger["items"][0]["score"] is not None
    assert ledger["items"][0]["question_text"] == q["text"]
    with connect(db) as conn:
        unanswered_in_ledger = conn.execute(
            "SELECT COUNT(*) AS n FROM qa_items WHERE answered_at IS NOT NULL AND score IS NULL").fetchone()["n"]
    assert unanswered_in_ledger == 0
