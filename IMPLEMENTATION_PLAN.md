# Skill Up — Implementation Plan and Status

## Constraints of this build environment
- No package installs (pip/npm network is off), so FastAPI, Next.js, Postgres and Three.js cannot be installed or verified here.
- Therefore this build uses **Python standard library only** (http.server + sqlite3) for the backend and **vanilla JavaScript** for the frontend. Every line here runs and is tested in this session.
- Optional: `pypdf` enables PDF resume uploads. `pytest` runs the test suite.

## Phase status

| # | Phase | Status | Verified by |
|---|-------|--------|-------------|
| 1 | Project layout, obsidian glass theme, config | Done | Browser smoke test |
| 2 | Auth (register / login / logout, hashed passwords, expiring tokens, lockout) | Done | pytest `test_auth.py`, E2E |
| 3 | Profile save (per user, server-side validation) | Done | pytest `test_profile.py`, E2E |
| 4 | Round 1 Resume + JD auditor (.txt/.md/.docx/.pdf, score, mistakes, XYZ rewrites) | Done | pytest `test_resume.py`, E2E |
| 5 | Board sync (critical / improve / fixed) + Q&A ledger | Done | pytest `test_board.py`, E2E |
| 6 | Zero-repeat IT interviewer (8 tracks, adaptive difficulty, per-answer scoring) | Done | pytest `test_interview.py`, E2E |
| 7 | SQL lab (read-only sandbox, correctness + index check) | Done | pytest `test_sql_lab.py`, E2E |
| 8 | Dashboard: radar, lagging diagnostics, trajectory, drills | Done (2D canvas/SVG) | E2E |
| 9 | 14-day Gap-to-Offer roadmap with persisted checkboxes | Done | pytest `test_growth.py`, E2E |
| 10 | Verified Talent Passport (SHA-256, server-side eligibility, public verify) | Done | pytest `test_growth.py`, E2E |
| 11 | AI gateway (Ollama / Gemini, deterministic grading first) | Done, feedback text only | pytest with mocked provider; **not run against live providers** |

## Not built in this version (honest gaps)
- Three.js / WebGL 3D scenes (neural core, 3D system-design canvas, 3D constellation). The orb and radar are 2D canvas/SVG.
- Monaco editor (a monospace textarea is used).
- Live code execution sandbox for Python/Go/Java/C++ (needs container isolation; not safe to run in-process).
- GitHub repo "Codebase Defense" round, onsite 4-round loop, voice I/O, Game Film playback.
- Docker, Cloud Run, Terraform deployment.
- Global percentile (needs a cohort of real users).
