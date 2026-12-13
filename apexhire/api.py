"""HTTP API: maps (method, path, JSON body, bearer token) to (status, JSON payload)."""
import json
import logging
import re

from . import ai_gateway, auth, drills, growth, interview, profile, resume, rounds, sql_lab, tailor
from .db import connect
from .errors import ApiError

log = logging.getLogger("apexhire.api")

MAX_BODY_BYTES = 6 * 1024 * 1024
_HASH = re.compile(r"^[0-9a-f]{64}$")


def _json_body(raw: bytes) -> dict:
    if not raw:
        return {}
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "Request is too large.")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(400, "Request body must be valid JSON.") from exc
    if not isinstance(body, dict):
        raise ApiError(400, "Request body must be a JSON object.")
    return body


def _bearer(header: str | None) -> str | None:
    if not header or not header.startswith("Bearer "):
        return None
    return header[len("Bearer "):].strip() or None


def handle(db_path: str, method: str, path: str, raw_body: bytes, auth_header: str | None) -> tuple[int, dict]:
    try:
        return 200, _dispatch(db_path, method, path, raw_body, auth_header)
    except ApiError as exc:
        return exc.status, {"error": exc.message}
    except Exception:  # noqa: BLE001 - never leak a traceback to the browser
        log.exception("Unhandled error for %s %s", method, path)
        return 500, {"error": "Something went wrong on our side. Please try again."}


def _text(body: dict, key: str, required: bool = False, max_len: int = 60_000) -> str:
    value = body.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ApiError(400, f"{key} must be text.")
    if len(value) > max_len:
        raise ApiError(413, f"{key} is too long.")
    if required and not value.strip():
        raise ApiError(400, f"{key} is required.")
    return value


def _dispatch(db_path, method, path, raw_body, auth_header):
    if method == "GET" and path == "/api/health":
        return {"ok": True}
    if method == "GET" and path == "/api/ai/status":
        return ai_gateway.status()
    public = re.match(r"^/api/passport/([^/]+)$", path)
    if method == "GET" and public and public.group(1) != "issue":
        # Recruiters verify passports without an account.
        with connect(db_path) as conn:
            return _verify_passport(conn, public.group(1))

    if method == "POST" and path == "/api/auth/register":
        body = _json_body(raw_body)
        with connect(db_path) as conn:
            result = auth.register(conn, body.get("email", ""), body.get("name", ""), body.get("password", ""))
            result["profile"] = profile.load_profile(conn, result["user"]["id"])
            return result
    if method == "POST" and path == "/api/auth/login":
        body = _json_body(raw_body)
        with connect(db_path) as conn:
            result = auth.login(conn, body.get("email", ""), body.get("password", ""))
            result["profile"] = profile.load_profile(conn, result["user"]["id"])
            return result

    token = _bearer(auth_header)
    if method == "POST" and path == "/api/auth/logout":
        with connect(db_path) as conn:
            auth.revoke_token(conn, token)
        return {"ok": True}

    with connect(db_path) as conn:
        user_id = auth.user_for_token(conn, token)
        return _authed(conn, user_id, method, path, raw_body)


