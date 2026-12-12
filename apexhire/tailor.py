"""Tailored resume draft for one job description.

Rules this module follows:
- The resume keeps its own structure. Names, titles, companies, dates, education and certifications are
  copied exactly. Only experience bullets and a single-paragraph summary can be reworded.
- Within each job, bullets that match the job description move first. Skills lines are reordered the same
  way. Nothing is added, removed, or invented.
- A reworded line (AI or rules) is only used if it adds no number, skill, tool, company or role that the
  original line lacks. Anything missing stays in [square brackets] for the candidate to fill in.
- Keywords the job wants and the resume lacks go into review notes, never into the resume body.
"""
from __future__ import annotations

import base64
import io
import re
import zipfile
from xml.sax.saxutils import escape

from . import ai_gateway
from . import resume as resume_mod
from . import resume_structure as structure

NAME_PLACEHOLDER = "[Your full name]"
EMAIL_PLACEHOLDER = "[your email]"
WEAK_OPENERS = [
    ("responsible for ", ""),
    ("helped with ", "Supported "),
    ("helped ", "Supported "),
    ("assisted with ", "Supported "),
    ("assisted ", "Supported "),
    ("worked on ", "Contributed to "),
]


# ---------- helpers ----------

def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def _terms(text: str) -> set[str]:
    return {label for label in resume_mod.lexicon_labels() if resume_mod.term_present(label, text)}


def _rewrite_default(bullet: str) -> str:
    text = bullet.strip().rstrip(".")
    lower = text.lower()
    for old, new in WEAK_OPENERS:
        if lower.startswith(old):
            text = new + text[len(old):]
            break
    return text[:1].upper() + text[1:]


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    return cleaned[:60] or "resume"


BANNED_WORDS = ["results-driven", "results driven", "passionate", "dynamic", "synergy", "leveraged", "spearheaded",
                "seamless", "robust", "cutting-edge", "cutting edge", "proven track record", "go-getter", "guru",
                "rockstar", "ninja", "thought leader"]
WEAK_START = re.compile(r"^(?:responsible for|helped|worked on|assisted|involved in|participated in|tasked with)\b", re.I)


def accept_rewrite(source: str, candidate: object, company: str, role: str,
                   max_len: int = 300, min_words: int = 4) -> str | None:
    """Return the cleaned rewrite if it adds nothing the source lacks and reads well; otherwise None."""
    if not isinstance(candidate, str):
        return None
    text = " ".join(candidate.split()).strip()
    if not text or len(text) > max_len or "@" in text or "|" in text:
        return None
    if len(text.split()) < min_words:
        return None
    if WEAK_START.match(text):
        return None
    source_lower = source.lower()
    for word in BANNED_WORDS:
        if word in text.lower() and word not in source_lower:
            return None
    if not _numbers(text) <= _numbers(source):
        return None
    if not _terms(text) <= _terms(source):
        return None
    lowered, source_lower = text.lower(), source.lower()
    for fact in (company.strip().lower(), role.strip().lower()):
        if fact and fact in lowered and fact not in source_lower:
            return None
    return text


def _relevance(text: str, labels: list[str]) -> int:
    return sum(1 for label in labels if resume_mod.term_present(label, text))


# ---------- AI step ----------

