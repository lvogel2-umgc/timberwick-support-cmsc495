Authors: Jacob Wills-Brennan, Luke Vogel, Belqis Wahidi

# Technical Debt Register

Shortcuts we take on purpose, what each one costs if left alone, and how we plan to fix it.

## Resolved in 1.0

Every item from the Alpha register was addressed:

| # | Alpha shortcut | How 1.0 resolved it | Owner |
|---|---|---|---|
| 1 | Confidence was raw TF-IDF similarity; threshold lowered to 0.30 | Platt-scaled calibration on a 123-question calibration set; measured threshold sweep; 0.60 shipped; wrong answers 10% → 3% ([docs/ai.md](docs/ai.md)) | Belqis Wahidi |
| 2 | Hardcoded escalation keyword lists | Reviewed rules in `data/escalation_rules.json` plus an intent classifier | Belqis Wahidi |
| 3 | Default secret key and demo passwords | Production refuses to start with them | Luke Vogel |
| 4 | No rate limiting or refresh tokens | Per-IP and per-user rate limits; rotating refresh tokens with reuse detection | Luke Vogel |
| 5 | No request de-duplication | `client_request_id` with a unique constraint and race handling | Luke Vogel |
| 6 | SQLite with tables created at startup | Alembic migrations, PostgreSQL support tested in CI, Alpha databases upgraded in place | Jacob Wills-Brennan |
| 7 | All agents saw all tickets | Ticket queues, agent queue permissions, admin role | Jacob Wills-Brennan |
| 8 | Synchronous AI call with no timeout | AI runs on a bounded worker pool with a timeout and a safe fallback | Jacob Wills-Brennan |
| 9 | Knowledge base was a JSON file loaded at startup | Articles in the database with drafts, two-person approval, and live reload | Belqis Wahidi |

## Open in 1.0

Ordered by risk.

| # | Shortcut | Impact if not fixed | Mitigation plan | Owner |
|---|---|---|---|---|
| 1 | **Rate-limit counters are in process memory.** | With several replicas, each enforces its own limit, so the effective limit multiplies; counters reset on restart. | Move counters to Redis (or the database) behind the existing `RateLimiter` interface; add a test with two app instances sharing a store. | Luke Vogel |
| 2 | **Live agent replies use polling** (every 4 s customer side, 5 s agent side). | Up to 4 s of delay, and steady background requests per open chat. | Server-sent events for conversation updates, keeping polling as a fallback for proxies that buffer streams. | Luke Vogel |
| 3 | **The demo CRM is a JSON file.** | Real customers have no order or rewards data until a real CRM adapter exists. | Implement `CRMAdapter` for the production CRM's read API with a short cache and a timeout; the rest of the app does not change. | Luke Vogel |
| 4 | **Lexical retrieval only.** | Questions that share no words with any article or example question are handed off even when an article covers them; this gets worse as the knowledge base grows. | Add an embedding signal to the hybrid score and a calibration feature for it; re-run the threshold sweep. | Belqis Wahidi |
| 5 | **Small evaluation set (56 questions).** | Each answerable question is worth about 3 percentage points, so small regressions or gains are hard to see. | Grow the set from real hand-off transcripts (with personal data removed), keeping the leakage test. | Belqis Wahidi |
| 6 | **Claude mode answer quality is not measured.** | Generated answers are validated per response, but their overall quality on the evaluation set is unknown. | Add an opt-in evaluation run in Claude mode (it costs API credits) with a grading rubric; run it before enabling Claude in production. | Belqis Wahidi |
| 7 | **No account administration UI.** | Staff accounts and queues are created with the seed script or SQL. | Admin screens for users and queue membership, with an audit log. | Jacob Wills-Brennan |
| 8 | **Customer reply notifications** only appear when the chat is open. | A customer who leaves the page does not know an agent replied. | Email notifications on agent reply, with an unsubscribe link. | Jacob Wills-Brennan |
| 9 | **The calibration set must be kept in step with the knowledge base.** | New topics without calibration examples may be under- or over-confident. | When an article is approved, prompt the author for two calibration questions; track calibration error on the dashboard. | Belqis Wahidi |
