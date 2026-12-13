"""Interview round tests. The AI model is always mocked, so nothing here touches the network."""
import json

from apexhire import ai_gateway, rounds
from tests.conftest import call

FAKE_KEY = "TEST-KEY-DO-NOT-LEAK-789"

RESUME = """ALEX MORGAN
Platform engineer with 8 years running cloud systems.
EXPERIENCE
Acme Cloud | Austin, TX | Mar 2021 – Present
Site Reliability Engineer
- Built Kubernetes platform services that cut deploy time by 40%.
- Automated Terraform modules for 30 environments and reduced drift incidents by 60%.
- Ran Prometheus and Grafana monitoring and led incident response for payments.
- Wrote Python tooling for release checks.
"""

JD = """Senior Site Reliability Engineer at Initech. You will own Kubernetes clusters, Terraform, CI/CD pipelines,
observability with Prometheus, Kafka event streams, and on-call incident response."""


def _create(db, token, **overrides):
    body = {"company": "Initech", "role": "Senior Site Reliability Engineer", "level": "easy",
            "jd_text": JD, "resume_text": RESUME}
    body.update(overrides)
    return call(db, "POST", "/api/rounds", body, token=token)


STRONG = ("I built and led the experience delivering the Kubernetes platform with Terraform and Python. "
          "Because the old deploys were slow, I chose a trade-off to automate them and the result reduced "
          "deploy time by 40 percent. During an incident with Prometheus alerts I did root cause analysis, "
          "fixed the cause, restored service, and added a check so it could not happen again.")
WEAK = "I don't really know."


def _answer_all(db, token, round_id, text):
    status, body = None, None
    for _ in range(6):
        status, body = call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": text}, token=token)
        assert status == 200, body
        if body.get("finished"):
            break
    return body


def test_round_is_planned_from_resume_and_job(user):
    db, token, _ = user
    status, body = _create(db, token)
    assert status == 200
    assert body["level"] == "easy"
    assert body["current"]["kind"] == "intro"
    assert body["current"]["idx"] == 0
    assert body["current"]["total"] == 6
    assert body["current"]["question"]


def test_plan_shape_and_gap_topic():
    plan = rounds.plan_round(RESUME, JD, "easy", None)
    kinds = [t["kind"] for t in plan]
    assert kinds == ["intro", "technical", "technical", "gap", "behavioral", "closing"]
    tech = {plan[1]["topic"].lower(), plan[2]["topic"].lower()}
    assert tech <= {"kubernetes", "terraform", "prometheus", "ci/cd", "kafka", "observability", "python",
                    "grafana", "incident response"} | {"the core systems in this role"}
    assert plan[3]["topic"] == "Kafka"  # a requirement the resume does not show
    assert plan[4]["topic"] == "incident"  # the job asks for on-call incident response


def test_no_question_repeats_across_rounds(user):
    db, token, _ = user
    seen = []
    for _ in range(3):
        status, body = _create(db, token)
        assert status == 200
        round_id = body["id"]
        status, detail = call(db, "GET", f"/api/rounds/{round_id}", token=token)
        assert status == 200
        seen.extend(t["question"] for t in detail["turns"])
        _answer_all(db, token, round_id, STRONG)
    normalized = [q.strip().lower() for q in seen]
    assert len(normalized) == len(set(normalized))


def test_a_strong_answer_moves_the_next_question_up_one_level_and_a_weak_one_down(user):
    db, token, _ = user
    status, body = _create(db, token, level="easy")
    status, body = call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": STRONG}, token=token)
    assert status == 200
    assert body["current"]["difficulty"] == "medium"
    assert body["last"]["level_change"] == "up"

    status, body = _create(db, token, level="hard")
    status, body = call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": WEAK}, token=token)
    assert status == 200
    assert body["last"]["score"] == 0
    assert body["current"]["difficulty"] == "medium"
    assert body["last"]["level_change"] == "down"


