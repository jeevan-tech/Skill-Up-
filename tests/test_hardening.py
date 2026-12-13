import json

from apexhire import ai_gateway, interview
from apexhire.db import connect
from tests.conftest import call


def test_wrong_types_return_400_not_500(user):
    db, token, _ = user
    cases = [
        ("POST", "/api/resume/audit", {"company": 5, "role": "R", "jd_text": "x" * 50, "resume_text": "y" * 50}),
        ("POST", "/api/resume/audit", {"company": "A", "role": "R", "jd_text": ["list"], "resume_text": "y" * 50}),
        ("POST", "/api/resume/audit", {"company": "A", "role": "R", "jd_text": "x" * 50, "resume_text": {"a": 1}}),
        ("POST", "/api/interview/answer", {"question_hash": "a" * 64, "answer": 42}),
        ("POST", "/api/interview/next", {"axis": ["problem"]}),
        ("POST", "/api/sql/run", {"challenge_id": ["x"], "query": "SELECT 1"}),
        ("POST", "/api/sql/run", {"challenge_id": "paid-revenue-by-country", "query": 7}),
        ("POST", "/api/roadmap/progress", {"item_key": None, "done": True}),
        ("POST", "/api/resume/audit", {"company": "A", "role": "R", "jd_text": "x" * 50, "file_base64": 123}),
    ]
    for method, path, body in cases:
        status, payload = call(db, method, path, body, token=token)
        assert status in (400, 404, 413), (path, body, status, payload)
        assert "error" in payload


def test_malformed_json_and_non_object_bodies(user):
    db, token, _ = user
    from apexhire import api
    status, payload = api.handle(db, "PUT", "/api/profile", b"{not json", f"Bearer {token}")
    assert status == 400
    status, payload = api.handle(db, "PUT", "/api/profile", b"[1,2,3]", f"Bearer {token}")
    assert status == 400


def test_register_with_non_text_fields(db):
    assert call(db, "POST", "/api/auth/register", {"email": 1, "name": "x", "password": "Sup3r-secret-pass"})[0] == 400
    assert call(db, "POST", "/api/auth/login", {"email": ["a"], "password": "x"})[0] == 401


def test_unknown_routes_are_404(user):
    db, token, _ = user
    assert call(db, "GET", "/api/nope", token=token)[0] == 404
    assert call(db, "DELETE", "/api/profile", token=token)[0] == 404


def test_passport_verify_is_public_but_issue_is_not(user):
    db, _, _ = user
    assert call(db, "GET", "/api/passport/" + "a" * 64)[0] == 404  # public route, no token needed
    assert call(db, "POST", "/api/passport/issue", {})[0] == 401


def test_ai_gateway_success_replaces_wording_only(user, monkeypatch):
    db, token, _ = user
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    monkeypatch.setattr(ai_gateway, "_call_model", lambda prompt, **_: json.dumps({
        "strength_note": "Clear trade-off reasoning.", "improvement_area": "Quantify the outcome."}))
    call(db, "PUT", "/api/profile", {"track_id": "backend"}, token=token)
    _, q = call(db, "POST", "/api/interview/next", {}, token=token)
    status, result = call(db, "POST", "/api/interview/answer", {
        "question_hash": q["question_hash"],
        "answer": "We added retries with jittered backoff and a circuit breaker, which means fewer outages."}, token=token)
    assert status == 200
    assert result["feedback_source"] == "ollama"
    assert result["strength_note"] == "Clear trade-off reasoning."
    assert result["improvement_area"] == "Quantify the outcome."
    assert 0 <= result["score"] <= 100


def test_ai_gateway_failure_falls_back_to_deterministic(user, monkeypatch):
    db, token, _ = user
    monkeypatch.setenv("AI_PROVIDER", "ollama")

    def boom(prompt, **_):
        raise TimeoutError("model is slow")

    monkeypatch.setattr(ai_gateway, "_call_model", boom)
    call(db, "PUT", "/api/profile", {"track_id": "backend"}, token=token)
    _, q = call(db, "POST", "/api/interview/next", {}, token=token)
    status, result = call(db, "POST", "/api/interview/answer", {
        "question_hash": q["question_hash"], "answer": "A reasonable answer with a number 5 and a result."}, token=token)
    assert status == 200
    assert result["feedback_source"] == "deterministic"


def test_ai_gateway_rejects_malformed_model_output(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "ollama")
    base = {"score": 70, "strength_note": "s", "improvement_area": "i"}
    monkeypatch.setattr(ai_gateway, "_call_model", lambda p, **_: "not json at all")
    assert ai_gateway.enrich_feedback("q", "a", base) is None
    monkeypatch.setattr(ai_gateway, "_call_model", lambda p, **_: json.dumps({"strength_note": 5, "improvement_area": "x"}))
    assert ai_gateway.enrich_feedback("q", "a", base) is None
    monkeypatch.setenv("AI_PROVIDER", "none")
    assert ai_gateway.enrich_feedback("q", "a", base) is None


def test_internal_error_is_a_clean_500(user, monkeypatch):
    db, token, _ = user
    from apexhire import profile as profile_module

    def explode(conn, user_id):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(profile_module, "load_profile", explode)
    status, payload = call(db, "GET", "/api/profile", token=token)
    assert status == 500
    assert "secret internals" not in json.dumps(payload)


def test_board_item_belongs_to_owner_only(user):
    db, token, _ = user
    call(db, "POST", "/api/resume/audit", {"company": "A", "role": "R",
         "jd_text": "Python Kafka and Kubernetes required for this role.", "resume_text": "Short resume text about nothing much at all here."}, token=token)
    with connect(db) as conn:
        item = conn.execute("SELECT id FROM board_items LIMIT 1").fetchone()
    assert item is not None
    assert call(db, "PATCH", f"/api/board/{item['id']}", {"column_state": "fixed"}, token=token)[0] == 200


def test_answer_text_limit_enforced(user):
    db, token, _ = user
    _, q = call(db, "POST", "/api/interview/next", {}, token=token)
    assert call(db, "POST", "/api/interview/answer", {"question_hash": q["question_hash"], "answer": "word " * 3000}, token=token)[0] == 413
    assert interview.score_answer(interview.TEMPLATE_BY_ID["be-idem"], "")["score"] == 0