def ai_rewrites(resume_text: str, audit: dict) -> tuple[list[str | None], str | None, str]:
    """Return (bullet rewrites aligned with experience bullets, summary rewrite, source 'ai' or 'rules')."""
    parsed = structure.parse(resume_text)
    bullets = structure.experience_bullets(resume_text)
    summary_entries = [e for s in parsed.sections if s.kind == "summary" for e in s.entries if e.kind == "prose"]
    summary_source = summary_entries[0].text if len(summary_entries) == 1 else None

    items = [{"id": f"b{i}", "text": text} for i, text in enumerate(bullets)]
    if summary_source:
        items.append({"id": "summary", "text": summary_source})
    keywords = audit["matched_keywords"] + audit["missing_keywords"]
    raw = ai_gateway.rewrite_items(items, audit["role"], audit["company"], keywords) if items else None
    if not raw:
        return [None] * len(bullets), None, "rules"

    company, role = audit["company"], audit["role"]
    bullet_lines: list[str | None] = []
    for i, source in enumerate(bullets):
        accepted = accept_rewrite(source, raw.get(f"b{i}"), company, role)
        bullet_lines.append(accepted[:1].upper() + accepted[1:].rstrip(".") if accepted else None)
    summary_line = None
    if summary_source and "summary" in raw:
        accepted = accept_rewrite(summary_source, raw["summary"], company, role, max_len=600, min_words=6)
        if accepted:
            summary_line = accepted if accepted.endswith((".", "!", "?")) else accepted + "."
    used = any(line for line in bullet_lines) or summary_line is not None
    return bullet_lines, summary_line, ("ai" if used else "rules")


# ---------- draft ----------

def _contact_line(contact: str) -> str:
    if "@" in contact:
        return contact
    return f"{EMAIL_PLACEHOLDER} | {contact}" if contact else EMAIL_PLACEHOLDER


def _split_dates(text: str) -> tuple[str, str]:
    """Split "Company | Location | May 2023 – Present" into ("Company | Location", "May 2023 – Present")."""
    matches = list(re.finditer(rf"\s\|\s(?=(?:{structure.MONTH}\s\d{{4}}|\d{{4}}\b))", text))
    if not matches:
        return text, ""
    last = matches[-1]
    return text[:last.start()], text[last.end():]


