Authors: Jacob Wills-Brennan, Luke Vogel, Belqis Wahidi

# Timberwick Support

[![CI](https://github.com/lvogel2-umgc/timberwick-support-cmsc495/actions/workflows/ci.yml/badge.svg)](https://github.com/lvogel2-umgc/timberwick-support-cmsc495/actions/workflows/ci.yml)

AI-assisted customer support for Timberwick Outfitters, a fictional outdoor and camping gear
retailer. Customers chat with an assistant that answers only from approved help articles and
from their own order and rewards records. When the assistant is not confident, or the customer
asks for a person, the conversation becomes a ticket in the right agent queue, and a support
agent replies in the same chat.

**Release 1.0.0** (CMSC 495 Team 3 final project). See [CHANGELOG.md](CHANGELOG.md).

> **Project history:** This project began as SkillPath AI, a workforce training recommender,
> and moved to this customer service platform starting with our Unit 3 design specification.

## Features

**Customers**
- Web chat with conversation history, suggested questions, and a help center
- Answers cite the approved article they came from, with a calibrated confidence score
- Personal answers about order status and Trailhead Rewards points, from the CRM
- "Talk to a person" at any time; agent replies appear live in the same chat
- Rate any answer as helpful or not helpful; sign up for a new account

**Support agents and leads**
- Ticket queues (general, orders, returns, products, accounts) with priorities
- Full conversation transcript plus the customer's orders and rewards on one screen
- Claim, release, transfer, reply, and resolve tickets
- Knowledge base editor with a two-person approval rule; approved changes reach the
  assistant immediately, with no restart
- Insights dashboard: automation rate, escalation reasons, helpful rate, latency, workload

**AI**
- Hybrid retrieval (character n-gram and stemmed word TF-IDF) over 31 approved articles
- Platt-scaled confidence calibration: 0.60 means about a 60% chance the cited article is right
- Rules plus an intent classifier for handoffs, account changes, and small talk
- Optional grounded generation with Claude (`AI_REPLY_MODE=claude`), with citation checks,
  personal-data redaction, and automatic fallback to the approved article text
- Held-out evaluation gate in CI: 83% answer accuracy, 3% wrong-article rate, 100% escalation
  recall ([docs/ai.md](docs/ai.md))

**Platform**
- FastAPI, SQLAlchemy 2, Alembic migrations, SQLite or PostgreSQL
- Short-lived JWT access tokens with rotating refresh tokens in an HttpOnly cookie
- Rate limiting, request de-duplication, AI timeouts, strict Content Security Policy
- 203 automated tests, 96% branch coverage, Docker image, GitHub Actions CI/CD

## Quick start

Requires Python 3.12 or newer ([python.org/downloads](https://www.python.org/downloads/); on
Windows, tick "Add python.exe to PATH" in the installer).

### Easiest: double-click

Download or clone the repository, then double-click:

| Windows | macOS |
|---|---|
| **`easystart.bat`** | **`easystart.command`** |

The first start installs everything into a private `.venv` folder and takes a minute or two;
later starts take a few seconds. The site opens at **http://localhost:8000** with demo accounts
and sample conversations loaded. Keep the window open while you use the site; close it (or
press Ctrl+C) to stop. If port 8000 is busy, the next free port is used and shown. To wipe the
demo data and start fresh, run `easystart.bat --reset` (or `./easystart.command --reset`).

If macOS says the file can't be opened, right-click it and choose **Open**, or allow it in
**System Settings > Privacy & Security**. You can also run `bash easystart.command` in
Terminal (this works on Linux too).

### Manual setup

Full instructions, including Docker and PostgreSQL, are in [docs/install.md](docs/install.md).

**Windows (PowerShell)**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
python -m app.seed --sample-data
uvicorn app.main:create_app --factory --reload
```

**macOS / Linux**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
python -m app.seed --sample-data
uvicorn app.main:create_app --factory --reload
```

Open **http://localhost:8000** and pick a demo account on the sign-in page:

| Role | Email | Password | Lands in |
|---|---|---|---|
| Customer (orders and rewards in the demo CRM) | `customer@timberwickexample.com` | `customer-demo-pass` | Chat |
| Customer (backordered order, no rewards) | `sam@timberwickexample.com` | `customer-demo-pass` | Chat |
| Support agent | `agent@timberwickexample.com` | `agent-demo-pass` | Agent console |
| Support lead (admin) | `lead@timberwickexample.com` | `lead-demo-pass` | Agent console |

Interactive API documentation is at **http://localhost:8000/docs**.

Or run the production-like stack (app plus PostgreSQL) with Docker:

```bash
docker compose up --build
```

## Try it

1. Sign in as the **customer** and ask "When will TW-10482 arrive?" (answered from the CRM),
   then "How long do refunds take?" (answered from an approved article, with a citation).
2. Ask "Do you sell kayaks?". No approved article covers it, so it becomes a ticket.
3. Sign out, sign in as the **agent**, open the ticket, and reply. Sign back in as the
   customer: the reply is in the chat.
4. As the agent, open **Knowledge base**, create a "Kayak rentals" article. Sign in as the
   **lead** and approve it. Ask the kayak question again: the assistant now answers it.

The [user manual](docs/user-manual.md) walks through every screen.

## Run the checks

```bash
ruff check .
ruff format --check .
pytest --cov=app                  # 90% minimum, enforced
python -m app.ai.evaluate         # AI quality on the held-out set
python scripts/benchmark.py       # latency and throughput under concurrent load
```

## Documentation

| Document | Contents |
|---|---|
| [docs/install.md](docs/install.md) | Installation, configuration, Docker, PostgreSQL, deployment |
| [docs/user-manual.md](docs/user-manual.md) | How customers, agents, and leads use the app |
| [docs/api.md](docs/api.md) | REST API reference |
| [docs/architecture.md](docs/architecture.md) | Modules, request flow, data model, security design |
| [docs/ai.md](docs/ai.md) | Retrieval, calibration, intents, generation, and evaluation results |
| [docs/quality.md](docs/quality.md) | Test coverage, benchmarks, code review, and quality metrics |
| [docs/ci-cd.md](docs/ci-cd.md) | CI/CD pipeline, releases, and deployment |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Branching, commits, code review checklist |
| [CHANGELOG.md](CHANGELOG.md) | Release history |
| [TECH_DEBT.md](TECH_DEBT.md) | What the Alpha deferred, what 1.0 fixed, and what remains |

## Project layout

| Path | Purpose | Owner |
|---|---|---|
| `app/main.py` | Creates the app and wires every module together | Jacob, Luke |
| `app/auth.py`, `app/rate_limit.py`, `app/security.py` | Login, tokens, roles, rate limits, security headers | Luke |
| `app/schemas.py`, `app/errors.py` | API contracts and the shared error format | Luke |
| `app/crm.py` | Read-only CRM adapter with permitted fields only | Luke |
| `app/conversations.py` | Chat endpoints; connects the AI, CRM, and tickets | Jacob, Belqis |
| `app/tickets.py`, `app/metrics.py`, `app/presenters.py` | Agent queues, tickets, dashboard metrics | Jacob |
| `app/models.py`, `app/database.py`, `migrations/` | Data model, connections, Alembic migrations | Jacob |
| `app/config.py`, `app/seed.py` | Settings and demo data | Jacob |
| `app/ai/` | Retrieval, calibration, intents, generation, privacy, evaluation | Belqis |
| `app/articles.py`, `app/feedback.py` | Knowledge base management and answer feedback | Belqis |
| `app/web/` | Web UI (vanilla JavaScript modules, no build step) | Luke, Jacob, Belqis |
| `data/` | Knowledge base, calibration and evaluation sets, rules, demo CRM | Belqis, Luke |
| `tests/` | 203 tests across unit, API, end-to-end, migration, and AI quality | All |
| `scripts/benchmark.py` | Load benchmark | Jacob |
| `Dockerfile`, `docker-compose.yml`, `.github/workflows/` | Container and CI/CD | Jacob |

## Team

| Member | Role | Responsibilities | Contributions to 1.0 |
|---|---|---|---|
| Jacob Wills-Brennan | **Lead Architect** | Creating and coordinating system diagrams and defining the overall architecture | Modular monolith design and architecture diagrams, data model and migrations, ticket queues and routing, metrics, CI/CD pipeline and Docker image, performance benchmarks |
| Luke Vogel | **Interface Designer** | Defining API specifications, component interfaces, and communication between system components | REST API specification and documentation, request, response, and error formats, authentication and token flow, CRM adapter interface, web UI and chat, user manual |
| Belqis Wahidi | **Integration Lead** | Planning AI feature integration and ensuring compatibility between the AI engine and the application | AI pipeline integration (intent detection, retrieval, calibration, reply generation), knowledge base and evaluation data, AI quality gates in CI, live reload of approved articles, answer feedback |
