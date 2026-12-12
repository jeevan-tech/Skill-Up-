"""Round 1: resume + job-description auditor. Deterministic and explainable."""
import base64
import io
import re
import uuid
import zipfile
from xml.etree import ElementTree

from . import resume_structure as structure
from .errors import ApiError

MAX_UPLOAD_BYTES = 3 * 1024 * 1024
MAX_DOCX_XML_BYTES = 8 * 1024 * 1024
MIN_TEXT_CHARS = 40

# IT-only lexicon. Each entry: (label, regex matched case-insensitively).
LEXICON = [
    ("Python", r"\bpython\b"),
    ("Java", r"\bjava\b"),
    ("Golang", r"\bgolang\b"),
    ("C++", r"c\+\+"),
    ("TypeScript", r"\btypescript\b"),
    ("JavaScript", r"\bjavascript\b"),
    ("SQL", r"\bsql\b"),
    ("PostgreSQL", r"\bpostgres(?:ql)?\b"),
    ("MongoDB", r"\bmongo(?:db)?\b"),
    ("Redis", r"\bredis\b"),
    ("Kafka", r"\bkafka\b"),
    ("Elasticsearch", r"\belasticsearch\b"),
    ("Kubernetes", r"\bkubernetes\b|\bk8s\b"),
    ("Docker", r"\bdocker\b"),
    ("Terraform", r"\bterraform\b"),
    ("Helm", r"\bhelm\b"),
    ("AWS", r"\baws\b|\bamazon web services\b"),
    ("GCP", r"\bgcp\b|\bgoogle cloud\b"),
    ("Azure", r"\bazure\b"),
    ("CI/CD", r"\bci/cd\b|\bcontinuous (?:integration|delivery|deployment)\b|\bjenkins\b"),
    ("React", r"\breact\b"),
    ("Next.js", r"\bnext\.?js\b"),
    ("Node.js", r"\bnode\.?js\b"),
    ("Angular", r"\bangular\b"),
    ("Vue", r"\bvue\b"),
    ("FastAPI", r"\bfastapi\b"),
    ("Django", r"\bdjango\b"),
    ("Spring Boot", r"\bspring boot\b"),
    ("GraphQL", r"\bgraphql\b"),
    ("REST APIs", r"\brest(?:ful)?\b"),
    ("Microservices", r"\bmicroservices?\b"),
    ("Observability", r"\bobservability\b|\bprometheus\b|\bgrafana\b|\bopentelemetry\b"),
    ("Unit/integration testing", r"\bunit tests?\b|\bintegration tests?\b|\bpytest\b|\bjest\b"),
    ("E2E testing", r"\bselenium\b|\bplaywright\b|\bcypress\b"),
    ("OAuth/OIDC/SSO", r"\boauth2?\b|\boidc\b|\bsaml\b|\bsso\b"),
    ("Security/AppSec", r"\bappsec\b|\bowasp\b|\bpentest\w*\b|\bsast\b|\bdast\b|\bthreat model\w*\b"),
    ("Machine learning", r"\bmachine learning\b|\bpytorch\b|\btensorflow\b"),
    ("LLMs / RAG", r"\bllms?\b|\brag\b|\bembeddings?\b|\bvector (?:db|database|search)\b"),
    ("Spark", r"\bspark\b"),
    ("Airflow", r"\bairflow\b"),
    ("System design", r"\bsystem design\b|\bdistributed systems?\b"),
    ("Incident response", r"\bincident\b|\bon[- ]call\b|\bpostmortems?\b"),
    ("Scalability", r"\bscalab\w*\b|\bhigh[- ]availability\b"),
    ("Caching", r"\bcach(?:e|ing)\b"),
    ("Linux", r"\blinux\b"),
    ("Git", r"\bgit\b"),
]
_LEXICON_RE = [(label, re.compile(pattern, re.IGNORECASE)) for label, pattern in LEXICON]

ACTION_VERBS = {
    "built", "designed", "led", "reduced", "increased", "shipped", "migrated", "automated",
    "optimized", "optimised", "launched", "owned", "architected", "implemented", "improved",
    "cut", "delivered", "scaled", "mentored", "debugged", "refactored", "deployed", "developed",
    "created", "drove", "established", "streamlined", "resolved", "decreased", "accelerated",
}
WEAK_PHRASES = [
    "responsible for", "worked on", "helped", "assisted with", "team player", "hard-working",
    "hardworking", "passionate", "detail-oriented", "detail oriented", "synergy", "go-getter",
    "results-driven", "fast learner", "dynamic",
]
IMPACT_UNITS = re.compile(
    r"(%|\$|€|£|₹|\bx\b|\bms\b|\bsec(?:onds?)?\b|\bmin(?:utes?)?\b|\bhours?\b|\bdays?\b|\bk\b|\bm\b|"
    r"\bmillion\b|\bbillion\b|\busers?\b|\bcustomers?\b|\brequests?\b|\btickets?\b|\brevenue\b|"
    r"\bcost\b|\blatency\b|\buptime\b|\bslo\b|\bsla\b|\bdeploys?\b|\bcommits?\b)",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
BULLET_PREFIX = re.compile(r"^\s*(?:[-•*–]\s*)")


def decode_upload(filename: str, b64: str) -> str:
    """Extract plain text from an uploaded resume. Supports txt, md, docx, pdf."""
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception as exc:  # noqa: BLE001 - any decode failure is a client error
        raise ApiError(400, "Upload could not be read. Try again.") from exc
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "File is larger than 3 MB.")
    name = (filename or "").lower()
    if name.endswith((".txt", ".md")):
        return raw.decode("utf-8", errors="replace")
    if name.endswith(".docx"):
        return _docx_text(raw)
    if name.endswith(".pdf"):
        return _pdf_text(raw)
    raise ApiError(400, "Supported formats: .pdf, .docx, .md, .txt")