def _authed(conn, user_id, method, path, raw_body):
    user = conn.execute("SELECT id, email, name FROM users WHERE id = ?", (user_id,)).fetchone()

    if method == "GET" and path == "/api/me":
        return {"user": dict(user), "profile": profile.load_profile(conn, user_id)}

    if path == "/api/profile":
        if method == "GET":
            return profile.load_profile(conn, user_id)
        if method == "PUT":
            return profile.save_profile(conn, user_id, _json_body(raw_body))

    if method == "POST" and path == "/api/resume/audit":
        return _resume_audit(conn, user_id, _json_body(raw_body))
    match = re.match(r"^/api/resume/audits/([0-9a-f-]{36})/tailor$", path)
    if method == "POST" and match:
        return _tailor(conn, user_id, match.group(1), _json_body(raw_body))
    if method == "GET" and path == "/api/resume/audits":
        rows = conn.execute(
            """SELECT id, company, role, match_score, verdict, created_at FROM resume_audits
               WHERE user_id = ? ORDER BY created_at DESC LIMIT 10""", (user_id,)).fetchall()
        return {"audits": [dict(r) for r in rows]}

    if method == "GET" and path == "/api/board":
        return _board(conn, user_id)
    match = re.match(r"^/api/board/([0-9a-f-]{36})$", path)
    if method == "PATCH" and match:
        body = _json_body(raw_body)
        column = body.get("column_state")
        if column not in {"critical", "improve", "fixed"}:
            raise ApiError(400, "Column must be critical, improve, or fixed.")
        cur = conn.execute("UPDATE board_items SET column_state = ? WHERE id = ? AND user_id = ?",
                           (column, match.group(1), user_id))
        if cur.rowcount == 0:
            raise ApiError(404, "Board item not found.")
        return {"ok": True}

    if method == "GET" and path == "/api/ledger":
        rows = conn.execute(
            """SELECT question_text, axis, track_id, score, category, strength_note, improvement_area,
                      answered_at FROM qa_items WHERE user_id = ? AND answered_at IS NOT NULL
               ORDER BY answered_at DESC""", (user_id,)).fetchall()
        return {"items": [dict(r) for r in rows]}

    if method == "POST" and path == "/api/rounds":
        return rounds.create_round(conn, user_id, _json_body(raw_body))
    if method == "GET" and path == "/api/rounds/sources":
        return rounds.sources(conn, user_id)
    match = re.match(r"^/api/rounds/sources/([0-9a-f-]{36})$", path)
    if method == "GET" and match:
        return rounds.source(conn, user_id, match.group(1))
    if method == "POST" and path == "/api/resume/extract":
        body = _json_body(raw_body)
        if not isinstance(body.get("file_base64"), str) or not body["file_base64"]:
            raise ApiError(400, "Choose a resume file to upload.")
        text = resume.decode_upload(str(body.get("filename", "")), body["file_base64"]).strip()
        if not text:
            raise ApiError(400, "No text could be read from that file. If it is a scanned PDF, paste the text instead.")
        return {"text": text[:60_000], "words": len(text.split()), "filename": str(body.get("filename", ""))[:200]}
    if method == "GET" and path == "/api/rounds":
        return rounds.list_rounds(conn, user_id)
    match = re.match(r"^/api/rounds/([0-9a-f-]{36})(?:/(answer|feedback|finish))?$", path)
    if match:
        round_id, action = match.group(1), match.group(2)
        if method == "GET" and action is None:
            return rounds.get_round(conn, user_id, round_id)
        if method == "POST" and action == "answer":
            return rounds.answer_round(conn, user_id, round_id, _json_body(raw_body))
        if method == "POST" and action == "feedback":
            return rounds.save_feedback(conn, user_id, round_id, _json_body(raw_body))
        if method == "POST" and action == "finish":
            return rounds.finish_round(conn, user_id, round_id)

    if method == "GET" and path == "/api/drills":
        return drills.plan(conn, user_id)
    if method == "POST" and path == "/api/drills/next":
        return drills.next_drill(conn, user_id, _json_body(raw_body), profile.load_profile(conn, user_id)["track_label"])

    if method == "POST" and path == "/api/interview/next":
        return _next_question(conn, user_id, _json_body(raw_body))
    if method == "POST" and path == "/api/interview/answer":
        return _answer(conn, user_id, _json_body(raw_body))

    if method == "GET" and path == "/api/dashboard":
        return _dashboard(conn, user_id)

    if method == "GET" and path == "/api/roadmap":
        prof = profile.load_profile(conn, user_id)
        return growth.roadmap_payload(conn, user_id, _open_board_items(conn, user_id), prof["skill_scores"])
    if method == "POST" and path == "/api/roadmap/progress":
        body = _json_body(raw_body)
        item_key = body.get("item_key")
        if not isinstance(item_key, str):
            raise ApiError(400, "Unknown roadmap item.")
        growth.set_progress(conn, user_id, item_key, bool(body.get("done")))
        return {"ok": True}

    if method == "GET" and path == "/api/passport":
        return _passport_status(conn, user_id, user)
    if method == "POST" and path == "/api/passport/issue":
        return _issue_passport(conn, user_id, user)

    if method == "GET" and path == "/api/sql/challenges":
        return {"challenges": sql_lab.public_challenges()}
    if method == "POST" and path == "/api/sql/run":
        body = _json_body(raw_body)
        challenge_id = body.get("challenge_id", "")
        if not isinstance(challenge_id, str):
            raise ApiError(404, "Unknown challenge.")
        return sql_lab.run_challenge(challenge_id, _text(body, "query", max_len=sql_lab.MAX_QUERY_CHARS + 1))

    raise ApiError(404, "Not found.")