def test_next_level_rules():
    assert rounds._next_tier("easy", 80, None) == "medium"
    assert rounds._next_tier("hard", 90, 40) == "expert"
    assert rounds._next_tier("expert", 95, 95) == "expert"
    assert rounds._next_tier("medium", 68, 70) == "hard"  # two solid answers in a row
    assert rounds._next_tier("medium", 68, None) == "medium"
    assert rounds._next_tier("medium", 30, 90) == "easy"
    assert rounds._next_tier("easy", 10, None) == "easy"


def test_every_level_has_questions_for_every_kind():
    for kind, bank in rounds.BANK.items():
        banks = bank.values() if kind == "behavioral" else [bank]
        for levels in banks:
            for tier in rounds.TIERS:
                assert levels.get(tier), (kind, tier)


def test_every_round_ends_with_score_summary_and_plan(user):
    db, token, _ = user
    _, body = _create(db, token)
    finished = _answer_all(db, token, body["id"], STRONG)
    assert finished["finished"] is True
    assert finished["current"] is None
    assert isinstance(finished["total_score"], int)
    summary = finished["summary"]
    assert summary["total_score"] == finished["total_score"]
    assert len(summary["turn_scores"]) == 6
    assert summary["how_to_get_job"]
    assert "Kafka" in summary["unmentioned"]  # never mentioned in the answers


def test_answers_cannot_be_added_after_the_round_ends(user):
    db, token, _ = user
    _, body = _create(db, token)
    _answer_all(db, token, body["id"], STRONG)
    status, err = call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": STRONG}, token=token)
    assert status == 409


def test_next_round_reconsiders_what_was_weak(user):
    db, token, _ = user
    _, body = _create(db, token)
    finished = _answer_all(db, token, body["id"], WEAK)  # nothing mentioned, so everything is unmentioned
    assert "Kafka" in finished["summary"]["unmentioned"]
    _, second = _create(db, token)
    assert second["current"] is not None
    from apexhire.db import connect
    with connect(db) as conn:
        stored = conn.execute("SELECT plan_json FROM interview_rounds WHERE id = ?", (second["id"],)).fetchone()
    plan = json.loads(stored["plan_json"])
    assert plan[1]["topic"] == "Kafka"  # the requirement the candidate skipped is asked first this time


def test_feedback_is_saved_and_changes_the_recommended_level(user):
    db, token, _ = user
    _, body = _create(db, token, level="easy")
    _answer_all(db, token, body["id"], STRONG)
    status, saved = call(db, "POST", f"/api/rounds/{body['id']}/feedback",
                         {"confidence": 4, "clarity": 3, "difficulty_felt": "too_easy", "notes": "Too gentle."},
                         token=token)
    assert status == 200
    assert saved["next_level"] == "hard"
    status, listing = call(db, "GET", "/api/rounds", token=token)
    assert listing["recommended_level"] == "hard"
    assert listing["rounds"][0]["difficulty_felt"] == "too_easy"


def test_feedback_validation_and_order(user):
    db, token, _ = user
    _, body = _create(db, token)
    assert call(db, "POST", f"/api/rounds/{body['id']}/feedback",
                {"confidence": 3, "clarity": 3, "difficulty_felt": "right"}, token=token)[0] == 409
    _answer_all(db, token, body["id"], STRONG)
    assert call(db, "POST", f"/api/rounds/{body['id']}/feedback",
                {"confidence": 9, "clarity": 3, "difficulty_felt": "right"}, token=token)[0] == 400
    assert call(db, "POST", f"/api/rounds/{body['id']}/feedback",
                {"confidence": 3, "clarity": 3, "difficulty_felt": "perfect"}, token=token)[0] == 400


