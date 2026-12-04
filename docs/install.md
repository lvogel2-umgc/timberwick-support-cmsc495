Author: Jacob Wills-Brennan

# Installation and Deployment Guide

Timberwick Support is one Python web application that serves both the API and the web UI.
It runs three ways:

| Option | Database | Best for |
|---|---|---|
| [Local Python](#1-local-python) | SQLite file | Development and demos |
| [Docker Compose](#2-docker-compose) | PostgreSQL | A production-like stack on one machine |
| [Docker image](#3-deploying-the-docker-image) | PostgreSQL | Cloud deployment |

## Requirements

- Python 3.12 or 3.13 (local option)
- Docker 24+ with Compose v2 (Docker options)
- About 300 MB of disk space for dependencies
- No GPU, no API key, and no internet connection are needed at runtime in the default
  `extractive` AI mode

## 1. Local Python

### One-click start

Double-click **`easystart.bat`** (Windows) or **`easystart.command`** (macOS; on Linux run
`bash easystart.command`). Both find Python 3.12 or newer and run `scripts/easystart.py`, which
does every step below and skips the ones already done:

1. Creates the `.venv` virtual environment.
2. Installs `requirements.txt` (again only when that file changes).
3. Creates `.env` from `.env.example` with a newly generated `SECRET_KEY`.
4. Creates or upgrades the database, creates the demo accounts, and adds sample
   conversations if there are none yet.
5. Starts the server, waits for `/health`, and opens http://localhost:8000.

A first start takes about a minute on a typical connection; later starts take about five
seconds. Options: `--port 8080`, `--reset` (delete the local database first), `--no-browser`.
If the app is already running, the launcher just opens the browser. If another program has
the port, the next free port is used and printed.

On macOS, a downloaded `.command` file may be blocked the first time: right-click it and
choose **Open**, or allow it under **System Settings > Privacy & Security**.

To set up by hand instead (for development, with the test and lint tools), follow the steps
below.

### Install

**Windows (PowerShell)**
```powershell
git clone https://github.com/lvogel2-umgc/timberwick-support-cmsc495.git
cd timberwick-support-cmsc495
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
```

**macOS / Linux**
```bash
git clone https://github.com/lvogel2-umgc/timberwick-support-cmsc495.git
cd timberwick-support-cmsc495
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

`requirements.txt` has only what the app needs to run; `requirements-dev.txt` adds the test
and lint tools.

### Create demo data

```bash
python -m app.seed --sample-data
```

This creates (or upgrades) the database, imports the 31 approved help articles, creates the
four demo accounts, and sends eight sample conversations through the real AI so the agent
console and dashboard have data. Running it again is safe: existing accounts are kept.
Leave off `--sample-data` for accounts only.

### Run

```bash
uvicorn app.main:create_app --factory --reload
```

Open http://localhost:8000. Press **Ctrl+C** to stop. `--reload` restarts the server when code
changes; leave it off outside development.

## 2. Docker Compose

```bash
docker compose up --build
```

This starts PostgreSQL 17 and the app, applies migrations, creates the demo accounts and
sample conversations on first start, and serves the app at http://localhost:8000. Data is kept
in the `pgdata` volume. To start over:

```bash
docker compose down -v
```

Optional variables, read from your shell or a `.env` file next to `docker-compose.yml`:
`POSTGRES_PASSWORD`, `SECRET_KEY`, `AI_REPLY_MODE`, `ANTHROPIC_API_KEY`.

## 3. Deploying the Docker image

Every push to `main` publishes an image to GitHub Container Registry, and every version tag
publishes a matching image tag (see [ci-cd.md](ci-cd.md)):

```bash
docker pull ghcr.io/lvogel2-umgc/timberwick-support-cmsc495:v1.0.0
```

The image runs as an unprivileged user, listens on port 8000, applies database migrations on
startup, and has a health check on `/health`. Any container platform works (Azure Container
Apps, AWS App Runner or ECS, Google Cloud Run, Render, Fly.io). The steps are the same:

1. Create a PostgreSQL database (version 14 or newer).
2. Set the environment variables below. In production all of the "Required" ones must be set,
   or the app refuses to start.
3. Run the image with port 8000 exposed behind HTTPS. Point the platform's health check at
   `GET /health` (returns 503 if the database is unreachable).
4. Create staff accounts. To load the demo accounts with your own passwords, run once:
   `docker run --rm --env-file prod.env ghcr.io/...:v1.0.0 python -m app.seed`

```bash
docker run -d -p 8000:8000 \
  -e APP_ENV=production \
  -e SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')" \
  -e DATABASE_URL="postgresql+psycopg://user:password@db-host:5432/timberwick" \
  -e COOKIE_SECURE=true \
  -e DEMO_CUSTOMER_PASSWORD=... -e DEMO_AGENT_PASSWORD=... -e DEMO_LEAD_PASSWORD=... \
  ghcr.io/lvogel2-umgc/timberwick-support-cmsc495:v1.0.0
```

### Scaling

The app is stateless apart from the database, with one exception: rate-limit counters are
kept in memory per process. Running several replicas works, but each replica enforces its own
limit. See [TECH_DEBT.md](../TECH_DEBT.md) for the plan to move counters to a shared store.

## Configuration reference

All settings are environment variables (or lines in `.env`). Every setting has a development
default; production checks are listed in the last column.

| Variable | Default | Purpose | Production |
|---|---|---|---|
| `APP_ENV` | `development` | `development`, `test`, or `production` | Set to `production` |
| `SECRET_KEY` | development key | Signs access tokens | Required, 32+ characters |
| `DATABASE_URL` | `sqlite:///support.db` | SQLAlchemy URL (`postgresql+psycopg://...` for PostgreSQL) | PostgreSQL recommended |
| `AUTO_MIGRATE` | `true` | Apply migrations at startup | |
| `TOKEN_MINUTES` | `30` | Access token lifetime | |
| `REFRESH_TOKEN_DAYS` | `7` | Refresh token lifetime | |
| `COOKIE_SECURE` | `false` | Send the refresh cookie over HTTPS only | Required `true` |
| `CONFIDENCE_THRESHOLD` | `0.60` | Calibrated confidence below which the AI hands off | |
| `AI_REPLY_MODE` | `extractive` | `extractive` or `claude` | |
| `ANTHROPIC_API_KEY` | (none) | Needed only for `claude` mode | |
| `ANTHROPIC_MODEL` | `claude-opus-5-5` | Model used in `claude` mode | |
| `LLM_TIMEOUT_SECONDS` | `15` | Claude call timeout (then falls back to the article text) | |
| `AI_TIMEOUT_SECONDS` | `25` | Whole AI step timeout (then escalates to an agent) | |
| `LOGIN_RATE_LIMIT` | `10/minute` | Per IP address | |
| `REGISTER_RATE_LIMIT` | `5/hour` | Per IP address | |
| `CHAT_RATE_LIMIT` | `30/minute` | Per customer | |
| `DEMO_CUSTOMER_PASSWORD`, `DEMO_AGENT_PASSWORD`, `DEMO_LEAD_PASSWORD` | demo values | Passwords used by `python -m app.seed` | Must not be the defaults |
| `KNOWLEDGE_BASE_PATH`, `CALIBRATION_SET_PATH`, `INTENT_EXAMPLES_PATH`, `ESCALATION_RULES_PATH`, `CRM_DATA_PATH` | files in `data/` | Data file locations | |

### Turning on Claude replies

The default `extractive` mode replies with the approved article text and needs no network
access. To have Claude write short, natural answers grounded in the same approved articles:

```
AI_REPLY_MODE=claude
ANTHROPIC_API_KEY=your-key
```

Each answered question then makes one Claude API call (billed to the key's account). Customer
text is redacted for card numbers, emails, phone numbers, and SSNs before it is sent. If the
call fails, times out, refuses, or cites an article it was not given, the customer gets the
extractive answer instead, so an outage never reaches the customer. See [ai.md](ai.md).

## Database migrations

Migrations live in `migrations/versions/` and run automatically at startup. To run them by
hand (for example with `AUTO_MIGRATE=false` in production):

```bash
alembic upgrade head          # apply all migrations
alembic downgrade -1          # roll back the last migration
alembic history               # list migrations
```

**Upgrading from the Alpha:** an Alpha `support.db` has tables but no migration history. On
first start, 1.0 detects this, records it as the Alpha schema, and upgrades it in place.
Existing users, conversations, and tickets are kept. Then run `python -m app.seed` to give the
Alpha demo accounts names and agent queues.

## Troubleshooting

| Problem | Fix |
|---|---|
| `invalid_credentials` with a demo account | Run `python -m app.seed`. If you changed demo passwords in `.env`, use those. |
| `ConfigurationError` at startup | Read the message: production mode refuses unsafe settings. Fix the variable it names. |
| Port 8000 already in use | `uvicorn app.main:create_app --factory --port 8001` |
| "Your session ended" right after signing in | The browser blocked the refresh cookie. Use `http://localhost:8000`, not a different host name, or set `COOKIE_SECURE=false` when not using HTTPS. |
| `psycopg` errors | Check `DATABASE_URL` uses the `postgresql+psycopg://` prefix and the database is reachable. |
| Start completely fresh (local) | Stop the server, delete `support.db`, run `python -m app.seed --sample-data`. |
