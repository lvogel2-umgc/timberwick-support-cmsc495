Author: Jacob Wills-Brennan

# Architecture

Timberwick Support 1.0 is a **modular monolith**: one FastAPI application, split into modules
with clear responsibilities, that serves both the REST API and the web UI. Modules talk
through typed service classes and dataclasses, never by reaching into each other's tables, so
any module (the CRM adapter, the reply generator, the database) can be replaced without
rewriting the others. One deployable unit keeps operations simple for a team of three, and
the module boundaries are where the system would split if it ever needed to.

## System context

```mermaid
flowchart LR
    Customer(["Customer<br/>browser"])
    Agent(["Agent / lead<br/>browser"])
    App["Timberwick Support<br/>FastAPI app + web UI"]
    DB[("PostgreSQL<br/>(SQLite in development)")]
    CRM[["CRM<br/>(demo adapter: data/crm_demo.json)"]]
    Claude[["Claude API<br/>(optional)"]]

    Customer -- "HTTPS: web UI + JSON API" --> App
    Agent -- "HTTPS" --> App
    App -- "SQLAlchemy" --> DB
    App -- "read-only, permitted fields" --> CRM
    App -. "redacted question + approved articles" .-> Claude
```

## Modules

```mermaid
flowchart TB
    subgraph Web["Presentation (app/web)"]
        UI["Customer chat · Agent console<br/>vanilla JS modules"]
    end

    subgraph API["FastAPI application (app/main.py)"]
        Sec["security.py<br/>headers · CSP · access log"]
        Err["errors.py<br/>error format · request IDs"]
        Auth["auth.py · rate_limit.py<br/>JWT · refresh tokens · roles"]
        Conv["conversations.py<br/>ConversationService"]
        Tick["tickets.py<br/>EscalationService"]
        KB["articles.py<br/>KnowledgeBaseService"]
        Fb["feedback.py"]
        Met["metrics.py"]
        CRMA["crm.py<br/>CRMAdapter"]
    end

    subgraph AI["AI layer (app/ai) · no database access"]
        Orch["AIOrchestrator"]
        Int["IntentDetector<br/>rules + classifier"]
        Ret["KnowledgeRetriever<br/>hybrid TF-IDF"]
        Cal["ConfidenceCalibrator<br/>Platt scaling"]
        Gen["ExtractiveGenerator /<br/>ClaudeGenerator"]
        Priv["privacy.redact"]
    end

    DB[("Database<br/>Alembic migrations")]

    UI --> Sec --> Auth
    UI --> Conv & Tick & KB & Fb & Met
    Conv --> Orch
    Conv --> Tick
    Conv --> CRMA
    Tick --> CRMA
    KB -- "reload(approved articles)" --> Orch
    Orch --> Int & Ret & Cal & Gen
    Gen --> Priv
    Conv & Tick & KB & Fb & Met & Auth --> DB
```

| Module | Responsibility | Owner |
|---|---|---|
| `main.py` | Builds the app from settings: database, AI, CRM, routers, static files | Jacob, Luke |
| `config.py` | Typed settings from environment variables; refuses unsafe production settings | Jacob |
| `database.py`, `models.py`, `migrations/` | Engine and sessions, ORM models, Alembic migrations, Alpha upgrade | Jacob |
| `auth.py`, `rate_limit.py` | Passwords (scrypt), access tokens, rotating refresh tokens, roles, rate limits | Luke |
| `security.py`, `errors.py`, `schemas.py` | Security headers and CSP, one error format, request and response contracts | Luke |
| `conversations.py` | Customer chat: de-duplication, context, AI call with timeout, hand-off, waiting-for-agent | Jacob, Belqis |
| `tickets.py`, `presenters.py` | Queues, priorities, assignment, transfer, agent replies, resolution | Jacob |
| `articles.py` | Knowledge base drafts, two-person approval, archive, live AI reload, help center | Belqis |
| `feedback.py`, `metrics.py` | Answer ratings; dashboard metrics | Belqis, Jacob |
| `crm.py` | Read-only CRM adapter returning permitted fields only | Luke |
| `ai/` | Intents, retrieval, calibration, generation, redaction, offline evaluation | Belqis |
| `web/` | Single-page app: shell and API client, chat, ticket console, KB editor, insights | Luke, Jacob, Belqis |

