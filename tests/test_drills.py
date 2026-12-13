"""Drills built from the candidate's resume audit and last interview. The AI model is never called here."""
from apexhire import drills
from tests.conftest import call
from tests.test_rounds import JD, RESUME, STRONG, WEAK

DATA_JD = """Data Analyst at Globex. Write SQL against Postgres, build Tableau dashboards, Python with pandas,
and explain A/B test results to product managers."""


def _audit(db, token, jd=JD, role="Senior Site Reliability Engineer", company="Initech"):
    status, body = call(db, "POST", "/api/resume/audit",
                        {"company": company, "role": role, "resume_text": RESUME, "jd_text": jd}, token=token)
    assert status == 200, body
    return body


def test_no_drills_until_there_is_a_resume_audit_or_interview(user):
    db, token, _ = user
    status, body = call(db, "GET", "/api/drills", token=token)
    assert status == 200
    assert body["targets"] == [] and body["source"] is None
    status, body = call(db, "POST", "/api/drills/next", {}, token=token)
    assert status == 409


def test_drills_come_from_the_job_and_the_resume(user):
    db, token, _ = user
    audit = _audit(db, token)
    status, body = call(db, "GET", "/api/drills", token=token)
    assert status == 200
    assert body["source"]["company"] == "Initech" and body["source"]["audit_id"] == audit["id"]
    topics = {t["topic"].lower(): t for t in body["targets"]}
    # Kafka is in the job but not the resume: a gap drill. Kubernetes is on both: be ready to be tested on it.
    missing = [t for t in body["targets"] if t["reason"] == "missing"]
    claimed = [t for t in body["targets"] if t["reason"] == "claimed"]
    assert missing and all(t["kind"] == "gap" for t in missing)
    assert claimed and {t["kind"] for t in claimed} <= {"technical", "design", "scenario", "resume", "coding"}
    assert any("kafka" in name for name in topics)
    assert any("kubernetes" in name for name in topics)
    assert all(t["level"] == "easy" for t in body["targets"])
    assert body["sql"] is False  # nothing about SQL or databases in this job or resume


def test_sql_lab_is_offered_only_when_the_job_needs_it(user):
    db, token, _ = user
    _audit(db, token, jd=DATA_JD, role="Data Analyst", company="Globex")
    status, body = call(db, "GET", "/api/drills", token=token)
    assert status == 200 and body["sql"] is True


def test_a_drill_is_asked_about_the_target_and_scored_with_the_interview_rubric(user):
    db, token, _ = user
    _audit(db, token)
    status, plan = call(db, "GET", "/api/drills", token=token)
    target = next(t for t in plan["targets"] if t["reason"] == "claimed")
    status, q = call(db, "POST", "/api/drills/next", {"topic": target["topic"], "kind": target["kind"]}, token=token)
    assert status == 200, q
    assert q["drill"]["topic"] == target["topic"] and q["difficulty"] == "easy"
    assert q["question_id"] == f"drill|{target['kind']}|easy|{target['topic']}"
    if target["kind"] != "coding":
        assert target["topic"].lower() in q["text"].lower()
    status, result = call(db, "POST", "/api/interview/answer",
                          {"question_hash": q["question_hash"], "answer": STRONG}, token=token)
    assert status == 200, result
    assert 0 <= result["score"] <= 100 and result["readiness_index"] is not None


def test_drill_level_climbs_after_a_strong_answer_and_drops_after_a_weak_one(user, monkeypatch):
    db, token, _ = user
    _audit(db, token)
    _, plan = call(db, "GET", "/api/drills", token=token)
    target = plan["targets"][0]
    body = {"topic": target["topic"], "kind": target["kind"]}

    def ask_and_answer(score):
        import apexhire.interview as interview_mod
        _, q = call(db, "POST", "/api/drills/next", body, token=token)
        original = interview_mod.score_answer
        monkeypatch.setattr(interview_mod, "score_answer",
                            lambda template, answer: dict(original(template, answer), score=score))
        status, result = call(db, "POST", "/api/interview/answer",
                              {"question_hash": q["question_hash"], "answer": STRONG}, token=token)
        assert status == 200, result
        monkeypatch.setattr(interview_mod, "score_answer", original)
        return q

    first = ask_and_answer(90)
    assert first["difficulty"] == "easy"
    _, plan = call(db, "GET", "/api/drills", token=token)
    after = next(t for t in plan["targets"] if t["topic"] == target["topic"])
    # A strong gap answer turns the gap into a technical drill; either way the level rises.
    assert after["level"] == "medium" and after["last_score"] == 90
    if target["kind"] == "gap":
        assert after["kind"] == "technical"
    second = ask_and_answer(20)
    assert second["difficulty"] == "medium"
    _, plan = call(db, "GET", "/api/drills", token=token)
    after = next(t for t in plan["targets"] if t["topic"] == target["topic"])
    assert after["level"] == "easy"


def test_drills_never_repeat_a_question(user):
    db, token, _ = user
    _audit(db, token)
    _, plan = call(db, "GET", "/api/drills", token=token)
    body = {"topic": plan["targets"][0]["topic"], "kind": plan["targets"][0]["kind"]}
    seen = set()
    for _ in range(6):
        status, q = call(db, "POST", "/api/drills/next", body, token=token)
        assert status == 200, q
        assert q["text"] not in seen
        seen.add(q["text"])


def test_the_last_interview_steers_the_drills(user):
    db, token, _ = user
    _audit(db, token)
    status, created = call(db, "POST", "/api/rounds", {"company": "Initech", "role": "Senior Site Reliability Engineer",
                                                       "level": "easy", "jd_text": JD, "resume_text": RESUME}, token=token)
    assert status == 200
    for _ in range(6):
        status, body = call(db, "POST", f"/api/rounds/{created['id']}/answer", {"answer": WEAK}, token=token)
        assert status == 200, body
        if body.get("finished"):
            break
    status, plan = call(db, "GET", "/api/drills", token=token)
    assert status == 200
    reasons = [t["reason"] for t in plan["targets"]]
    assert "weak" in reasons or "unmentioned" in reasons
    assert plan["source"]["last_interview"]


def test_unknown_drill_ids_are_not_scored():
    assert drills.template_for("be-idem", "x") is None
    assert drills.template_for("drill|nope|easy|x", "x") is None
    assert drills.template_for("drill|gap|legendary|x", "x") is None
    template = drills.template_for("drill|gap|hard|Kafka", "Question?")
    assert template[2] == "problem" and template[3] == "hard"


def test_drills_are_private(user):
    db, token, _ = user
    _audit(db, token)
    other_token = call(db, "POST", "/api/auth/register",
                       {"email": "drills2@example.com", "name": "Other", "password": "Other-pass-123"})[1]["token"]
    status, plan = call(db, "GET", "/api/drills", token=other_token)
    assert status == 200 and plan["targets"] == []
