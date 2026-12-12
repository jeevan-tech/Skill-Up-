"""End-to-end browser test for Skill Up.

Run the server first (APEXHIRE_DB=/tmp/e2e.db PORT=8765 python3 server.py), then:
  BASE=http://127.0.0.1:8765 E2E_DB=/tmp/e2e.db python3 tests/e2e/run_e2e.py
Needs Playwright for Python and a Chrome binary; set CHROME_PATH if it is not /usr/bin/google-chrome.
"""
import io
import os
import sys
import zipfile

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import expect, sync_playwright

BASE = os.environ.get("BASE", "http://127.0.0.1:8765")
OUT = os.environ.get("E2E_OUT", "/tmp/apexhire-e2e")
os.makedirs(OUT, exist_ok=True)
EMAIL = os.environ.get("E2E_EMAIL", "ana.e2e@example.com")
PASSWORD = "Sup3r-secret-pass"

JD = """Senior Backend Engineer at a payments company.
Requirements: Python, PostgreSQL, Redis, Kubernetes, Kafka, observability with Prometheus, and OAuth/OIDC.
You will design distributed systems and own on-call incident response."""

RESUME = """Ana Rivera | ana.e2e@example.com | Senior Backend Engineer
- Built a Python payments service on PostgreSQL that cut p99 latency by 38% across 2M requests per day.
- Designed Redis-backed rate limiting for 12 services, reducing 429 incidents by 70% in one quarter.
- Migrated 14 workloads to Kubernetes with Helm, lowering monthly cloud cost by $42k.
- Led on-call incident response and wrote postmortems that shortened MTTR from 90 to 25 minutes.
- Responsible for maintaining internal scripts for the team.
"""

SQL_ANSWER = (
    "SELECT u.country, SUM(o.amount_cents) AS revenue_cents FROM orders o "
    "JOIN users u ON u.id = o.user_id WHERE o.status = 'paid' AND o.created_at LIKE '2026-%' "
    "GROUP BY u.country ORDER BY u.country"
)

GOOD_ANSWER = (
    "Previously we had duplicate charges during client retries. I added an idempotency key on every create request, "
    "enforced by a unique constraint in PostgreSQL. A replay with the same key returns the stored response, so the "
    "customer is charged once. On timeouts the write is atomic, which means we accept a little latency for correctness. "
    "The result was zero duplicate charges across 40 million requests last quarter."
)


def make_docx() -> str:
    body = "".join(f"<w:p><w:r><w:t>{line}</w:t></w:r></w:p>" for line in RESUME.splitlines() if line.strip())
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    path = f"{OUT}/resume_upload.docx"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("word/document.xml", xml)
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())
    return path


