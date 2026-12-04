Author: Belqis Wahidi

# AI Design and Evaluation

The Timberwick Assistant answers only from **approved help articles** and from the
customer's own **CRM record**. Anything it cannot answer with confidence goes to a person.
Its job is to resolve routine questions instantly and hand off everything else safely, so
wrong answers matter more than hand-offs.

All AI code is in `app/ai/`, has no database access, and is tested on its own.

## Pipeline

```mermaid
flowchart TD
    M["Customer message<br/>(+ last 3 messages, redacted)"] --> I{"IntentDetector"}
    I -- "person request" --> H1["Hand off<br/>topic's queue"]
    I -- "account change" --> H2["Hand off<br/>accounts queue, high priority"]
    I -- "order status / rewards" --> P{"CRM profile?"}
    P -- "yes" --> CRM["Answer from CRM<br/>(order not found → hand off)"]
    P -- "no" --> R
    I -- "question / small talk" --> R["KnowledgeRetriever<br/>hybrid TF-IDF, top 3"]
    R --> C["ConfidenceCalibrator<br/>P(top article is right)"]
    C -- "below 0.60" --> X{"Context retry:<br/>previous question + this one"}
    X -- "still below" --> S{"Small talk?"}
    S -- "yes" --> ST["Friendly reply"]
    S -- "no" --> H3["Hand off<br/>matched article's queue"]
    X -- "now confident" --> G
    C -- "0.60 or higher" --> G["Generator<br/>extractive or Claude"]
    G -- "not answerable" --> H3
    G --> A["Answer + citations + confidence"]
```

### 1. Intent detection (`intents.py`)

Two layers:

- **Reviewed rules** (`data/escalation_rules.json`): regular expressions for cases that must
  never be missed. Priority order is `agent_request`, `account_change`, `order_status`,
  `rewards_balance`, so "let me talk to a human about order TW-10482" is always a hand-off.
  Rules are data, so changing one is a reviewed change with a test, not a code edit.