def test_rounds_are_private_to_the_owner(user):
    db, token, _ = user
    _, body = _create(db, token)
    other = call(db, "POST", "/api/auth/register",
                 {"email": "rival@example.com", "name": "Rival", "password": "Rival-pass-123"})[1]
    assert call(db, "GET", f"/api/rounds/{body['id']}", token=other["token"])[0] == 404
    assert call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": STRONG}, token=other["token"])[0] == 404
    assert call(db, "GET", "/api/rounds", token=other["token"])[1]["rounds"] == []


def test_input_validation(user):
    db, token, _ = user
    assert _create(db, token, level="expert")[0] == 400
    assert _create(db, token, jd_text="")[0] == 400
    assert _create(db, token, company="")[0] == 400
    assert _create(db, token, resume_text="")[0] == 400
    _, body = _create(db, token)
    assert call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": "x" * 4001}, token=token)[0] == 400


def test_ai_question_is_used_when_valid(user, monkeypatch):
    db, token, _ = user
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ai_gateway, "_call_model", lambda prompt, **_: json.dumps(
        {"question": "How would you run Kubernetes upgrades for Initech without downtime?"}))
    status, body = _create(db, token)
    assert status == 200
    assert body["current"]["question"].startswith("How would you run Kubernetes upgrades")
    assert FAKE_KEY not in json.dumps(body)


def test_ai_question_that_repeats_or_ignores_the_topic_falls_back_to_the_bank(user, monkeypatch):
    db, token, _ = user
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setattr(ai_gateway, "_call_model", lambda prompt, **_: json.dumps(
        {"question": "Tell me about yourself and what you like to do on weekends please."}))
    status, body = _create(db, token)
    assert status == 200
    assert "weekends" not in body["current"]["question"]  # bank question used instead
    _, detail = call(db, "GET", f"/api/rounds/{body['id']}", token=token)
    assert detail["turns"][0]["source"] == "bank"


def test_ai_unavailable_uses_the_bank_without_a_model_call(user, monkeypatch):
    db, token, _ = user
    monkeypatch.setenv("AI_PROVIDER", "none")

    def boom(prompt, **_):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(ai_gateway, "_call_model", boom)
    status, body = _create(db, token)
    assert status == 200
    assert body["current"]["question"]


def test_bank_variants_do_not_repeat_for_the_same_user(user):
    asked = set()
    texts = set()
    for _ in range(12):
        text = rounds.bank_question("technical", "easy", "kubernetes", "SRE", "Initech", asked)
        assert text.lower() not in asked
        asked.add(text.lower())
        texts.add(text)
    assert len(texts) == 12


# ---------- full interviews (45 or 60 minutes) ----------

def _full(db, token, duration=45, **overrides):
    return _create(db, token, duration=duration, **overrides)


def test_full_interview_plans_sections_for_45_and_60_minutes():
    plan45 = rounds.plan_full(RESUME, JD, "easy", None, 45)
    plan60 = rounds.plan_full(RESUME, JD, "easy", None, 60)
    assert len(plan45) == rounds.FULL_QUESTIONS[45] == 12
    assert len(plan60) == rounds.FULL_QUESTIONS[60] == 16
    assert [p["idx"] for p in plan60] == list(range(16))
    sections = rounds._sections(plan45)
    assert sections[0] == "Introduction" and sections[-1] == "Closing"
    assert {"Your experience", "Technical depth", "System design", "Problem solving", "Gaps", "Behavioural"} <= set(sections)
    kinds = [p["kind"] for p in plan60]
    assert kinds.count("resume") == 3 and kinds.count("technical") == 4 and kinds.count("design") == 2
    assert {p["topic"] for p in plan60 if p["kind"] == "behavioral"} == {"incident", "team"}
    assert any(p["axis"] == "code" for p in plan45)  # a coding question is part of every full interview