def build_draft(resume_text: str, audit: dict, ai_bullets: list[str | None] | None = None,
                ai_summary: str | None = None, source: str = "rules") -> dict:
    parsed = structure.parse(resume_text)
    matched = audit["matched_keywords"]
    missing = audit["missing_keywords"]
    jd_labels = matched + missing

    name = parsed.name if parsed.name and "@" not in parsed.name and "|" not in parsed.name \
        and len(parsed.name) <= 80 else NAME_PLACEHOLDER

    bullet_entries = [e for s in parsed.sections if s.kind == "experience" for e in s.entries if e.kind == "bullet"]
    ai_for = {id(entry): (ai_bullets[i] if ai_bullets and i < len(ai_bullets) else None)
              for i, entry in enumerate(bullet_entries)}

    blocks: list[dict] = [{"type": "name", "text": name}]
    for line in parsed.header_lines:
        blocks.append({"type": "line", "text": line})
    blocks.append({"type": "line", "text": _contact_line(parsed.contact)})

    results_needed: list[str] = []
    for section in parsed.sections:
        if section.heading:
            blocks.append({"type": "heading", "text": section.heading})
        if section.kind == "summary":
            prose_count = sum(1 for e in section.entries if e.kind == "prose")
            for entry in section.entries:
                if entry.kind == "prose" and ai_summary and prose_count == 1:
                    blocks.append({"type": "para", "text": ai_summary})
                else:
                    blocks.append({"type": "para", "text": entry.text})
        elif section.kind == "skills":
            for entry in section.entries:
                if entry.kind == "skill":
                    relevant = [i for i in entry.items if _relevance(i, matched)]
                    other = [i for i in entry.items if not _relevance(i, matched)]
                    blocks.append({"type": "skill", "label": entry.label, "text": ", ".join(relevant + other)})
                else:
                    blocks.append({"type": "para", "text": entry.text})
        elif section.kind == "experience":
            entries = section.entries
            index = 0
            header_index = 0  # 0 = company line, 1 = role title, 2+ = project description
            while index < len(entries):
                entry = entries[index]
                if entry.kind != "bullet":
                    kind = ("jobhead", "role", "desc")[min(header_index, 2)]
                    blocks.append({"type": kind, "text": entry.text})
                    header_index += 1
                    index += 1
                    continue
                run = []
                while index < len(entries) and entries[index].kind == "bullet":
                    run.append(entries[index])
                    index += 1
                header_index = 0  # the next header line starts a new job
                # Within one job, bullets that match the job description come first (stable otherwise).
                run.sort(key=lambda e: -_relevance(e.text, jd_labels))
                for bullet in run:
                    line = ai_for.get(id(bullet)) or _rewrite_default(bullet.text)
                    if not resume_mod.is_quantified(bullet.text):
                        results_needed.append(bullet.text[:140])
                    blocks.append({"type": "bullet", "text": line + "."})
        else:
            for entry in section.entries:
                blocks.append({"type": "bullet" if entry.kind == "bullet" else "para", "text": entry.text})

    notes: list[str] = [
        "Check every line against your real experience before you send this.",
        "Only experience bullets and the summary were reworded. Job titles, companies, dates, education and certifications are copied exactly from your resume.",
        "Within each job, bullets that match this job move to the top, and the skills lists put matching skills first. Nothing was added.",
    ]
    if source == "ai":
        notes.append("Wording was refined by AI. Each rewritten line was checked so it adds no number, skill, tool, company or role that your original line lacks. Lines that failed kept their original wording.")
    if results_needed:
        notes.append(f"{len(results_needed)} bullet(s) have no measurable result. A real number (%, time saved, users, cost) is the strongest upgrade you can make. They are listed below; add a result only if it is true.")
    if missing:
        notes.append("This job asks for these, and your resume does not show them yet: "
                     + ", ".join(missing)
                     + ". Add one only if it is true and you have done it.")

    markdown_lines: list[str] = []
    for block in blocks:
        kind, text = block["type"], block.get("text", "")
        if kind == "name":
            markdown_lines += [f"# {text}", ""]
        elif kind == "line":
            markdown_lines += [text, ""]
        elif kind == "heading":
            markdown_lines += [f"## {text}"]
        elif kind == "jobhead":
            left, right = _split_dates(text)
            markdown_lines += [f"**{left}**" + (f" · {right}" if right else "")]
        elif kind == "role":
            markdown_lines += [f"*{text}*"]
        elif kind == "desc":
            markdown_lines += [f"_{text}_", ""]
        elif kind == "bullet":
            markdown_lines += [f"- {text}"]
        elif kind == "skill":
            markdown_lines += [f"**{block['label']}:** {text}", ""]
        else:
            markdown_lines += [text, ""]
    markdown = re.sub(r"\n{3,}", "\n\n", "\n".join(markdown_lines).rstrip()) + "\n"

    placeholder_count = sum(block.get("text", "").count("[") for block in blocks)
    return {
        "name": name,
        "blocks": blocks,
        "markdown": markdown,
        "notes": notes,
        "results_needed": results_needed,
        "placeholder_count": placeholder_count,
        "filename_stem": f"{_slug(name)}-tailored-{_slug(company_of(audit))}",
        "source": source,
    }


def company_of(audit: dict) -> str:
    return audit.get("company", "") or "job"


# ---------- Word file (ATS-friendly single column template) ----------

NAVY = "1F3864"
TEXT = "222222"
MUTED = "555555"
TAB_RIGHT = 10512  # page width minus left and right margins, in twips (Letter, 0.6 inch margins)


def _runs(text: str, bold: bool = False, italic: bool = False, size: int | None = None,
          color: str | None = None, spacing: int | None = None) -> str:
    props = ""
    if bold:
        props += "<w:b/>"
    if italic:
        props += "<w:i/>"
    if color:
        props += f'<w:color w:val="{color}"/>'
    if spacing:
        props += f'<w:spacing w:val="{spacing}"/>'
    if size:
        props += f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>'
    rpr = f"<w:rPr>{props}</w:rPr>" if props else ""
    pieces = text.split("\t")
    inner = "<w:tab/>".join(f'<w:t xml:space="preserve">{escape(piece)}</w:t>' for piece in pieces)
    return f"<w:r>{rpr}{inner}</w:r>"


