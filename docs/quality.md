Authors: Jacob Wills-Brennan, Luke Vogel, Belqis Wahidi

# Quality Report (Release 1.0)

How we know release 1.0 works: automated tests and coverage, static analysis, AI quality,
performance benchmarks, security checks, and code review. Every number here is produced by a
command in this repository and re-checked by CI on every push.

## Summary

| Area | Measure | Result | Gate |
|---|---|---|---|
| Tests | Automated tests | **204** (203 run locally, 1 PostgreSQL-only in CI) | All must pass |
| Coverage | Branch coverage of `app/` | **96%** | 90% minimum (CI fails below) |
| Static analysis | ruff lint (pycodestyle, pyflakes, isort, bugbear) | **0 issues** | 0 |
| Formatting | ruff format | **100% formatted** | Required |
| AI quality | Held-out answer accuracy / wrong answers / escalation recall | **83% / 3% / 100%** | 80% / 10% / 90% |
| AI calibration | Expected calibration error | **0.050** | 0.10 |
| Performance | Chat p95, 8 concurrent clients, SQLite | **170 ms**, 0 errors | p95 under 1 s |
| Migrations | Schema drift after upgrade (SQLite and PostgreSQL) | **None** | None |

## Tests

```bash
pytest --cov=app
```

| File | Tests | What it covers | Owner |
|---|---|---|---|
| `test_ai.py` | 44 | Retriever, orchestrator decisions, CRM answers, routing, priorities, reload | Belqis |
| `test_ai_components.py` | 30 | Intents, calibration, redaction, extractive and Claude generators (fake client) | Belqis |
| `test_ai_quality.py` | 11 | Held-out evaluation gates, leakage check, evaluation CLI | Belqis |
| `test_auth.py` | 28 | Login, registration, refresh rotation and reuse detection, logout, roles, rate limits | Luke |
| `test_chat_flow.py` | 26 | End-to-end customer and agent flow, context, de-duplication, AI failure and timeout, feedback | All |
| `test_tickets.py` | 19 | Queues, priorities, claim, release, transfer, reply, resolve, CRM profile | Jacob |
| `test_articles.py` | 11 | Drafts, two-person approval, superseding edits, archive, live AI reload, help center | Belqis |
| `test_metrics.py` | 3 | Dashboard metrics | Jacob |
| `test_platform.py` | 32 | Configuration, security headers, error format, web UI, migrations (SQLite, Alpha upgrade, rollback, PostgreSQL), seed, CRM | Jacob, Luke |

Test design:

- Every test gets a **fresh app with an in-memory database** and fixed settings
  (`tests/helpers.py: make_settings`), so tests are independent of each other and of any
  developer's `.env`. The full suite runs in under a minute.
- API tests go through real HTTP requests (FastAPI `TestClient`), including authentication.
- The end-to-end test (`test_full_customer_and_agent_flow`) walks the whole product: customer
  question with citation, hand-off, waiting-for-agent mode, agent reply, customer sees the
  reply, resolution, and the assistant taking over again.
- External services are replaced at their boundary: the Claude client with a fake that returns
  canned responses or raises errors, so every fallback path is tested without a network.
- Failure paths are tested on purpose: AI exceptions, AI timeouts, database outage on
  `/health`, unexpected server errors, rate limits, invalid input, race-safe retries.

### Coverage by module

| Module | Branch coverage |
|---|---|
| `ai/calibration.py`, `ai/intents.py`, `ai/privacy.py`, `ai/retriever.py`, `crm.py`, `feedback.py`, `metrics.py`, `models.py`, `rate_limit.py`, `security.py` | 100% |
| `articles.py`, `config.py`, `errors.py`, `seed.py`, `main.py`, `presenters.py` | 97-98% |
| `ai/orchestrator.py`, `ai/generator.py`, `auth.py`, `schemas.py` | 95-96% |
| `ai/evaluate.py`, `conversations.py`, `database.py`, `tickets.py` | 91-94% |
| **Total** | **96%** |

Uncovered lines are mostly defensive branches (for example, the real `anthropic` client
construction, which tests replace with a fake, and a database race that needs two concurrent
transactions to trigger).

## AI quality

See [ai.md](ai.md) for the method. CI runs the evaluation gates as tests and writes the full
report to the job summary on every run.

## Performance benchmarks

