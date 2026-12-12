"""Tailored resume draft for one job description.

Rules this module follows:
- It uses only text already in the candidate's resume. It never adds a skill, employer,
  title, date, or number that the candidate did not write.
- Anything the candidate still has to supply is written in [square brackets].
- JD keywords the resume lacks go into review notes, not into the resume.
"""
import base64
import io
import re
import zipfile
from xml.sax.saxutils import escape

from . import ai_gateway
from . import resume as resume_mod

WEAK_OPENERS = [
    ("responsible for ", ""),
    ("helped with ", "Supported "),
    ("helped ", "Supported "),
    ("assisted with ", "Supported "),
    ("assisted ", "Supported "),
    ("worked on ", "Contributed to "),
]
RESULT_PLACEHOLDER = "[add a measurable result: %, time saved, users, or cost]"
NAME_PLACEHOLDER = "[Your full name]"
EMAIL_PLACEHOLDER = "[your email]"


def _header(resume_text: str) -> tuple[str, list[str]]:
    lines = [line.strip() for line in resume_text.splitlines() if line.strip()]
    first = lines[0] if lines else ""
    name = ""
    contact: list[str] = []
    if "|" in first:
        parts = [p.strip() for p in first.split("|") if p.strip()]
        name = parts[0] if parts and "@" not in parts[0] else ""
        contact = [p for p in parts[1:] if p]
    elif "@" not in first and first and len(first) <= 60 and not re.search(r"\d", first):
        name = first
    emails = resume_mod.EMAIL_RE.findall(resume_text)
    if emails and not any(emails[0] in c for c in contact):
        contact.insert(0, emails[0])
    if not any("@" in c for c in contact):
        contact.insert(0, EMAIL_PLACEHOLDER)
    return name or NAME_PLACEHOLDER, contact


def _rewrite(bullet: str) -> str:
    text = bullet.strip().rstrip(".")
    lower = text.lower()
    for old, new in WEAK_OPENERS:
        if lower.startswith(old):
            text = new + text[len(old):]
            break
    text = text[:1].upper() + text[1:]
    return text


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    return cleaned[:60] or "resume"


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def _terms(text: str) -> set[str]:
    return {label for label in resume_mod.lexicon_labels() if resume_mod.term_present(label, text)}


def accept_rewrite(source: str, candidate: object) -> str | None:
    """Keep an AI rewrite only if it adds no number, skill, or tool that the source bullet lacks."""
    if not isinstance(candidate, str):
        return None
    text = " ".join(candidate.split()).strip()
    if not text or len(text) > 300 or "@" in text or "|" in text or len(text.split()) < 4:
        return None
    if not _numbers(text) <= _numbers(source):
        return None
    if not _terms(text) <= _terms(source):
        return None
    return text[:1].upper() + text[1:].rstrip(".")


def ai_rewrites(resume_text: str, audit: dict) -> tuple[list[str | None], str]:
    """Return (rewrites aligned with experience bullets, source label). Source is 'ai' or 'rules'."""
    bullets = resume_mod.experience_bullets(resume_text)
    none_list: list[str | None] = [None] * len(bullets)
    raw = ai_gateway.rewrite_bullets(bullets, audit["role"], audit["company"],
                                     audit["matched_keywords"] + audit["missing_keywords"])
    if not raw:
        return none_list, "rules"
    checked = [accept_rewrite(source, candidate) for source, candidate in zip(bullets, raw)]
    return checked, ("ai" if any(checked) else "rules")


