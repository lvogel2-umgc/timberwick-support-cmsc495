Authors: Jacob Wills-Brennan, Luke Vogel, Belqis Wahidi

# Contributing

## Setup

Follow [docs/install.md](docs/install.md), using `requirements-dev.txt`.

## Workflow

1. Create a branch from `main`: `feature/<short-name>`, `fix/<short-name>`, or `docs/<short-name>`.
2. Make the change with tests. Run the checks below before pushing.
3. Open a pull request using the checklist below. CI must be green.
4. A teammate other than the author reviews and approves. The author merges (squash merge).

Commit messages use the imperative mood and explain why when it is not obvious:
`Route manual hand-offs to the topic's queue`.

## Checks

```bash
ruff check .
ruff format .
pytest --cov=app             # must stay at or above 90%
python -m app.ai.evaluate    # for any change to app/ai/ or data/
```

## Ownership

Every source file starts with its author line. Reviews go to the owner of the area:

| Area | Owner | Role |
|---|---|---|
| Architecture and diagrams, database, migrations, tickets, metrics, CI/CD, Docker | Jacob Wills-Brennan | Lead Architect |
| API specifications and contracts, component interfaces, authentication, CRM adapter, web UI and chat | Luke Vogel | Interface Designer |
| AI integration, AI package, knowledge base, data sets, feedback | Belqis Wahidi | Integration Lead |

## Review checklist

**Every pull request**
- [ ] CI is green (lint, tests on 3.12 and 3.13, PostgreSQL, Docker)
- [ ] New behavior has tests, including the failure path
- [ ] Names and comments explain intent; no dead code or debug output
- [ ] Docs updated (`docs/api.md` for API changes, user manual for UI changes, CHANGELOG)

**Database changes**
- [ ] Includes an Alembic migration with a working downgrade
- [ ] `test_migrations_build_the_full_schema` passes (no drift between models and migrations)

**Security-sensitive changes** (`auth.py`, `security.py`, `crm.py`, `rate_limit.py`, `app/web/`)
- [ ] Identity comes only from the token; access checks cover every new route
- [ ] No new personal data leaves the CRM adapter or reaches logs or the AI
- [ ] UI text is set with `textContent`; no `innerHTML`, inline scripts, or inline styles

**AI and knowledge base changes** (`app/ai/`, `data/`)
- [ ] `python -m app.ai.evaluate` results are pasted in the pull request
- [ ] No evaluation question was copied into the knowledge base or calibration set
- [ ] Threshold changes are justified with the sweep in `docs/ai.md`

## Releases

See [docs/ci-cd.md](docs/ci-cd.md#cutting-a-release).
