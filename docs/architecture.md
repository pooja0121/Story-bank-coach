# Architecture

```mermaid
flowchart LR
  UI[Frontend: HTML/CSS/JS] -->|REST| API[FastAPI]
  API --> AUTH[PBKDF2 auth + 7-day HttpOnly sessions]
  AUTH --> USERS[(users + hashed auth_sessions)]
  API --> COACH[Coach state machine<br/>Intake > Mine > Shape > Map > Rehearse]
  COACH --> LLM[Claude API or mock]
  COACH --> MEM[(SQLite memory)]
  API --> LEARN[Learner: feedback to rules]
  LEARN --> MEM
  MEM -->|active rules injected into every reply| COACH
  SCHED[APScheduler worker] --> MEM
  SCHED -->|queues writes| AUDIT[(audit_log: pending approval)]
  UI -->|Approve / Reject| AUDIT --> TOOLS[Write tools: export, .ics, reminder]
  COACH --> RT[Read tools: read_cv, web_research]
```

## Authentication and account isolation
The Login / Register screen is the first page. Registration validates the name, email and password, stores a salted PBKDF2-HMAC-SHA256 hash (310,000 iterations), creates the user's profile with their name, and signs them in. Login errors do not reveal whether the email or password was incorrect, and failed attempts are rate-limited per email. The browser receives a random session token in an HttpOnly, SameSite=Lax cookie; SQLite stores only its SHA-256 hash and seven-day expiry.

All protected API requests establish the authenticated user context. Data tables (`user_profile`, `sessions`, `stages`, `stories`, `feedback`, `learned_rules`, `messages`, `prep` and `audit_log`) carry a `user_id`; database helpers constrain reads and writes to that user. Session-linked data is scoped directly as well, and approval, edit, retire and delete operations cannot act on another account's records. Export, data deletion, uploads and generated files are account-specific. The background scheduler prepares each account independently.

On an existing database, migration creates a non-login `demo@example.com` owner for pre-authentication rows, rather than making old data visible to the first person who registers. The simulator runs against a separate database as its own demo user.

## Memory design
1. **Profile** (`user_profile`): role, seniority, deadline, time, style, CV text, strengths and gaps. Remembered, so returning users get 0 intake questions.
2. **Episodic log** (`sessions`, `messages`, `feedback`, `stories`): what happened, ratings, scores. Metrics are computed from this.
3. **Learned rules** (`learned_rules`): `rule, evidence_count, confidence, source_feedback_ids, active`. Confidence = 1 - 0.5^evidence. Contradicted rules lose evidence and retire at zero. Confidence below 0.75 means the rule is applied gently (tested), 0.75 or more fully.

## How feedback changes behaviour
| Feedback | Rule | Effect in code (`memory.style`) |
|---|---|---|
| Too long | Keep replies short... | reply level long -> medium (conf 0.5) -> short (conf 0.75) |
| Too gentle / Too harsh | blunt vs gentle (opposites decay each other) | scoring text drops praise |
| Wrong focus + "conflict" | Ask more conflict prompts | Mine asks it first; Rehearse too at conf 0.75 |
| Too easy | harder follow-ups | adds "what would you change" to mock questions |
| Great example | strengthens the latest rule | confidence up |

## Safety
Allow-listed tools; write tools only run via `safety.approve`; CV/web text sanitized and wrapped in `<untrusted_data>`; every tool call in the current user's `audit_log`; scheduler capped at 5 steps and 2 retries; users can edit/delete their rules, export or wipe their data, and delete their account. Mock mode requires no API key and works offline; the independent simulator remains deterministic.

## Results
Run `python -m simulation.run_eval`; see `simulation/output/report.md` and the Progress page.