- **Classifier** (`data/intent_examples.json`): logistic regression over word (1-2) and
  character (2-4) n-gram TF-IDF. It catches phrasings the rules miss ("is there anyone real I
  can chat with") and recognizes greetings, thanks, and goodbyes. It only counts above 0.55
  probability; otherwise the message is a normal question.

Small talk is checked *after* retrieval, so "thanks, and do you price match?" gets the price
match answer rather than "you're welcome".

### 2. Personal answers (`orchestrator.py`, `app/crm.py`)

Order status and rewards questions are answered from the customer's CRM profile. The CRM
adapter only returns permitted fields (order number, status, dates, carrier, tracking number,
item names; rewards tier and points), so addresses and payment data can never reach a reply or
a prompt. An order number that is not on the customer's account is handed to an agent rather
than guessed at.

### 3. Retrieval (`retriever.py`)

Each article is indexed by its title, its example questions, and its body. Two TF-IDF signals
are averaged:

| Signal | Representation | Strength |
|---|---|---|
| Phrase match | Character 3-5-grams of the question compared with each title and example question; an article scores its best phrase | Tolerates typos and word forms ("backordered", "returning") |
| Article match | Stemmed words and word pairs, stop words removed, against the whole article | Rewards questions that use the article's vocabulary even when no example is close |

If none of the question's meaningful words appear anywhere in the knowledge base, retrieval
returns nothing, and the question is handed off with confidence 0.

### 4. Confidence calibration (`calibration.py`)

Raw cosine similarity is not a probability. In the Alpha, correct answers scored only 0.35 to
0.60, so the design spec's 0.70 threshold could not be used and the Alpha shipped with 0.30.

1.0 uses **Platt scaling**: a logistic regression trained on a labeled calibration set
(`data/calibration_set.json`, 123 questions, 30 of them deliberately unanswerable) that learns
how often the top article is actually correct, from five features:

1. the top article's relevance score,
2. the margin over the second article (a clear winner is more trustworthy),
3. the phrase-match signal,
4. the article-match signal,
5. how many of the question's terms the knowledge base knows (capped at 10).

The output is a probability: **a confidence of 0.70 means about a 70% chance the cited
article is right.** Calibration quality on the calibration set: Brier score 0.13, expected
calibration error 0.050.

The calibrator is **refit automatically** whenever the approved article set changes, because
new or edited articles shift raw scores.

### 5. Short follow-ups

When a message is below the threshold and the conversation has earlier messages, retrieval is
retried with the previous customer message prepended. "What is your return policy?" followed by
"what about used gear?" scores 0.45 alone but 0.96 with context, and is answered.

### 6. Reply generation (`generator.py`)

| Mode | How it answers | Cost and dependencies |
|---|---|---|
| `extractive` (default) | Returns the top article's approved text, cited | None; offline; about 2 ms |
| `claude` | Claude writes a 1-4 sentence answer from the top 3 retrieved articles | One Claude API call per answered question |

Claude mode safeguards:

- **Grounding:** the system prompt allows facts from the provided articles only, and the
  response must match a JSON schema: `answerable`, `answer`, `cited_article_ids`.
- **Abstention:** if Claude says the articles do not answer the question, the customer is
  handed to an agent instead of getting a guess.
- **Citation check:** cited IDs that were not in the request are dropped; an answer with no
  valid citation is rejected.
- **Privacy:** card numbers, emails, phone numbers, and SSNs are redacted (`privacy.py`) from
  the question and context before the call. Customer text is wrapped in tags and marked as
  data, not instructions, to resist prompt injection.
- **Fallback:** any API error, timeout (`LLM_TIMEOUT_SECONDS`), refusal, malformed output, or
  rejected answer falls back to the extractive reply. An outage never reaches the customer.
- **Efficiency:** the fixed system prompt uses prompt caching, and low effort keeps latency
  and cost down for short answers.

The generator is covered by tests with a fake client, so the test suite never calls the
API or needs a key.

## Evaluation

### Data sets and leakage control

| File | Size | Used for |
|---|---|---|
| `data/knowledge_base.json` | 31 articles, 284 example questions | Indexing |
| `data/calibration_set.json` | 123 labeled questions (30 unanswerable) | Fitting the calibrator |
| `data/eval_set.json` | 35 answerable, 16 must-escalate, 5 small talk | Held-out evaluation only |

The evaluation set is **never** used for indexing or calibration, and a test
(`test_eval_set_does_not_leak_into_training_data`) fails if any evaluation question appears in
the knowledge base or calibration set. While curating the knowledge base we also left out
example questions that were near-copies of evaluation questions, so the scores measure new
wording rather than memorization.

Run it yourself:

```bash
python -m app.ai.evaluate             # table and misses
python -m app.ai.evaluate --json      # machine-readable
python -m app.ai.evaluate --markdown  # what CI writes to the job summary
```

### Results (release 1.0, threshold 0.60)

| Metric | Result | CI gate |
|---|---|---|
| Answer accuracy (answered with the right article) | **83%** | at least 80% |
| Unsupported answer rate (answered with the wrong article) | **3%** (1 of 35) | at most 10% |
| Escalation recall (must-escalate questions handed off) | **100%** (16 of 16) | at least 90% |
| Small talk recognized | **100%** | at least 80% |
| Calibration error (ECE) | **0.050** | at most 0.10 |
| AI latency p50 / p95 (in process) | **1.5 / 1.7 ms** | under 100 ms |

The remaining answerable questions (14%) are handed to an agent rather than answered wrong.

### Improvement over the Alpha

| Stage | Top-1 retrieval accuracy on the held-out set |
|---|---|
| Alpha: word TF-IDF over titles and example questions | 74% |
| Hybrid character and stemmed-word retrieval | 86% |
| Hybrid retrieval with a curated 31-article knowledge base | **94%** |

On its own 20-question set, the Alpha answered 85% correctly but cited the wrong article 10% of
the time at a hand-tuned raw threshold of 0.30. Release 1.0 cuts wrong answers to 3% on a
harder, larger held-out set, with a threshold that means a real probability.

### Choosing the threshold

Every setting below uses the same calibrated model; only the cut-off changes.

| Threshold | Answer accuracy | Wrong answers | Escalation recall |
|---|---|---|---|
| 0.40 | 91% | 6% | 88% |
| 0.50 | 89% | 6% | 88% |
| 0.55 | 86% | 3% | 100% |
| **0.60 (shipped)** | **83%** | **3%** | **100%** |
| 0.65 | 77% | 3% | 100% |
| 0.70 (Unit 3 spec) | 74% | 3% | 100% |
| 0.80 | 63% | 0% | 100% |

Below 0.55 the assistant starts answering questions that should go to a person. From 0.55 to
0.70 recall and the wrong-answer rate are the same, and higher thresholds only add needless
hand-offs. We ship **0.60** rather than 0.55 to keep one step of margin before recall drops,
and because knowledge base growth shifts scores between recalibrations. The spec's 0.70 would
have sent 9 more of every 100 answerable questions to agents with no safety gain on this set.
`CONFIDENCE_THRESHOLD` makes this a deployment setting.

### Known limitations

- The knowledge base is small (31 articles); some valid topics are handed off simply because no
  article covers them yet. The insights dashboard's "No approved answer" and "Low confidence"
  counts show which articles to write next.
- The evaluation set is 56 questions. That is enough to catch regressions in CI but not to
  measure small differences; each answerable question is worth about 3 percentage points.
- Retrieval is lexical. Questions with no shared words ("my shelter's zip broke") rely on the
  example questions. Embedding-based retrieval is the next step if the knowledge base grows
  (see TECH_DEBT.md).
- Claude mode quality was designed and unit-tested with a fake client; its answer quality has
  not been measured on the evaluation set, because that requires paid API calls.

## Feedback loop

Customers rate answers helpful or not helpful. Ratings appear in the agent transcript and the
insights dashboard (helpful rate). Together with escalation reasons, they tell the team which
articles to add or rewrite. An article change goes through the two-person approval in the
knowledge base editor, after which the index and calibrator are rebuilt immediately.