def _docx_text(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML_BYTES:
                raise ApiError(413, "Word document content is too large.")
            xml_bytes = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ApiError(400, "This .docx file could not be parsed.") from exc
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    root = ElementTree.fromstring(xml_bytes)  # stdlib parser, no external entities
    paragraphs = []
    for para in root.iter(f"{ns}p"):
        text = "".join(node.text or "" for node in para.iter(f"{ns}t"))
        if text.strip():
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ApiError(400, "PDF support needs the pypdf package. Paste the text instead, or install pypdf.") from exc
    try:
        reader = PdfReader(io.BytesIO(raw))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:  # noqa: BLE001 - malformed PDFs raise many types
        raise ApiError(400, "This PDF could not be read. Paste the text instead.") from exc


def jd_terms(jd_text: str) -> list[str]:
    return [label for label, rx in _LEXICON_RE if rx.search(jd_text)]


def _bullets(resume_text: str) -> list[str]:
    """Experience bullets only. Summary, skills, job headers, dates and contact lines are excluded."""
    bullets = structure.experience_bullets(resume_text)
    if bullets:
        return bullets
    # Plain paragraphs with no headings or bullet markers: fall back to substantial lines.
    return [line.strip() for line in resume_text.splitlines()
            if "@" not in line and "|" not in line and len(line.strip()) >= 25]


# Public helpers used by the tailored-resume writer.
experience_bullets = _bullets
_LEXICON_BY_LABEL = dict(_LEXICON_RE)


def lexicon_labels() -> list[str]:
    return list(_LEXICON_BY_LABEL.keys())


def term_present(label: str, text: str) -> bool:
    return bool(_LEXICON_BY_LABEL[label].search(text))


def is_quantified(bullet: str) -> bool:
    return _is_quantified(bullet)


def _is_quantified(bullet: str) -> bool:
    return bool(re.search(r"\d", bullet)) and bool(IMPACT_UNITS.search(bullet))


def _first_word(bullet: str) -> str:
    match = re.match(r"[A-Za-z]+", bullet)
    return match.group(0).lower() if match else ""


def audit(resume_text: str, jd_text: str, company: str, role: str) -> dict:
    resume_text = (resume_text or "").strip()
    jd_text = (jd_text or "").strip()
    if len(resume_text) < MIN_TEXT_CHARS:
        raise ApiError(400, "Resume text is too short to audit.")
    if len(jd_text) < MIN_TEXT_CHARS:
        raise ApiError(400, "Paste the full job description (at least a few lines).")
    if len(resume_text) > 60_000 or len(jd_text) > 30_000:
        raise ApiError(413, "Resume or job description is too long.")

    terms = jd_terms(jd_text)
    resume_matches = {label: rx for label, rx in _LEXICON_RE}
    matched = [t for t in terms if resume_matches[t].search(resume_text)]
    missing = [t for t in terms if t not in matched]

    bullets = _bullets(resume_text)
    quantified = [b for b in bullets if _is_quantified(b)]
    verb_bullets = [b for b in bullets if _first_word(b) in ACTION_VERBS]
    lower = resume_text.lower()
    weak_hits = [p for p in WEAK_PHRASES if p in lower]
    word_count = len(re.findall(r"\w+", resume_text))
    has_email = bool(EMAIL_RE.search(resume_text))
    first_person = len(re.findall(r"\bI\b", resume_text))
    responsibility_bullets = [b for b in bullets if b.lower().startswith("responsible for")]

    # Component scores (total 100).
    if terms:
        keyword_points = 60 * len(matched) / len(terms)
    else:
        keyword_points = 30  # cannot verify keywords, so give partial credit only
    bullet_base = max(1, len(bullets))
    metric_points = 20 * min(1.0, (len(quantified) / bullet_base) / 0.5)
    verb_points = 10 * min(1.0, (len(verb_bullets) / bullet_base) / 0.6)
    length_points = 10 if 250 <= word_count <= 900 else (5 if 150 <= word_count <= 1200 else 0)
    penalty = min(15, 3 * len(weak_hits))
    score = max(0, min(100, round(keyword_points + metric_points + verb_points + length_points - penalty)))
    verdict = "STRONG MATCH" if score >= 80 else ("NEEDS POLISH" if score >= 60 else "HIGH RISK")

    mistakes = []
    if bullets and len(quantified) / len(bullets) < 0.5:
        mistakes.append({
            "severity": "critical",
            "title": "Most bullets lack measurable impact",
            "detail": f"{len(quantified)} of {len(bullets)} bullets include a number with a unit (%, ms, users, $). Add the outcome of each project.",
        })
    if not has_email:
        mistakes.append({
            "severity": "critical",
            "title": "No contact email detected",
            "detail": "Recruiters and ATS parsers expect a reachable email address near the top of the resume.",
        })
    if word_count < 150:
        mistakes.append({
            "severity": "critical",
            "title": "Resume is too thin",
            "detail": f"Only {word_count} words. Add projects, scope, and technology choices.",
        })
    if word_count > 1200:
        mistakes.append({
            "severity": "improve",
            "title": "Resume is too long for a fast screen",
            "detail": f"{word_count} words. Keep to the most relevant 1 to 2 pages.",
        })
    if weak_hits:
        mistakes.append({
            "severity": "improve",
            "title": "Filler phrases dilute your impact",
            "detail": "Remove: " + ", ".join(f'"{p}"' for p in weak_hits) + ". Replace each with a concrete action and result.",
        })
    if responsibility_bullets:
        mistakes.append({
            "severity": "improve",
            "title": "Duty-style bullets (\"Responsible for...\")",
            "detail": f"{len(responsibility_bullets)} bullet(s) describe duties, not results. Lead with a strong verb.",
        })
    if first_person >= 3:
        mistakes.append({
            "severity": "improve",
            "title": "Heavy first-person voice",
            "detail": f'The word "I" appears {first_person} times. Resumes usually drop the pronoun and start bullets with verbs.',
        })
    if terms and len(matched) / len(terms) < 0.4:
        mistakes.append({
            "severity": "critical",
            "title": "Low job-description keyword coverage",
            "detail": f"Only {len(matched)} of {len(terms)} required IT keywords appear in your resume.",
        })
    if not terms:
        mistakes.append({
            "severity": "improve",
            "title": "Job description has no recognised IT keywords",
            "detail": "Paste the complete posting, including the tech stack and requirements section.",
        })

    rewrites = []
    for bullet in [b for b in bullets if not _is_quantified(b)][:3]:
        # Keep the candidate's own wording and only add the result they must supply.
        rewrites.append({
            "before": bullet,
            "after": f"{bullet.rstrip('.')}, resulting in [measurable outcome: %, time saved, cost, or users].",
        })

    improvements = []
    if missing:
        improvements.append(f"Add evidence of {', '.join(missing[:5])} with a project and a result.")
    if quantified and len(quantified) < len(bullets):
        improvements.append("Put one measurable outcome in every experience bullet.")
    improvements.append("Mirror the job description's exact wording for the 3 most important skills.")

    return {
        "id": str(uuid.uuid4()),
        "company": company,
        "role": role,
        "match_score": score,
        "verdict": verdict,
        "score_breakdown": {
            "keywords": round(keyword_points, 1),
            "impact_metrics": round(metric_points, 1),
            "action_verbs": round(verb_points, 1),
            "length": length_points,
            "filler_penalty": -penalty,
        },
        "matched_keywords": matched,
        "missing_keywords": missing,
        "mistakes": mistakes,
        "rewrites": rewrites,
        "improvements": improvements,
        "stats": {"words": word_count, "bullets": len(bullets), "quantified_bullets": len(quantified)},
    }


def sync_board(conn, user_id: str, result: dict) -> dict:
    """Push audit findings to the Improvement Board. Never overwrites a user's column choice."""
    added = 0
    for mistake in result["mistakes"]:
        column = "critical" if mistake["severity"] == "critical" else "improve"
        added += _insert_board_item(conn, user_id, column, "Resume audit", mistake["title"],
                                    mistake["detail"], f"mistake:{mistake['title']}")
    for keyword in result["missing_keywords"]:
        added += _insert_board_item(conn, user_id, "improve", "JD keyword gap",
                                    f"Show evidence of {keyword}",
                                    f"{result['company']} / {result['role']} asks for {keyword}. Add a project that uses it.",
                                    f"kw:{keyword}")
    # Keywords that are now present resolve their gap items automatically.
    for keyword in result["matched_keywords"]:
        conn.execute(
            """UPDATE board_items SET column_state = 'fixed'
               WHERE user_id = ? AND dedupe_key = ? AND column_state != 'fixed'""",
            (user_id, f"kw:{keyword}"),
        )
    return {"added": added}


def _insert_board_item(conn, user_id, column, source, title, detail, dedupe_key) -> int:
    cur = conn.execute(
        """INSERT OR IGNORE INTO board_items (id, user_id, column_state, source_label, title, detail, dedupe_key)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (str(uuid.uuid4()), user_id, column, source, title, detail, dedupe_key),
    )
    return cur.rowcount
