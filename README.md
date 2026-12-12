# Skill Up

An IT-only interview command center: resume and job-description audit, a zero-repeat technical interviewer, a read-only SQL lab, a 14-day gap-to-offer roadmap, and a tamper-evident talent passport. Accounts and profiles are saved on the server.

## Run it

```bash
python3 server.py                # http://127.0.0.1:8080
```

No dependencies are required. Optional extras:

```bash
pip install pypdf                # enables PDF resume uploads
pip install pytest               # runs the test suite
```

Environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8080` | HTTP port |
| `HOST` | `127.0.0.1` | Bind address. Use `0.0.0.0` only behind TLS and a reverse proxy |
| `APEXHIRE_DB` | `data/apexhire.db` | SQLite database file |
| `AI_PROVIDER` | `none` | `none`, `ollama`, or `gemini`. Rewrites interview feedback wording and tailored resume bullets. Never the grade. Tailored bullets must pass a check that adds no new number or skill |
| `OLLAMA_URL` / `OLLAMA_MODEL` | `http://localhost:11434` / `llama3.1:8b` | Local zero-token model |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | none / `gemini-2.5-flash` | Cloud model |

## Test it

```bash
python3 -m pytest -q             # 72 backend tests: auth, profile, audit, interview, SQL sandbox, roadmap, passport, HTTP
```

A browser test in `tests/e2e/run_e2e.py` drives headless Chrome through registration, profile save and persistence across sign-out, audit by paste and by .docx upload, answer scoring, SQL grading, board moves, roadmap ticks, and passport issue and verify. It needs a running server and Playwright for Python.

## What is in it

- **Accounts.** Register and sign in with email and password. Passwords are stored as salted PBKDF2-SHA256 hashes (310,000 iterations). Sessions are bearer tokens that expire after 14 days and can be revoked by signing out. Five failed sign-ins lock the email for 15 minutes.
- **Profile.** Target company, role, company tier, level, and IT track. Saved on the server, so it follows you across devices. The server ignores any client-supplied skill scores.
- **Resume and JD auditor.** Paste text or upload .txt, .md, .docx, or .pdf (3 MB limit). Outputs a 0–100 match score, a verdict, mistakes ranked by severity, matched and missing IT keywords, and Google-XYZ rewrites. Rewrites use `[placeholders]` for numbers you must supply. The tool never invents metrics.
- **Improvement Board.** Audit findings and keyword gaps sync to three columns: critical, improve, and fixed. Re-auditing does not duplicate items, and a keyword that now appears in your resume moves its gap item to fixed.
- **Interview Studio.** Eight IT tracks (backend, frontend, full-stack, DevOps/SRE, data/AI, AppSec, enterprise support, QA/SDET). Questions are tailored to your company and to your biggest JD gap. A question is never served twice to the same account. Difficulty and the weakest axis adapt to your last score.
- **Deterministic scoring.** Each answer is scored 0–100 on concept coverage, structure (context, trade-off, number, result), depth, and communication. The same answer always gets the same score. Each answer returns a strength note and one improvement tip.
- **SQL Lab.** Runs your SELECT or WITH query on a fresh seeded SQLite copy. A SQLite authorizer blocks every non-read action, and a time limit stops runaway queries. The lab grades result correctness and whether the planner uses an index.
- **Dashboard.** A six-axis skill radar against the Staff bar of 88, lagging-axis diagnostics with one-click drills, a score trajectory, and a Digital Readiness Index.
- **14-day roadmap.** Built from your open board items and lagging axes. Checkbox progress is saved on the server.
- **Verified passport.** Issued only when you meet the Staff bar, which requires readiness ≥ 88, at least 3 answers evaluated, and at least 3 axes ≥ 88. The passport payload is hashed with SHA-256. Anyone can verify a hash at `GET /api/passport/{hash}`, and a tampered payload fails verification.

## Architecture

```
server.py               HTTP server, static files, security headers (stdlib http.server)
apexhire/
  api.py                route table: request -> (status, JSON)
  auth.py               accounts, PBKDF2, tokens, lockout
  profile.py            profile, tracks, six skill axes
  resume.py             text extraction (txt/md/docx/pdf), deterministic audit, board sync
  interview.py          question bank, zero-repeat selection, rubric scoring
  sql_lab.py            sandboxed SQLite challenges
  growth.py             roadmap, passport hashing and eligibility
  ai_gateway.py         optional Ollama / Gemini feedback rewriting
  db.py                 SQLite schema and connections
web/                    vanilla JS single-page app (no build step, no CDN scripts)
tests/                  pytest suite
```

## Security notes

- All user-supplied text is HTML-escaped before it reaches the page. The CSP allows scripts only from the same origin.
- Bearer tokens are stored in `localStorage`, so any XSS would expose them. Escaping is the main defence. For internet-facing deployment, switch to an `HttpOnly; Secure; SameSite=Strict` cookie and serve over TLS.
- The lockout counter is in memory and per process. Use a shared store if you run several workers.
- The server has no outbound network calls unless `AI_PROVIDER` is set.

## Known gaps

See `IMPLEMENTATION_PLAN.md`. In short: the 3D scenes are 2D canvas and SVG, not Three.js or WebGL. The editor is a plain textarea, not Monaco. There is no live code-execution sandbox, no GitHub "Codebase Defense" round, no four-round onsite loop, no voice I/O, and no cloud deployment files. The Ollama and Gemini paths are implemented and tested with mocks, but they have not been run against live models.
