Author: Jacob Wills-Brennan

# CI/CD Pipeline

All automation runs on GitHub Actions and is defined in `.github/workflows/`.

```mermaid
flowchart LR
    PR["Push or pull request"] --> L["lint<br/>ruff check + format"]
    PR --> T["test<br/>Python 3.12 + 3.13<br/>203 tests, 90% coverage gate<br/>AI evaluation report"]
    L --> P["postgres<br/>migrations up/down/up<br/>seed through real service<br/>500-request benchmark"]
    T --> D["docker<br/>build image<br/>smoke-test container"]
    P --> D
    D -- "main branch only" --> G[("GitHub Container Registry<br/>:latest, :sha-…")]
    Tag["Tag v1.0.0"] --> R["release<br/>tests → version check →<br/>publish :v1.0.0 → GitHub release"]
    R --> G
```

## CI (`ci.yml`)

Runs on every push to `main`, every pull request, and on demand.

| Job | Steps | Fails when |
|---|---|---|
| **lint** | `ruff check` (annotations appear inline on the pull request), `ruff format --check` | Any lint issue or unformatted file |
| **test** (matrix: Python 3.12, 3.13) | Install `requirements-dev.txt`, run all tests with coverage, write the AI evaluation and coverage tables to the job summary, upload JUnit and coverage XML | Any test fails, coverage below 90%, or an AI quality gate is missed |
| **postgres** | PostgreSQL 17 service; migrations up, fully down, and up again with a schema drift check; seed demo data and sample chats through the real chat service; start the server; run the load benchmark (500 requests, 16 clients) and publish results | Migration error or drift, seed failure, server does not become healthy, benchmark errors or p95 at or above 1 s |
| **docker** (needs test and postgres) | Build the image with layer caching; run it; check `/health`, the web UI, and the public help API; on `main`, push `ghcr.io/<repo>:latest` and `:sha-<commit>` | Build failure or smoke test failure |

Branch protection on `main` (repository Settings, Branches) should require all four jobs and
one approving review, so nothing reaches `main` without passing CI and code review.

### Evidence CI produces

- **Job summary** for each run: AI evaluation table (accuracy, wrong-answer rate, recall,
  calibration, latency, misses), coverage table per Python version, and the PostgreSQL
  benchmark table.
- **Artifacts**: `test-results-py3.12` and `test-results-py3.13` (JUnit XML and coverage
  XML), `benchmark-postgres` (JSON results and server log).
- **Status badge** at the top of the README.

## Release (`release.yml`)

Runs when a version tag such as `v1.0.0` is pushed:

1. Runs the full test suite with the coverage gate.
2. Checks that the tag matches `APP_VERSION` in `app/config.py`, so a tag can never publish
   mismatched code.
3. Builds and publishes `ghcr.io/<repo>:v1.0.0` and `:latest`.
4. Creates a GitHub release with notes taken from that version's section of `CHANGELOG.md`.

### Cutting a release

```bash
# 1. Update APP_VERSION in app/config.py and add a section to CHANGELOG.md, via a reviewed PR.
# 2. After it merges:
git checkout main && git pull
git tag -a v1.0.0 -m "Timberwick Support 1.0.0"
git push origin v1.0.0
```

## Deployment

The published image is deployable to any container platform; see
[install.md](install.md#3-deploying-the-docker-image) for the environment variables and steps.
A typical continuous-deployment setup points the platform (for example Azure Container Apps or
Render) at `ghcr.io/<repo>:latest` so each merge to `main` rolls out automatically after CI,
while production pins a version tag and is promoted by changing that tag.

Migrations run automatically when the new version starts (`AUTO_MIGRATE=true`). For zero-
downtime deployments with several replicas, set `AUTO_MIGRATE=false` and run
`alembic upgrade head` once as a release step before the new replicas start. Every migration
has a tested downgrade for rollback.

## Running the same checks locally

```bash
ruff check . && ruff format --check .
pytest --cov=app
python -m app.ai.evaluate
python scripts/benchmark.py
docker build -t timberwick-support . && docker run -p 8000:8000 timberwick-support
```