def test_full_interview_payload_has_timer_sections_and_hides_scores_by_default(user):
    db, token, _ = user
    status, body = _full(db, token, duration=60)
    assert status == 200, body
    assert body["mode"] == "full" and body["duration_minutes"] == 60
    assert body["show_scores"] is False
    start = rounds._parse_time(body["created_at"])
    assert rounds._parse_time(body["ends_at"]) - start == rounds.timedelta(minutes=60)
    assert body["current"]["section"] == "Introduction" and body["current"]["section_index"] == 0
    assert body["current"]["total"] == 16
    assert body["sections"][0] == "Introduction"
    status, quick = _create(db, token)
    assert quick["mode"] == "quick" and quick["ends_at"] is None and quick["show_scores"] is True


def test_full_interview_rejects_other_lengths(user):
    db, token, _ = user
    for bad in (30, 90, True, "45", -45):
        assert _full(db, token, duration=bad)[0] == 400
    assert _create(db, token, duration=45, show_scores="yes")[0] == 400


INTRO = ("I'm a platform engineer with eight years of experience. At Acme I built a real-time fraud detection "
         "pipeline on Kafka that cut fraud losses by 30 percent, and before that I led the move of our billing "
         "service to Kubernetes. I enjoy owning reliability end to end and mentoring newer engineers on the team.")
RICH = ("At Acme we had an outage with the payment retries during peak traffic. I chose to add idempotency keys "
        "instead of more retries, and I built a dashboard in Grafana. It reduced duplicate charges by 90 percent "
        "and I wrote the postmortem so the team could prevent a repeat. The trade-off was a little more latency.")


def test_follow_up_asks_about_what_the_candidate_said(user):
    db, token, _ = user
    _, body = _full(db, token, duration=45)
    status, body = call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": INTRO}, token=token)
    assert status == 200, body
    current = body["current"]
    assert current["kind"] == "followup"
    assert "real-time fraud detection pipeline" in current["question"]  # quotes the candidate's own project
    assert current["focus"] == "real-time fraud detection pipeline"
    assert current["section"] == "Introduction"  # a follow-up stays in the same part of the interview
    assert "follow up" in body["last"]["ack"].lower() or "deeper" in body["last"]["ack"].lower()
    detail = call(db, "GET", f"/api/rounds/{body['id']}", token=token)[1]
    assert detail["turns"][-1]["source"] == "probe"


def test_follow_ups_stay_within_the_paced_budget(user):
    db, token, _ = user
    _, body = _full(db, token, duration=45)
    round_id = body["id"]
    kinds = []
    for _ in range(40):
        answer = INTRO if not kinds else RICH
        status, body = call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": answer}, token=token)
        assert status == 200, body
        if body.get("finished"):
            break
        kinds.append(body["current"]["kind"])
    assert body.get("finished") is True
    turns = body["turns"]
    followups = [t for t in turns if t["kind"] == "followup"]
    assert 2 <= len(followups) <= rounds.MAX_FOLLOWUPS[45]
    assert len(turns) == 12 + len(followups)  # every planned question was still asked
    assert all(not (a == b == "followup") for a, b in zip(kinds, kinds[1:]))  # never two follow-ups in a row
    assert len({t["question"].lower() for t in turns}) == len(turns)
    assert body["summary"]["followups"] == len(followups)


def test_thin_answers_get_no_follow_up(user):
    db, token, _ = user
    _, body = _full(db, token, duration=45)
    status, body = call(db, "POST", f"/api/rounds/{body['id']}/answer",
                        {"answer": "I built the Kafka pipeline at Acme with my team and it went well."}, token=token)
    assert status == 200
    assert body["current"]["kind"] != "followup"


def test_no_follow_up_when_time_is_short(user, monkeypatch):
    db, token, _ = user
    _, body = _full(db, token, duration=45)
    real_now = rounds._utcnow()
    monkeypatch.setattr(rounds, "_utcnow", lambda: real_now + rounds.timedelta(minutes=30))
    status, body = call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": INTRO}, token=token)
    assert status == 200
    assert body["current"]["kind"] != "followup"  # 15 minutes left is not enough for 11 more questions plus probes