def _open_board_items(conn, user_id):
    return [dict(r) for r in conn.execute(
        "SELECT id, column_state, title FROM board_items WHERE user_id = ?", (user_id,)).fetchall()]


def _resume_audit(conn, user_id, body):
    prof = profile.load_profile(conn, user_id)
    company = (_text(body, "company", max_len=120) or prof["target_company"]).strip()
    role = (_text(body, "role", max_len=120) or prof["target_role"]).strip()
    tier = body.get("company_tier") or prof["company_tier"]
    if tier not in profile.COMPANY_TIERS:
        raise ApiError(400, "Choose a valid company tier.")
    if not company or not role:
        raise ApiError(400, "Company and role are required.")
    resume_text = _text(body, "resume_text")
    if body.get("file_base64"):
        if not isinstance(body["file_base64"], str):
            raise ApiError(400, "Upload is malformed.")
        resume_text = resume.decode_upload(str(body.get("filename", "")), body["file_base64"])
    result = resume.audit(resume_text, _text(body, "jd_text", max_len=30_000), company, role)
    result["company_tier"] = tier
    conn.execute(
        """INSERT INTO resume_audits (id, user_id, company, role, resume_text, jd_text, match_score, verdict,
           mistakes_json, missing_keywords_json, improvements_json, matched_keywords_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (result["id"], user_id, company, role, resume_text, _text(body, "jd_text", max_len=30_000),
         result["match_score"], result["verdict"], json.dumps(result["mistakes"]),
         json.dumps(result["missing_keywords"]), json.dumps(result["improvements"]),
         json.dumps(result["matched_keywords"])),
    )
    sync = resume.sync_board(conn, user_id, result)
    result["board"] = {**sync, "items": _board(conn, user_id)["counts"]}
    return result


def _tailor(conn, user_id, audit_id, body):
    # Writing a resume only happens after the user says yes in the UI; the server checks that too.
    if body.get("confirmed") is not True:
        raise ApiError(403, "Ask the user for permission first, then send confirmed: true.")
    row = conn.execute("SELECT * FROM resume_audits WHERE id = ? AND user_id = ?",
                       (audit_id, user_id)).fetchone()
    if row is None:
        raise ApiError(404, "Audit not found.")
    if not row["resume_text"]:
        raise ApiError(409, "This audit was saved before tailored resumes existed. Run a new audit first.")
    audit = {
        "role": row["role"],
        "company": row["company"],
        "matched_keywords": json.loads(row["matched_keywords_json"]),
        "missing_keywords": json.loads(row["missing_keywords_json"]),
    }
    return tailor.draft_payload(row["resume_text"], audit)


def _board(conn, user_id):
    rows = conn.execute(
        """SELECT id, column_state, source_label, title, detail, created_at FROM board_items
           WHERE user_id = ? ORDER BY created_at DESC""", (user_id,)).fetchall()
    columns = {"critical": [], "improve": [], "fixed": []}
    for row in rows:
        columns[row["column_state"]].append(dict(row))
    return {"columns": columns, "counts": {k: len(v) for k, v in columns.items()}}


def _latest_missing_keyword(conn, user_id):
    row = conn.execute(
        "SELECT missing_keywords_json FROM resume_audits WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
        (user_id,)).fetchone()
    if row is None:
        return None
    missing = json.loads(row["missing_keywords_json"])
    return missing[0] if missing else None


def _next_question(conn, user_id, body):
    prof = profile.load_profile(conn, user_id)
    focus = _latest_missing_keyword(conn, user_id)
    axis = body.get("axis") or None
    if axis is not None and not isinstance(axis, str):
        raise ApiError(400, "Unknown skill axis.")
    last = conn.execute(
        "SELECT score FROM qa_items WHERE user_id = ? AND answered_at IS NOT NULL ORDER BY answered_at DESC LIMIT 1",
        (user_id,)).fetchone()
    question = interview.pick_question(
        conn, user_id, prof["track_id"], prof["target_company"], focus, axis,
        prof["skill_scores"], last["score"] if last else None,
    )
    question["focus_keyword"] = focus
    question["track_label"] = prof["track_label"]
    return question


def _answer(conn, user_id, body):
    question_hash = body.get("question_hash", "")
    if not isinstance(question_hash, str) or not re.match(r"^[0-9a-f]{64}$", question_hash):
        raise ApiError(400, "Invalid question reference.")
    row = conn.execute(
        "SELECT question_text FROM qa_items WHERE user_id = ? AND question_hash = ?",
        (user_id, question_hash)).fetchone()
    answer = _text(body, "answer", max_len=8000)
    result, axis, _template_id = interview.record_answer(conn, user_id, question_hash, answer)
    enriched = ai_gateway.enrich_feedback(row["question_text"], answer, result) if row else None
    if enriched:
        conn.execute(
            "UPDATE qa_items SET strength_note = ?, improvement_area = ? WHERE user_id = ? AND question_hash = ?",
            (enriched["strength_note"], enriched["improvement_area"], user_id, question_hash))
        result.update(enriched)
        result["feedback_source"] = ai_gateway.provider()
    else:
        result["feedback_source"] = "deterministic"

    prof = profile.load_profile(conn, user_id)
    updated = interview.apply_score_to_skills(prof["skill_scores"], axis, result["score"])
    profile.set_skill_scores(conn, user_id, updated)
    result["axis"] = axis
    result["skill_scores"] = updated
    result["readiness_index"] = profile.readiness_index(updated)
    return result


def _dashboard(conn, user_id):
    prof = profile.load_profile(conn, user_id)
    trajectory = [r["score"] for r in conn.execute(
        """SELECT score FROM qa_items WHERE user_id = ? AND answered_at IS NOT NULL
           ORDER BY answered_at DESC LIMIT 20""", (user_id,)).fetchall()][::-1]
    answered = conn.execute(
        "SELECT COUNT(*) AS n FROM qa_items WHERE user_id = ? AND answered_at IS NOT NULL", (user_id,)
    ).fetchone()["n"]
    return {
        "readiness_index": prof["readiness_index"],
        "skill_scores": prof["skill_scores"],
        "staff_bar": profile.STAFF_BAR,
        "axes": {a: profile.AXIS_LABELS[a] for a in profile.AXES},
        "lagging": growth.lagging_axes(prof["skill_scores"]),
        "trajectory": trajectory,
        "answered": answered,
        "percentile": None,
        "percentile_note": "Global percentile needs a cohort of real candidates, so it is not computed.",
        "track_label": prof["track_label"],
    }


def _passport_status(conn, user_id, user):
    prof = profile.load_profile(conn, user_id)
    evaluations = conn.execute(
        "SELECT COUNT(*) AS n FROM qa_items WHERE user_id = ? AND answered_at IS NOT NULL", (user_id,)
    ).fetchone()["n"]
    eligibility = growth.passport_eligibility(prof["skill_scores"], prof["readiness_index"], evaluations)
    issued = None
    if prof["passport_hash"]:
        row = conn.execute("SELECT payload_json FROM passports WHERE hash = ?", (prof["passport_hash"],)).fetchone()
        if row:
            issued = {"hash": prof["passport_hash"], "payload": json.loads(row["payload_json"])}
    return {"eligibility": eligibility, "issued": issued}


def _issue_passport(conn, user_id, user):
    status = _passport_status(conn, user_id, user)
    if status["issued"]:
        return status["issued"]
    if not status["eligibility"]["eligible"]:
        raise ApiError(403, "Not yet eligible: " + " ".join(status["eligibility"]["reasons"]))
    prof = profile.load_profile(conn, user_id)
    evaluations = conn.execute(
        "SELECT COUNT(*) AS n FROM qa_items WHERE user_id = ? AND answered_at IS NOT NULL", (user_id,)
    ).fetchone()["n"]
    payload = growth.build_passport_payload(user["name"], prof["track_label"], prof["skill_scores"],
                                            prof["readiness_index"], evaluations)
    digest = growth.passport_hash(payload)
    conn.execute("INSERT INTO passports (hash, user_id, payload_json) VALUES (?, ?, ?)",
                 (digest, user_id, json.dumps(payload, sort_keys=True)))
    conn.execute("UPDATE profiles SET passport_hash = ? WHERE user_id = ?", (digest, user_id))
    return {"hash": digest, "payload": payload}


def _verify_passport(conn, digest):
    if not _HASH.match(digest):
        raise ApiError(400, "Invalid passport hash.")
    row = conn.execute("SELECT payload_json FROM passports WHERE hash = ?", (digest,)).fetchone()
    if row is None:
        raise ApiError(404, "No passport with this hash.")
    payload = json.loads(row["payload_json"])
    valid = growth.passport_hash(payload) == digest
    return {"hash": digest, "valid": valid, "payload": payload}