```bash
python scripts/benchmark.py                                  # 300 requests, 8 clients
python scripts/benchmark.py --requests 500 --concurrency 16
python scripts/benchmark.py --url http://localhost:8000      # a running server
```

The benchmark starts the real app with uvicorn on a temporary database and sends concurrent
chat requests over HTTP: authentication, intent detection, retrieval, calibration, CRM lookups,
database writes, and ticket creation for questions that escalate (10% of the mix). Latency is
the server's own processing time from the `Server-Timing` header.

**Results** (Windows 11 laptop, Python 3.13, SQLite in WAL mode, extractive mode):

| Concurrent clients | Requests | p50 | p95 | p99 | Throughput | Errors |
|---|---|---|---|---|---|---|
| 1 | 200 | 4.6 ms | 5.2 ms | 5.7 ms | 185 req/s | 0 |
| 8 | 300 | 9.2 ms | 170 ms | 876 ms | 151 req/s | 0 |
| 16 | 500 | 11.3 ms | 337 ms | 2,516 ms | 137 req/s | 0 |

**Findings:**

- A single chat request takes about 5 ms end to end. The AI step alone is about 1.5 ms.
- The first concurrent run (8 clients) had p95 of 756 ms and 57 req/s. The cause was SQLite
  write locking: by default, a writer blocks readers. Turning on write-ahead logging with a
  busy timeout (`app/database.py`) brought p95 to **170 ms** and throughput to **151 req/s**
  (2.6x) with no code changes elsewhere.
- Throughput does not rise past one client because SQLite allows one writer at a time, and
  every chat request writes. The growing p99 at 16 clients is requests waiting their turn.
  This is the expected SQLite limit and why production uses PostgreSQL. CI runs the same
  500-request, 16-client benchmark against PostgreSQL and publishes the results in the job
  summary and as an artifact.
- No request failed in any run, and the test plan target (p95 under 1 second) is met.
- With `AI_REPLY_MODE=claude`, answered questions add one Claude API round trip (typically
  around a second). The AI worker pool and `LLM_TIMEOUT_SECONDS` keep a slow model from
  blocking other requests.

## Static analysis and style

```bash
ruff check .            # pycodestyle, pyflakes, isort, flake8-bugbear
ruff format --check .
```

Both run in CI with the ruff version pinned, so formatting never changes between machines.
Line length is 100.

## Security checks

| Check | How it is verified |
|---|---|
| No stored passwords or reversible tokens | Unit tests on hashing; refresh tokens stored as SHA-256 |
| Refresh token reuse ends all sessions | `test_reused_refresh_token_revokes_every_session` |
| Access control on every resource | Tests for other customers' conversations, wrong roles, agent queues, article approval rules |
| No HTML injection in the UI | `test_web_ui_never_uses_inner_html` scans every script; strict CSP asserted on every response |
| No secrets in production defaults | `test_production_requires_safe_settings` |
| No internal details in errors | `test_unexpected_errors_hide_details` |
| Personal data kept from the AI | Redaction tests; CRM permitted-field test; prompt test |
| Brute-force protection | Login and chat rate-limit tests |

## Code review

Every change goes through a pull request reviewed by a teammate other than the author, with
CI green before merge. The review checklist is in [CONTRIBUTING.md](../CONTRIBUTING.md). Review
responsibilities follow ownership: AI changes are reviewed against the evaluation report,
database changes must include a migration and pass the drift test, and security-sensitive
changes (`auth.py`, `security.py`, `crm.py`) need a second look at the threat table in
[architecture.md](architecture.md).

Issues found and fixed during 1.0 testing and review include:

| Found by | Issue | Fix |
|---|---|---|
| Benchmark | p95 756 ms under concurrent load | SQLite WAL mode and busy timeout (p95 170 ms) |
| Browser testing | "Return boots I already wore" matched the boot-sizing article (77% confidence) | Added worn-item example questions to the return policy; now 88% on the right article |
| Browser testing | Manual hand-offs always went to the General queue | Hand-offs are routed to the queue of the topic being discussed |
| Browser testing | Full 36-character ticket IDs in customer replies | Short 8-character ticket references |
| Browser testing | "Talk to a person" still offered while already waiting for an agent | Hidden while a ticket is open or assigned |
| Test writing | A `0/minute` rate limit was accepted and would block every request | Rejected at startup |
| Evaluation | Raw threshold 0.30 answered "Do you sell kayaks?" | Calibrated confidence with a measured 0.60 threshold |