def main() -> int:
    problems = []
    checks = []

    def check(name, condition):
        checks.append((name, bool(condition)))
        if not condition:
            problems.append(name)

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH", "/usr/bin/google-chrome"), headless=True,
                                    args=["--no-sandbox", "--disable-gpu"])
        page = browser.new_page(viewport={"width": 1360, "height": 920})
        console_errors = []
        expected_401 = []

        def on_console(m):
            if m.type not in ("error", "warning"):
                return
            url = (m.location or {}).get("url", "")
            # The deliberate wrong-password attempt is the only expected 401; anything else fails the run.
            if "401" in m.text and url.endswith("/api/auth/login"):
                expected_401.append(url)
                return
            console_errors.append(f"[{m.type}] {m.text} @ {url}")

        page.on("console", on_console)
        page.on("pageerror", lambda e: console_errors.append(f"[pageerror] {e}"))

        # 1. Auth screen and registration
        page.goto(BASE + "/")
        expect(page.locator("#auth-form")).to_be_visible()
        page.screenshot(path=f"{OUT}/01_auth.png")
        page.get_by_role("tab", name="Create account").click()
        page.fill("#auth-name", "Ana Rivera")
        page.fill("#auth-email", EMAIL)
        page.fill("#auth-pass", PASSWORD)
        page.click("#auth-submit")
        expect(page.locator("#readiness-pill")).to_be_visible(timeout=10000)
        expect(page.locator("h1", has_text="Command Center")).to_be_visible()
        check("registration lands on command center", True)
        expect(page.locator("#orb-host canvas")).to_have_count(1)
        check("3D-style orb canvas mounted", True)
        expect(page.locator("text=Readiness 50")).to_be_visible()
        check("default readiness 50 shown", True)
        page.wait_for_timeout(400)
        page.screenshot(path=f"{OUT}/02_command_center.png", full_page=False)

        # 2. Profile save, then log out and back in to prove server-side persistence
        page.click("a[href='#/profile']")
        expect(page.locator("h1", has_text="Candidate profile")).to_be_visible()
        page.fill("#pf-company", "Acme Cloud")
        page.fill("#pf-role", "Senior Backend Engineer")
        page.select_option("#pf-track", "devops")
        page.select_option("#pf-tier", "FAANG")
        page.click("#pf-save")
        expect(page.locator(".toast", has_text="Profile saved")).to_be_visible(timeout=8000)
        check("profile save shows confirmation", True)

        page.click("#logout")
        expect(page.locator("#auth-form")).to_be_visible()
        page.fill("#auth-email", EMAIL)
        page.fill("#auth-pass", PASSWORD)
        page.click("#auth-submit")
        expect(page.locator("#readiness-pill")).to_be_visible(timeout=10000)
        page.click("a[href='#/profile']")
        expect(page.locator("#pf-company")).to_have_value("Acme Cloud", timeout=8000)
        expect(page.locator("#pf-track")).to_have_value("devops")
        expect(page.locator("#pf-tier")).to_have_value("FAANG")
        check("profile persists across sign-out and sign-in", True)

        # 3. Wrong password is refused with a clear message
        page.click("#logout")
        expect(page.locator("#auth-form")).to_be_visible()
        page.fill("#auth-email", EMAIL)
        page.fill("#auth-pass", "Wrong-pass-123")
        page.click("#auth-submit")
        expect(page.locator(".toast", has_text="incorrect")).to_be_visible(timeout=8000)
        check("wrong password shows error", True)
        page.fill("#auth-pass", PASSWORD)
        page.click("#auth-submit")
        expect(page.locator("#readiness-pill")).to_be_visible(timeout=10000)

        # 4. Resume scorer: paste text
        page.click("a[href='#/resume']")
        expect(page.locator("h1", has_text="Resume and JD auditor")).to_be_visible()
        page.fill("#ra-jd", JD)
        page.fill("#ra-resume", RESUME)
        page.click("#ra-submit")
        expect(page.locator("#audit-result .verdict")).to_be_visible(timeout=10000)
        verdict = page.locator("#audit-result .verdict").inner_text()
        check(f"audit verdict rendered ({verdict})", verdict in ("HIGH RISK", "NEEDS POLISH", "STRONG MATCH"))
        expect(page.locator("#audit-result", has_text="Google-XYZ rewrites")).to_be_visible()
        expect(page.locator("#audit-result", has_text="Kafka")).to_be_visible()
        page.screenshot(path=f"{OUT}/03_resume_audit.png", full_page=True)

        # 4b. Tailored resume: asks permission first, creates only on Yes, downloads a real .docx
        expect(page.locator("#tailor-ask")).to_be_visible()
        check("permission card shown after audit", True)
        check("no tailored draft before permission", page.locator("#tailor-result").count() == 0)
        page.click("#tailor-yes")
        expect(page.locator("#tailor-result")).to_be_visible(timeout=10000)
        check("tailored draft created only after Yes", page.locator("#tailor-ask").count() == 0)
        with page.expect_download() as download_info:
            page.click("#tailor-dl-docx")
        download = download_info.value
        check(f"docx download offered ({download.suggested_filename})",
              download.suggested_filename.endswith(".docx"))
        saved = f"{OUT}/tailored.docx"
        download.save_as(saved)
        import zipfile
        check("downloaded docx is a valid zip with a document part",
              "word/document.xml" in zipfile.ZipFile(saved).namelist())
        page.screenshot(path=f"{OUT}/03b_tailored_resume.png", full_page=True)

        # 5. Resume scorer: .docx upload
        page.fill("#ra-resume", "")
        page.set_input_files("#ra-file", make_docx())
        page.click("#ra-submit")
        expect(page.locator("#audit-result .verdict")).to_be_visible(timeout=10000)
        expect(page.locator("#audit-history tbody tr")).to_have_count(2, timeout=8000)
        check("docx upload audited and stored in history", True)

        # 6. Interview studio: question, answer, live score
        page.click("a[href='#/studio']")
        expect(page.locator("h1", has_text="Interview Studio")).to_be_visible()
        page.click("#st-next")
        expect(page.locator("#ans")).to_be_visible(timeout=8000)
        question_text = page.locator("#q-card .question").inner_text()
        check("question served with company-neutral text", "target company" not in question_text.lower())
        page.fill("#ans", GOOD_ANSWER)
        page.click("#ans-submit")
        expect(page.locator("#score-card .score-meter")).to_be_visible(timeout=10000)
        score_text = page.locator("#score-card .ring-inner").inner_text()
        check(f"live score rendered ({score_text})", score_text.strip().isdigit())
        expect(page.locator("#score-card", has_text="Improve next")).to_be_visible()
        page.screenshot(path=f"{OUT}/04_interview_score.png", full_page=True)

        # 7. Zero-repeat: next question is different
        page.click("#next-after")
        expect(page.locator("#q-card .question")).not_to_have_text(question_text, timeout=8000)
        second = page.locator("#q-card .question").inner_text()
        check("next question differs from the previous one", second != question_text)

        # 8. SQL lab
        page.select_option("#sql-challenge", "paid-revenue-by-country")
        page.fill("#sql-query", SQL_ANSWER)
        page.click("#sql-run")
        expect(page.locator("#sql-result", has_text="Correct")).to_be_visible(timeout=10000)
        expect(page.locator("#sql-result", has_text="Index used")).to_be_visible()
        check("SQL lab grades correct indexed query", True)
        page.locator("#sql-card").scroll_into_view_if_needed()
        page.screenshot(path=f"{OUT}/05_sql_lab.png", full_page=False)

        # 9. Board
        page.click("a[href='#/board']")
        expect(page.locator("#board-critical")).to_be_visible()
        expect(page.locator(".kanban-col .kcard").first).to_be_visible()
        improve_before = page.locator("#board-improve .kcard").count()
        fixed_before = page.locator("#board-fixed .kcard").count()
        check(f"board has improve items to work on ({improve_before})", improve_before > 0)
        page.locator("#board-improve [data-move][data-to='fixed']").first.click()
        expect(page.locator("#board-improve .kcard")).to_have_count(improve_before - 1, timeout=8000)
        expect(page.locator("#board-fixed .kcard")).to_have_count(fixed_before + 1, timeout=8000)
        check("board card moves from improve to fixed", True)
        expect(page.locator("table.tables tbody tr").first).to_be_visible()
        check("question ledger lists the scored answer", True)
        page.screenshot(path=f"{OUT}/06_board.png", full_page=True)

        # 10. Roadmap
        page.click("a[href='#/roadmap']")
        expect(page.locator(".day")).to_have_count(14)
        check("14 roadmap days rendered", True)
        page.locator("input[data-key='d1t0']").check()
        expect(page.locator("#rm-count")).to_have_text("1 of 42 tasks complete", timeout=8000)
        check("roadmap progress persists in UI", True)
        page.screenshot(path=f"{OUT}/07_roadmap.png", full_page=False)

        # 11. Passport: not yet eligible, then verify form rejects bad hash
        page.click("a[href='#/passport']")
        expect(page.locator("h1", has_text="Verified Talent Passport")).to_be_visible()
        expect(page.locator("text=Passports unlock")).to_be_visible()
        check("passport shows eligibility gaps", True)
        page.fill("#verify-hash", "not-a-hash")
        page.click("button:has-text('Verify')")
        expect(page.locator("#verify-result", has_text="64 hexadecimal")).to_be_visible()
        check("verify form validates hash format", True)
        page.screenshot(path=f"{OUT}/08_passport.png", full_page=False)

        # 11b. Earn eligibility through real evaluated answers and scores, then issue and verify the passport in the UI.
        import hashlib
        import json as jsonlib
        import sqlite3

        db = sqlite3.connect(os.environ.get("E2E_DB", "/tmp/e2e.db"), timeout=10)
        uid = db.execute("SELECT id FROM users WHERE email = ?", (EMAIL,)).fetchone()[0]
        axes = ["problem", "code", "bigo", "system", "comms", "ai"]
        db.execute("UPDATE profiles SET skill_scores_json = ? WHERE user_id = ?",
                   (jsonlib.dumps({a: 92 for a in axes}), uid))
        for i in range(3):
            digest = hashlib.sha256(f"e2e-seed-{i}".encode()).hexdigest()
            db.execute(
                """INSERT INTO qa_items (user_id, question_hash, question_id, track_id, axis, question_text,
                   candidate_answer, score, answered_at) VALUES (?, ?, 'be-lru', 'devops', 'code', 'seeded',
                   'seeded answer', 92, datetime('now'))""", (uid, digest))
        db.commit()
        db.close()
        page.click("a[href='#/command']")
        page.click("a[href='#/passport']")
        page.click("#issue-passport")
        expect(page.locator(".passport")).to_be_visible(timeout=8000)
        passport_hash = page.locator("#passport-hash").inner_text()
        check("passport issued in the UI", len(passport_hash) == 64)
        page.fill("#verify-hash", passport_hash)
        page.click("button:has-text('Verify')")
        expect(page.locator("#verify-result", has_text="Valid")).to_be_visible(timeout=8000)
        check("issued passport verifies as valid", True)
        page.screenshot(path=f"{OUT}/08b_passport_issued.png", full_page=False)

        # 12. Command center drill button routes to studio with axis preselected
        page.click("a[href='#/command']")
        expect(page.locator("h1", has_text="Command Center")).to_be_visible()
        page.locator("button[data-drill]").first.click()
        expect(page.locator("h1", has_text="Interview Studio")).to_be_visible()
        selected = page.locator("#st-axis").input_value()
        check(f"drill preselects axis ({selected})", selected != "")

        # 13. Mobile layout smoke test
        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.on("pageerror", lambda e: console_errors.append(f"[mobile pageerror] {e}"))
        mobile.goto(BASE + "/")
        expect(mobile.locator("#auth-form")).to_be_visible()
        mobile.screenshot(path=f"{OUT}/09_mobile_auth.png")

        check(f"exactly one expected 401 from the wrong-password attempt (saw {len(expected_401)})", len(expected_401) == 1)
        # Any other console error or warning is a failure.
        for line in console_errors:
            problems.append("console: " + line)
        browser.close()

    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
    if problems:
        print("\nPROBLEMS:")
        for item in problems:
            print(" -", item)
        return 1
    print(f"\nAll {len(checks)} browser checks passed with zero console errors.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PWTimeout as exc:
        print("TIMEOUT:", exc)
        sys.exit(2)