## Request flow: one customer message

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser
    participant C as ConversationService
    participant T as EscalationService
    participant R as CRMAdapter
    participant O as AIOrchestrator
    participant D as Database

    B->>C: POST /chat/messages {message, client_request_id}
    C->>D: same client_request_id seen? → return the stored reply
    C->>D: save customer message
    alt conversation already has an open ticket
        C->>D: save "added to your ticket" (generated_by=handoff)
    else
        C->>R: get_profile(email) → permitted fields only
        C->>O: respond(message, redacted context, profile) [worker thread, timeout]
        O->>O: intent → personal lookup → retrieve → calibrate → generate
        O-->>C: AIResult {reply, confidence, citations, needs_escalation, queue, priority}
        opt needs escalation (or AI error / timeout)
            C->>T: create_ticket(queue, priority, reason)
        end
        C->>D: save reply with confidence, source, latency
    end
    C-->>B: ChatResult
```

The AI pipeline inside `respond()` (details in [ai.md](ai.md)):

1. **Intent:** reviewed regex rules first (person request, account change, order status,
   rewards), then a small classifier for new phrasings and small talk.
2. **Personal answers:** order status and rewards come from the CRM profile.
3. **Retrieval:** hybrid TF-IDF over approved articles; a short follow-up is retried with the
   previous question for context.
4. **Calibration:** retrieval signals become a probability; below the threshold (0.60), hand off.
5. **Generation:** the approved article text, or a grounded Claude answer with validated
   citations and automatic fallback.
6. **Routing:** hand-offs go to the queue of the matched article's category, with high
   priority for account changes and frustrated customers.

Agent replies go the other way: `POST /agent/tickets/{id}/messages` stores a message with
`role=agent`, and the customer's chat picks it up by polling every 4 seconds while a ticket is
open.

## Data model

```mermaid
erDiagram
    USERS ||--o{ CONVERSATIONS : starts
    USERS ||--o{ REFRESH_TOKENS : has
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o{ TICKETS : "escalates to"
    USERS ||--o{ TICKETS : "assigned to"
    MESSAGES ||--o| FEEDBACK : "rated by"
    USERS ||--o{ ARTICLES : "writes / approves"
    ARTICLES ||--o| ARTICLES : supersedes

    USERS {
        uuid id PK
        string email UK
        string password_hash "scrypt"
        string role "customer | agent | admin"
        string display_name
        json queues "agent queues"
    }
    CONVERSATIONS {
        uuid id PK
        uuid customer_id FK
        string status "open | escalated"
        string title
        datetime updated_at
    }
    MESSAGES {
        uuid id PK
        uuid conversation_id FK
        int sequence "order within conversation"
        string role "customer | assistant | agent"
        text text
        float confidence
        json cited_article_ids
        bool escalated
        string escalation_reason
        string intent
        string generated_by "extractive | claude | crm | rules | handoff | system"
        float latency_ms
        uuid client_request_id UK "retry de-duplication"
        uuid reply_to_id
        uuid author_id FK "agent replies"
        uuid ticket_id
    }
    TICKETS {
        uuid id PK
        uuid conversation_id FK
        string reason
        string summary
        string status "open | assigned | resolved"
        string queue "general | orders | returns | products | accounts"
        string priority "normal | high"
        uuid assigned_agent_id FK
        datetime resolved_at
    }
    ARTICLES {
        uuid id PK
        string title
        text body
        string category
        json questions
        string status "draft | approved | archived"
        uuid supersedes_id FK
        uuid created_by_id FK
        uuid approved_by_id FK
    }
    FEEDBACK {
        uuid id PK
        uuid message_id FK, UK
        uuid customer_id FK
        string rating "helpful | not_helpful"
        string comment
    }
    REFRESH_TOKENS {
        uuid id PK
        uuid user_id FK
        string token_hash UK "SHA-256"
        datetime expires_at
        datetime revoked_at
    }
```

Schema changes are Alembic migrations (`0001_alpha_schema`, `0002_release_1_0`). They run on
SQLite and PostgreSQL; CI checks on both that the migrated schema matches the models exactly
and that downgrades work. File-based SQLite runs in WAL mode with a busy timeout, which cut
p95 latency under concurrent load from 756 ms to 170 ms ([quality.md](quality.md)).

## Security design

| Threat | Control |
|---|---|
| Stolen or forged sessions | 30-minute HS256 access tokens kept in page memory only; 7-day refresh tokens stored hashed, rotated on every use, revoked everywhere on reuse; HttpOnly `SameSite=Strict` cookie scoped to `/api/v1/auth`; `Secure` required in production |
| Cross-site scripting | The UI never uses `innerHTML` (a test enforces it); strict Content Security Policy with no inline scripts or styles; `X-Content-Type-Options`, `X-Frame-Options: DENY` |
| Brute force and abuse | Per-IP login and registration limits, per-customer chat limit, 429 with `Retry-After`; constant-time login for unknown emails |
| Broken access control | Identity only from the token; customers see only their conversations; agents only see conversations with a ticket in their queues; role checks on every staff route; two-person article approval |
| Data leakage to the AI | CRM adapter returns permitted fields only; personal data redacted before any Claude call; customer text marked as data in the prompt; citations validated against the articles sent |
| Unsafe deployment | Production refuses a default or short `SECRET_KEY`, default demo passwords, or a non-secure cookie |
| Information disclosure | One error format with no stack traces; access log records method, path, status, time, and request ID, never bodies |
| Duplicate writes on retry | `client_request_id` unique constraint, with race handling |

## Reliability

- **AI isolation:** the AI step runs on a worker thread pool with a timeout
  (`AI_TIMEOUT_SECONDS`). Any error or timeout becomes a safe reply plus a ticket.
- **Claude isolation:** any Claude error, refusal, malformed output, or bad citation falls back
  to the extractive answer.
- **Hot reload without races:** approving an article rebuilds the retriever and calibrator and
  swaps them in one step; requests already running keep the snapshot they started with.
- **Health:** `/health` checks the database and returns 503 when it is down, so orchestrators
  can restart or route around an unhealthy instance.

## Design decisions

| Decision | Why | Trade-off |
|---|---|---|
| Modular monolith instead of microservices | One deployable, one database transaction per request, simple local runs | Scales as a unit; module boundaries are kept so parts can split later |
| Retrieval plus extraction by default; LLM optional | Answers are always approved text, offline, free, and fast (about 2 ms) | Less conversational than generation; Claude mode adds it when wanted |
| Calibrated threshold instead of a raw score cut-off | The threshold means a real probability, so it can be tuned as a risk setting | Needs a labeled calibration set kept in step with the knowledge base |
| Polling for live agent replies | Works through any proxy, no extra infrastructure | Up to 4 seconds of delay; WebSockets or server-sent events would remove it |
| Vanilla JavaScript UI, no build step | Nothing to compile or install; small enough to review completely; strict CSP | More manual DOM code than a framework |
| In-process rate limiting | No extra service to run | Per-replica limits when scaled out (see TECH_DEBT.md) |

## Compared with the Unit 3 design

| Design component | 1.0 status |
|---|---|
| Customer web UI and agent console | Built (`app/web`) |
| Auth with refresh tokens and rate limits | Built |
| Conversation module with request de-duplication | Built |
| AI orchestration, calibrated confidence, generated replies | Built (Claude generation optional) |
| Escalation with agent queues and permissions | Built |
| Feedback and offline evaluation | Built (feedback endpoint, eval gate in CI, insights dashboard) |
| CRM adapter with permitted fields | Built (demo adapter; production adapter plugs into the same interface) |
| PostgreSQL with migrations | Built (Alembic; CI tests PostgreSQL) |
| Task queue for AI work | Replaced by a bounded worker pool with timeouts; a separate queue was not needed at measured load (see quality.md) |
| Load balancing | Stateless app behind any load balancer; health check provided |