def _para(runs: str, before: int = 0, after: int = 60, indent: str = "", tabs: bool = False,
          border: bool = False, keep_next: bool = False) -> str:
    ppr = ""
    if keep_next:
        ppr += "<w:keepNext/>"
    if border:
        ppr += (f'<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="2" w:color="{NAVY}"/></w:pBdr>')
    if tabs:
        ppr += f'<w:tabs><w:tab w:val="right" w:pos="{TAB_RIGHT}"/></w:tabs>'
    ppr += f'<w:spacing w:before="{before}" w:after="{after}"/>{indent}'
    return f"<w:p><w:pPr>{ppr}</w:pPr>{runs}</w:p>"


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    "<w:docDefaults><w:rPrDefault><w:rPr>"
    '<w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/>'
    f'<w:color w:val="{TEXT}"/><w:sz w:val="20"/><w:szCs w:val="20"/><w:lang w:val="en-US"/>'
    '</w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
    '<w:spacing w:after="60" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    "</w:styles>"
)


def to_docx(draft: dict) -> bytes:
    body: list[str] = []
    bullet_indent = '<w:ind w:left="300" w:hanging="200"/>'
    for block in draft["blocks"]:
        kind, text = block["type"], block.get("text", "")
        if kind == "name":
            body.append(_para(_runs(text, bold=True, size=40, color=NAVY), after=40))
        elif kind == "line":
            body.append(_para(_runs(text, size=19, color=MUTED), after=20))
        elif kind == "heading":
            body.append(_para(_runs(text.upper(), bold=True, size=21, color=NAVY, spacing=12),
                              before=220, after=100, border=True, keep_next=True))
        elif kind == "jobhead":
            left, right = _split_dates(text)
            runs = _runs(left, bold=True, size=21)
            if right:
                runs += _runs("\t" + right, size=19, color=MUTED)
            body.append(_para(runs, before=140, after=0, tabs=bool(right), keep_next=True))
        elif kind == "role":
            body.append(_para(_runs(text, italic=True, bold=True, size=20), after=40, keep_next=True))
        elif kind == "desc":
            body.append(_para(_runs(text, italic=True, size=19, color=MUTED), after=60))
        elif kind == "bullet":
            body.append(_para(_runs("•\t" + text, size=20), after=30, indent=bullet_indent))
        elif kind == "skill":
            body.append(_para(_runs(block["label"] + ": ", bold=True, size=20) + _runs(text, size=20), after=60))
        else:
            body.append(_para(_runs(text, size=20), after=80))
    sect = ('<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:top="720" w:right="864" w:bottom="720" w:left="864" w:header="360" '
            'w:footer="360" w:gutter="0"/></w:sectPr>')
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f"<w:body>{''.join(body)}{sect}</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>'
        "</Relationships>"
    )
    doc_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        "</Relationships>"
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{escape(draft['name'] + ' resume')}</dc:title>"
        "</cp:coreProperties>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)
        archive.writestr("word/_rels/document.xml.rels", doc_rels)
        archive.writestr("word/styles.xml", STYLES_XML)
        archive.writestr("docProps/core.xml", core)
    return buffer.getvalue()


# ---------- API payload ----------

def draft_payload(resume_text: str, audit: dict) -> dict:
    ai_bullets, ai_summary, source = ai_rewrites(resume_text, audit)
    draft = build_draft(resume_text, audit, ai_bullets, ai_summary, source)
    return {
        "source": source,
        "markdown": draft["markdown"],
        "notes": draft["notes"],
        "results_needed": draft["results_needed"],
        "preview": draft["blocks"],
        "placeholder_count": draft["placeholder_count"],
        "docx_base64": base64.b64encode(to_docx(draft)).decode("ascii"),
        "filename_stem": draft["filename_stem"],
    }