def build_draft(resume_text: str, audit: dict, ai_lines: list[str | None] | None = None,
                source: str = "rules") -> dict:
    name, contact = _header(resume_text)
    role = audit["role"]
    company = audit["company"]
    matched = audit["matched_keywords"]
    missing = audit["missing_keywords"]
    jd_labels = matched + missing

    bullets = resume_mod.experience_bullets(resume_text)

    def relevance(text: str) -> int:
        return sum(1 for label in jd_labels if resume_mod.term_present(label, text))

    paired = list(zip(bullets, ai_lines or [None] * len(bullets)))
    ordered = sorted(paired, key=lambda pair: -relevance(pair[0]))  # stable: keeps original order on ties
    experience: list[str] = []
    needs_result: list[str] = []
    for bullet, ai_line in ordered:
        line = ai_line or _rewrite(bullet)
        if resume_mod.is_quantified(bullet):
            experience.append(line + ".")
        else:
            experience.append(f"{line}. {RESULT_PLACEHOLDER}")
            needs_result.append(line)

    skills_line = ", ".join(matched) if matched else "[list the tools you have used for this role]"
    summary = f"Targeting {role} roles at {company}. Core skills: {skills_line}."

    notes: list[str] = [
        "Check every line against your real experience before you send this.",
        "Experience bullets are not grouped under job titles, companies, or dates, because the draft cannot tell which bullet belongs to which job. Group them by hand.",
    ]
    if source == "ai":
        notes.append("Bullet wording was refined by AI. Every number and tool in each rewritten bullet was checked against your original bullet, and any bullet that failed the check kept its original wording. Still read each line before you send it.")
    if needs_result:
        notes.append(f"{len(needs_result)} bullet(s) need a measurable result. Each one is marked in brackets.")
    if missing:
        notes.append("The job asks for these, and your resume does not show them yet: "
                     + ", ".join(missing)
                     + ". Add one only if it is true, with a real project behind it. Otherwise leave it out.")

    sections = [
        {"title": "Summary", "lines": [summary]},
        {"title": "Skills", "lines": [skills_line]},
        {"title": "Experience", "lines": experience},
    ]
    markdown_lines = [f"# {name}", " | ".join(contact), ""]
    for section in sections:
        markdown_lines.append(f"## {section['title']}")
        for line in section["lines"]:
            markdown_lines.append(f"- {line}" if section["title"] == "Experience" else line)
        markdown_lines.append("")
    markdown = "\n".join(markdown_lines).rstrip() + "\n"

    placeholder_count = sum(line.count("[") for section in sections for line in section["lines"])
    return {
        "name": name,
        "contact": contact,
        "sections": sections,
        "markdown": markdown,
        "notes": notes,
        "placeholder_count": placeholder_count,
        "filename_stem": f"{_slug(name)}-tailored-{_slug(company)}",
    }


def _run(text: str, bold: bool = False, size_half_points: int | None = None) -> str:
    props = ""
    if bold:
        props += "<w:b/>"
    if size_half_points:
        props += f'<w:sz w:val="{size_half_points}"/>'
    props_xml = f"<w:rPr>{props}</w:rPr>" if props else ""
    return f'<w:r>{props_xml}<w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _para(text: str, bold: bool = False, size_half_points: int | None = None, space_after: int = 80) -> str:
    return (f'<w:p><w:pPr><w:spacing w:after="{space_after}"/></w:pPr>'
            f"{_run(text, bold, size_half_points)}</w:p>")


def to_docx(draft: dict) -> bytes:
    body = [_para(draft["name"], bold=True, size_half_points=32, space_after=60),
            _para(" | ".join(draft["contact"]), space_after=200)]
    for section in draft["sections"]:
        body.append(_para(section["title"], bold=True, size_half_points=24, space_after=60))
        for line in section["lines"]:
            text = f"• {line}" if section["title"] == "Experience" else line
            body.append(_para(text))
        body.append(_para("", space_after=120))
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body)}<w:sectPr/></w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def draft_payload(resume_text: str, audit: dict) -> dict:
    ai_lines, source = ai_rewrites(resume_text, audit)
    draft = build_draft(resume_text, audit, ai_lines, source)
    return {
        "source": source,
        "markdown": draft["markdown"],
        "notes": draft["notes"],
        "placeholder_count": draft["placeholder_count"],
        "docx_base64": base64.b64encode(to_docx(draft)).decode("ascii"),
        "filename_stem": draft["filename_stem"],
    }