def test_levels_climb_with_strong_answers_and_the_summary_shows_how_far(user):
    db, token, _ = user
    _, body = _full(db, token, duration=45, level="easy")
    round_id = body["id"]
    levels = [body["current"]["difficulty"]]
    for _ in range(40):
        status, body = call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": STRONG}, token=token)
        assert status == 200, body
        if body.get("finished"):
            break
        levels.append(body["current"]["difficulty"])
    assert levels[0] == "easy"
    assert "medium" in levels and "hard" in levels
    ranks = [rounds.TIERS.index(level) for level in levels]
    assert all(b - a <= 1 for a, b in zip(ranks, ranks[1:]))  # one level at a time
    assert body["summary"]["level_reached"] in ("hard", "expert")
    assert all("difficulty" in t for t in body["summary"]["turn_scores"])


def test_quick_rounds_never_add_follow_ups(user):
    db, token, _ = user
    _, body = _create(db, token)
    finished = _answer_all(db, token, body["id"], "I worked on that for a while with the team and it went fine.")
    assert len(finished["turns"]) == 6
    assert all(t["kind"] != "followup" for t in finished["turns"])


def test_full_interview_ends_when_time_is_up(user, monkeypatch):
    db, token, _ = user
    _, body = _full(db, token, duration=45)
    late = rounds._parse_time(body["created_at"]) + rounds.timedelta(minutes=46)
    monkeypatch.setattr(rounds, "_utcnow", lambda: late)
    status, done = call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": STRONG}, token=token)
    assert status == 200
    assert done["finished"] is True and done["time_up"] is True
    assert done["summary"]["answered"] == 1
    assert done["summary"]["elapsed_minutes"] == 46.0


def test_candidate_can_end_a_full_interview_early(user):
    db, token, _ = user
    _, body = _full(db, token, duration=60)
    round_id = body["id"]
    assert call(db, "POST", f"/api/rounds/{round_id}/finish", {}, token=token)[0] == 409  # nothing answered yet
    for _ in range(3):
        call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": STRONG, "seconds": 150}, token=token)
    status, done = call(db, "POST", f"/api/rounds/{round_id}/finish", {}, token=token)
    assert status == 200 and done["finished"] is True
    summary = done["summary"]
    assert summary["answered"] == 3 and summary["duration_minutes"] == 60
    assert 0 <= summary["rating"] <= 5
    assert summary["recommendation"] in {"Strong hire", "Hire", "Borderline", "Not yet"}
    assert set(summary["quality"]) == {"concepts", "structure", "depth", "communication"}
    assert all(0 <= v <= 100 for v in summary["quality"].values())
    assert "Introduction" in summary["section_scores"]
    assert [t["seconds"] for t in summary["turn_scores"] if t["score"] is not None] == [150, 150, 150]
    assert call(db, "POST", f"/api/rounds/{round_id}/finish", {}, token=token)[0] == 409
    assert call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": STRONG}, token=token)[0] == 409


def test_improvement_areas_point_at_the_weakest_answers(user):
    db, token, _ = user
    _, body = _full(db, token, duration=45)
    round_id = body["id"]
    call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": STRONG}, token=token)
    call(db, "POST", f"/api/rounds/{round_id}/answer", {"answer": WEAK}, token=token)
    _, done = call(db, "POST", f"/api/rounds/{round_id}/finish", {}, token=token)
    areas = done["summary"]["improvement_areas"]
    assert areas, done["summary"]
    assert areas[0]["score"] == min(done["summary"]["axis_scores"].values())
    assert areas[0]["tip"] and areas[0]["label"]
    assert 1 in areas[0]["questions"]  # the weak second answer is listed for review


def test_answer_time_is_validated(user):
    db, token, _ = user
    _, body = _full(db, token)
    for bad in (-1, True, "90", 3 * 60 * 60):
        assert call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": STRONG, "seconds": bad},
                    token=token)[0] == 400


