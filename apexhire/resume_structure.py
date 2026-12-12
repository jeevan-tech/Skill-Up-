"""Section-aware resume parser shared by the audit and the tailored-resume writer.

It recognises the parts of a normal resume:
- name, title line(s), and contact line at the top
- section headings (ALL CAPS, or common titles such as "Skills" or "Experience")
- experience bullets (lines starting with a bullet marker), grouped by the job they sit under
- skills lines ("Label: item, item, item") inside the skills section
- everything else (job headers, dates, education, certifications) is kept verbatim

Only experience bullets and the summary are ever rewritten. Everything else is copied exactly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

BULLET_RE = re.compile(r"^\s*(?:[••◦▪‣·\-\*◦])\s*")
SUMMARY_NAMES = {"summary", "executive summary", "professional summary", "profile", "about", "about me"}
SKILLS_NAMES = {"skills", "core skills", "technical skills", "core technical skills", "key skills",
                "skills summary", "core technical skill", "technical proficiencies"}
EXPERIENCE_NAMES = {"experience", "professional experience", "work experience", "employment",
                    "employment history", "relevant experience", "career history"}
OTHER_NAMES = {"education", "education certifications", "education and certifications",
               "education & certifications", "certifications", "certificates", "projects", "awards",
               "publications", "languages", "achievements", "volunteering", "interests", "references"}


@dataclass
class Entry:
    kind: str                      # "text" | "bullet" | "skill" | "prose"
    text: str = ""                 # verbatim text for text/prose/bullet
    label: str = ""                # skill category label, e.g. "Cloud Platforms"
    items: list[str] = field(default_factory=list)   # skill items in original order
    group: int = -1                # experience job group id for bullets


@dataclass
class Section:
    heading: str
    kind: str                      # "summary" | "skills" | "experience" | "other"
    entries: list[Entry] = field(default_factory=list)


@dataclass
class Resume:
    name: str
    header_lines: list[str]        # title lines between name and contact, verbatim
    contact: str                   # contact line verbatim, "" if none
    sections: list[Section]
    structured: bool               # False when no headings were found (plain text fallback)


MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"


def clean_line(line: str) -> str:
    """Tidy one extracted line: collapse spacing and separate dates that were glued to the text before them.

    Example: "Movate  |  Hyderabad, IndiaMay 2023 – Present" -> "Movate | Hyderabad, India | May 2023 – Present".
    """
    text = " ".join(line.split())
    text = re.sub(rf"(?<=[A-Za-z\.\)\]])(?=(?:{MONTH} \d{{4}}))", " | ", text)
    text = re.sub(r"(?<=[A-Za-z\)\.])(?=\d{4}\b)", " | ", text)
    text = re.sub(r"(?<=[\)\.])(?=Issued \d{4})", " | ", text)
    text = re.sub(r"\s*\|\s*\|\s*", " | ", text)
    return text.strip()


def _letters(text: str) -> str:
    return re.sub(r"[^A-Za-z]", "", text)


def _heading_kind(line: str) -> str | None:
    """Return the section kind if the line is a heading, else None."""
    stripped = line.strip()
    if not stripped or len(stripped) > 60 or BULLET_RE.match(stripped):
        return None
    key = re.sub(r"[^a-z& ]", "", stripped.lower()).replace("&", "and").strip()
    key = re.sub(r"\s+", " ", key)
    for kind, names in (("summary", SUMMARY_NAMES), ("skills", SKILLS_NAMES),
                        ("experience", EXPERIENCE_NAMES), ("other", OTHER_NAMES)):
        if key in names or key.replace(" and ", " ") in {n.replace(" and ", " ") for n in names}:
            return kind
    letters = _letters(stripped)
    if len(letters) >= 4 and letters.isupper() and not any(ch in stripped for ch in "@|•"):
        # Unknown ALL CAPS heading: treat as "other" so its lines are copied verbatim.
        return "other"
    return None


def _split_skill_items(text: str) -> list[str]:
    """Split on commas that are not inside parentheses, keeping each item intact."""
    items, depth, current = [], 0, ""
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            items.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        items.append(current.strip())
    return [item for item in items if item]


def _is_contact(line: str) -> bool:
    return "@" in line or "http" in line.lower() or bool(re.search(r"\+\d{2}\s?\d{6,}", line)) \
        or "linkedin" in line.lower() or "github" in line.lower()


def parse(text: str) -> Resume:
    raw_lines = [line.rstrip() for line in text.splitlines()]
    lines = [line for line in raw_lines if line.strip()]
    if not lines:
        return Resume(name="", header_lines=[], contact="", sections=[], structured=False)

    first_heading = next((i for i, line in enumerate(lines) if i > 0 and _heading_kind(line)), None)
    header_end = first_heading if first_heading is not None else 0
    name = lines[0].strip()
    header_block = lines[1:header_end] if first_heading is not None else []
    contact = next((clean_line(line) for line in header_block if _is_contact(line)), "")
    header_lines = [clean_line(line) for line in header_block if clean_line(line) and clean_line(line) != contact]

    if first_heading is None:
        bullets = [Entry(kind="bullet", text=BULLET_RE.sub("", line).strip())
                   for line in lines[1:] if BULLET_RE.match(line)]
        return Resume(name=name, header_lines=[], contact=contact,
                      sections=[Section(heading="", kind="experience", entries=bullets)] if bullets else [],
                      structured=False)

    sections: list[Section] = []
    current: Section | None = None
    group_counter = -1
    previous_was_bullet = False
    for line in lines[first_heading:]:
        kind = _heading_kind(line)
        if kind:
            current = Section(heading=line.strip(), kind=kind)
            sections.append(current)
            group_counter = -1
            previous_was_bullet = False
            continue
        if current is None:
            current = Section(heading="", kind="other")
            sections.append(current)
        stripped = line.strip()
        if BULLET_RE.match(line):
            body = BULLET_RE.sub("", line).strip()
            if not previous_was_bullet:
                group_counter += 1
            current.entries.append(Entry(kind="bullet", text=body, group=group_counter))
            previous_was_bullet = True
            continue
        previous_was_bullet = False
        if current.kind == "skills" and ":" in stripped and len(stripped.split(":", 1)[0]) <= 40:
            label, rest = stripped.split(":", 1)
            current.entries.append(Entry(kind="skill", label=label.strip(), items=_split_skill_items(rest),
                                         text=stripped))
            continue
        if current.kind == "summary":
            current.entries.append(Entry(kind="prose", text=stripped))
            continue
        if current.kind == "experience":
            group_counter += 1  # a job header starts a new group
        current.entries.append(Entry(kind="text", text=clean_line(stripped)))

    return Resume(name=name, header_lines=header_lines, contact=contact, sections=sections, structured=True)


def experience_bullets(text: str) -> list[str]:
    """Experience bullets only, in document order. Skills, summary, headers and dates are excluded."""
    parsed = parse(text)
    result: list[str] = []
    for section in parsed.sections:
        if section.kind == "experience":
            result.extend(entry.text for entry in section.entries if entry.kind == "bullet" and entry.text)
    return result
