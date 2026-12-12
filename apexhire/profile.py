"""Candidate profile: target role, track, and the six Hiring Committee skill axes."""
import json

from .errors import ApiError

AXES = ["problem", "code", "bigo", "system", "comms", "ai"]
AXIS_LABELS = {
    "problem": "Problem solving",
    "code": "Coding",
    "bigo": "Complexity (Big-O)",
    "system": "System design",
    "comms": "Communication",
    "ai": "AI & data judgement",
}
STAFF_BAR = 88
DEFAULT_SCORE = 50

TRACKS = {
    "backend": "Backend SWE",
    "frontend": "Frontend SWE",
    "fullstack": "Full-Stack SWE",
    "devops": "Cloud / DevOps / SRE",
    "dataai": "Data / AI Engineering",
    "appsec": "Cybersecurity / AppSec",
    "support": "Staff Support / Enterprise SaaS",
    "qa": "QA / SDET",
}
COMPANY_TIERS = {"FAANG", "HIGH_GROWTH", "ENTERPRISE_IT"}
LEVELS = {"Junior", "Mid", "Senior", "Staff"}


def default_skill_scores() -> dict:
    return {axis: DEFAULT_SCORE for axis in AXES}


def readiness_index(skill_scores: dict) -> int:
    return round(sum(skill_scores[a] for a in AXES) / len(AXES))


def ensure_profile(conn, user_id: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO profiles (user_id, skill_scores_json) VALUES (?, ?)",
        (user_id, json.dumps(default_skill_scores())),
    )


def load_profile(conn, user_id: str) -> dict:
    ensure_profile(conn, user_id)
    row = conn.execute("SELECT * FROM profiles WHERE user_id = ?", (user_id,)).fetchone()
    skill_scores = json.loads(row["skill_scores_json"])
    return {
        "target_company": row["target_company"],
        "company_tier": row["company_tier"],
        "target_role": row["target_role"],
        "level": row["level"],
        "track_id": row["track_id"],
        "track_label": TRACKS.get(row["track_id"], row["track_id"]),
        "skill_scores": skill_scores,
        "readiness_index": readiness_index(skill_scores),
        "passport_hash": row["passport_hash"],
        "updated_at": row["updated_at"],
    }


def _clean_text(value, field: str, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, f"{field} must be text.")
    value = value.strip()
    if len(value) > max_len:
        raise ApiError(400, f"{field} must be {max_len} characters or fewer.")
    return value


def validate_profile_input(body: dict) -> dict:
    if not isinstance(body, dict):
        raise ApiError(400, "Profile must be a JSON object.")
    track = body.get("track_id", "backend")
    if track not in TRACKS:
        raise ApiError(400, "Choose a valid IT track.")
    tier = body.get("company_tier", "HIGH_GROWTH")
    if tier not in COMPANY_TIERS:
        raise ApiError(400, "Choose a valid company tier.")
    level = body.get("level", "Mid")
    if level not in LEVELS:
        raise ApiError(400, "Choose a valid level.")
    return {
        "target_company": _clean_text(body.get("target_company"), "Target company", 120),
        "target_role": _clean_text(body.get("target_role"), "Target role", 120),
        "company_tier": tier,
        "level": level,
        "track_id": track,
    }


def save_profile(conn, user_id: str, body: dict) -> dict:
    values = validate_profile_input(body)
    ensure_profile(conn, user_id)
    conn.execute(
        """UPDATE profiles SET target_company = ?, target_role = ?, company_tier = ?, level = ?,
           track_id = ?, updated_at = datetime('now') WHERE user_id = ?""",
        (values["target_company"], values["target_role"], values["company_tier"],
         values["level"], values["track_id"], user_id),
    )
    return load_profile(conn, user_id)


def set_skill_scores(conn, user_id: str, skill_scores: dict) -> None:
    conn.execute(
        "UPDATE profiles SET skill_scores_json = ?, updated_at = datetime('now') WHERE user_id = ?",
        (json.dumps(skill_scores), user_id),
    )