def test_an_unfinished_interview_can_be_resumed(user):
    db, token, _ = user
    _, body = _full(db, token)
    call(db, "POST", f"/api/rounds/{body['id']}/answer", {"answer": STRONG}, token=token)
    status, detail = call(db, "GET", f"/api/rounds/{body['id']}", token=token)
    assert status == 200
    assert detail["current"] is not None and detail["current"]["idx"] >= 1
    listing = call(db, "GET", "/api/rounds", token=token)[1]
    assert listing["rounds"][0]["duration_minutes"] == 45


# ---------- starting from the resume audit, or from an uploaded resume ----------

def _audit(db, token, company="Initech", role="Senior Site Reliability Engineer"):
    status, body = call(db, "POST", "/api/resume/audit",
                        {"company": company, "role": role,
                         "resume_text": RESUME, "jd_text": JD}, token=token)
    assert status == 200, body
    return body


def test_interview_set_up_fills_itself_from_the_latest_resume_audit(user):
    db, token, _ = user
    status, empty = call(db, "GET", "/api/rounds/sources", token=token)
    assert status == 200 and empty == {"audits": [], "latest": None, "previous": None}
    audit = _audit(db, token)
    status, found = call(db, "GET", "/api/rounds/sources", token=token)
    assert status == 200
    assert found["latest"]["id"] == audit["id"]
    assert found["latest"]["jd_text"] == JD and found["latest"]["resume_text"] == RESUME
    assert found["audits"][0]["has_jd"] is True and found["audits"][0]["resume_words"] > 20
    status, one = call(db, "GET", f"/api/rounds/sources/{audit['id']}", token=token)
    assert status == 200 and one["company"] == "Initech"


def test_an_interview_can_start_from_an_audit_alone(user):
    db, token, _ = user
    audit = _audit(db, token)
    status, body = call(db, "POST", "/api/rounds", {"audit_id": audit["id"], "duration": 45}, token=token)
    assert status == 200, body
    assert body["company"] == "Initech" and body["role"] == "Senior Site Reliability Engineer"
    assert call(db, "POST", "/api/rounds", {"audit_id": "not-an-id"}, token=token)[0] == 400
    assert call(db, "POST", "/api/rounds", {"audit_id": "00000000-0000-0000-0000-000000000000"}, token=token)[0] == 404


def test_audits_are_private_to_their_owner(user):
    db, token, _ = user
    audit = _audit(db, token)
    other_token = call(db, "POST", "/api/auth/register",
                       {"email": "rival2@example.com", "name": "Rival", "password": "Rival-pass-123"})[1]["token"]
    assert call(db, "GET", f"/api/rounds/sources/{audit['id']}", token=other_token)[0] == 404
    assert call(db, "POST", "/api/rounds", {"audit_id": audit["id"]}, token=other_token)[0] == 404


def test_an_uploaded_resume_file_is_read_as_text(user):
    import base64
    db, token, _ = user
    encoded = base64.b64encode(RESUME.encode("utf-8")).decode("ascii")
    status, body = call(db, "POST", "/api/resume/extract", {"filename": "resume.txt", "file_base64": encoded},
                        token=token)
    assert status == 200, body
    assert "Kubernetes platform services" in body["text"] and body["words"] > 20
    assert call(db, "POST", "/api/resume/extract", {"filename": "resume.exe", "file_base64": encoded},
                token=token)[0] == 400
    assert call(db, "POST", "/api/resume/extract", {"filename": "resume.txt"}, token=token)[0] == 400


def test_without_an_audit_the_set_up_starts_from_the_last_interview(user):
    db, token, _ = user
    status, created = _create(db, token)
    assert status == 200
    status, found = call(db, "GET", "/api/rounds/sources", token=token)
    assert status == 200 and found["latest"] is None
    assert found["previous"]["company"] == "Initech"
    assert found["previous"]["jd_text"] == JD and found["previous"]["resume_text"] == RESUME
