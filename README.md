# Story Bank Coach

An interview sidekick that turns your **real experience** into reusable STAR stories and **adapts to you** from your feedback. Hackathon Track 2 (Sidekick).

## Run (3 commands)
```bash
cd story-bank-coach
pip install -r requirements.txt
python -m uvicorn app.main:app --port 8000     # open http://localhost:8000
```
(or `./run.sh` / `run.bat`). No API key needed: without `ANTHROPIC_API_KEY` it runs in **mock mode** (deterministic, offline). To use Claude, copy `.env.example` to `.env` and set the key.

## First run
The first screen is **Log in / Register**. Create an account with your name, email and a password (at least 8 characters, including a letter and a number); successful registration signs you in and opens Home. The profile starts with your name, so coaching intake only asks for interview-preparation details. Your session is kept in an HttpOnly cookie for 7 days. Use **Log out** in the sidebar to return to the sign-in screen.

Each account has a private profile, sessions, stories, feedback, learned rules, audit approvals and background preparation. Existing single-user database contents are preserved under a non-login demo account during migration. Use **Settings > Export my data**, **Delete all my data**, or **Delete my account** to manage your own information.

Mock mode still works without an API key, and the coaching flow and simulation run locally/offline. Progress charts use Chart.js when an internet connection is available.

## How the three requirements are met
- **Ask before assuming**: intake slot checklist (role, seniority, deadline, time, style), max 2 questions at a time, Skip allowed. Stories are never invented; the coach asks.
- **Guide step by step**: 5 persisted stages (pending/active/done) with a stepper and "Stage X of 5, next action" line.
- **Learn from feedback**: thumbs + tag + text after every stage becomes rules (add/strengthen/weaken/retire), stored in SQLite, injected into every reply, shown in a "Based on your feedback, I now..." banner. Rules page lets you edit, disable, delete.
- **Works in the background**: APScheduler re-ranks the story bank, pre-drafts the next rehearsal questions, and queues a reminder and calendar file. These wait on the Audit page for your Approve/Reject.

## Prove session 5 differs from session 1
```bash
python -m simulation.run_eval        # or click "Run demo simulation" on the Progress page
```
A simulated user with hidden preferences (hates long answers, weak on conflict, wants blunt feedback) runs 5 sessions. Typical result:

| Session | Rating | Clarifying Qs | Reply words | Weak-area share |
|---|---|---|---|---|
| 1 | 3.6 | 5 | 26 | 0% |
| 5 | 5.0 | 0 | 12 | 33-67% |

Why: each change traces to feedback IDs (Progress page, `simulation/output/report.md`).

## Honest notes
- Mine collects 3 stories in session 1 and 1 per later session (7 by session 5), not 6-8 at once, to keep the demo short.
- The simulation always uses mock mode so it is reproducible. Live Claude mode is used in the Coach page when a key is set.
- Email sending and web research are stubs (reminders are saved to `data/exports/`).

## 2-minute demo script
1. Progress > Demo simulation > Run: show charts falling/rising.
2. Compare table + rule diff + "same prompt, two memories".
3. Coach: start a fresh session, answer intake (5 questions), rate "Too long" and watch replies shrink.
4. Rules page: edit/delete a rule. Audit page: approve a queued calendar file.

## Tests
`python -m pytest -q`
