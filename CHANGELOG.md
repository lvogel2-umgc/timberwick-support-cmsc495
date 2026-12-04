Authors: Jacob Wills-Brennan, Luke Vogel, Belqis Wahidi

# Changelog

All notable changes to this project. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-03

First production release.

### Added
- **Web UI** served at `/`: customer chat with conversation history, suggested questions,
  citations, confidence, answer ratings, "Talk to a person", live agent replies, and a help
  center; sign-in and self-service sign-up; agent console with ticket queues, transcripts,
  customer profile, claim / release / transfer / reply / resolve; knowledge base editor;
  insights dashboard. Responsive, light and dark themes, keyboard accessible.
- **Agent queues and priorities** (general, orders, returns, products, accounts). Agents see only
  their queues; support leads (admin role) see all. Hand-offs route to the topic's queue;
  account changes and frustrated customers get high priority.
- **Agent replies** in the customer's conversation, and a waiting-for-agent mode so messages
  sent while a ticket is open go to the agent instead of the AI.
- **Knowledge base management** in the database: drafts, edits that supersede approved
  articles, two-person approval, archiving, and a live AI index reload with no restart.
  Public help center endpoint.
- **Answer feedback** (helpful / not helpful) and an **insights** endpoint and dashboard.
- **CRM adapter** with permitted fields only; personal order status and rewards answers.
- **AI:** hybrid character and stemmed-word retrieval; Platt-scaled confidence calibration;
  intent classifier plus reviewed rules in `data/escalation_rules.json`; follow-up context;
  optional grounded Claude generation with citation validation, redaction, and fallback;
  15 new articles (31 total); held-out evaluation set and `python -m app.ai.evaluate`.
- **Auth:** rotating refresh tokens in an HttpOnly cookie with reuse detection, logout,
  registration, `/auth/me`, display names.
- **Rate limiting** for login, registration, and chat (429 with `Retry-After`).
- **Request de-duplication** with `client_request_id`.
- **AI timeout** with a safe fallback and ticket.
- **Security headers** and a strict Content Security Policy; access log without bodies.
- **Alembic migrations** with automatic in-place upgrade of Alpha databases; PostgreSQL support.
- **Docker image**, `docker-compose.yml` (app + PostgreSQL), GitHub Actions CI with Python
  3.12/3.13 matrix, PostgreSQL job, load benchmark, Docker build and GHCR publishing, and a tag-
  based release workflow.
- One-click local start: `easystart.bat` (Windows) and `easystart.command` (macOS) set up the
  environment, demo data, and server, then open the browser.
- `scripts/benchmark.py`, and documentation: install guide, user manual, AI design and
  evaluation, quality report, CI/CD guide, contributing guide.

### Changed
- Confidence is now a calibrated probability; the default threshold is **0.60** (was a raw
  score threshold of 0.30). Held-out wrong-answer rate fell from 10% to 3%.
- AI code moved into the `app/ai/` package.
- `/health` reports version, database status, AI mode, and article count, and returns 503 when
  the database is down.
- Ticket references shown to customers are short 8-character IDs.
- Production refuses to start with a default or short `SECRET_KEY`, default demo passwords, or
  non-secure cookies.
- Dependencies split into `requirements.txt` (runtime) and `requirements-dev.txt`.

### Fixed
- Concurrent chat load on SQLite: write-ahead logging and a busy timeout cut p95 latency from
  756 ms to 170 ms.
- Zero-valued rate limits are rejected at startup instead of blocking every request.

## [0.1.0-alpha] - 2026-11-17

Alpha release: API-only core flow (login, chat with the AI, escalation to tickets, agent ticket
updates), 16 articles, TF-IDF retrieval, 59 tests, CI with lint, format, coverage, and an AI
quality check.
