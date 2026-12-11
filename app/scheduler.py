"""Background worker. Capped at MAX_STEPS steps and MAX_RETRIES retries per run; write actions are only queued for approval."""
import json, os
from . import db, memory, safety
from .agents import coach

MAX_STEPS, MAX_RETRIES = 5, 2

def _pending(tool): return db.one("SELECT id FROM audit_log WHERE tool=? AND confirmed=0", (tool,))

def run_prep(uid=None):
    uid = db.current_user_id() if uid is None else uid
    if uid == db.current_user_id():
        return _run_prep()
    scope = db.set_user_id(uid)
    try:
        return _run_prep()
    finally:
        db.reset_user_id(scope)


def _run_prep():
    done, errors = [], []
    def step(name, fn):
        if len(done) + len(errors) >= MAX_STEPS: return
        for attempt in range(MAX_RETRIES + 1):
            try: fn(); done.append(name); return
            except Exception as e: err = str(e)
        errors.append(f"{name}: {err}")
    weak = memory.weak_comps()
    def rerank():
        have = {}
        for s in db.q("SELECT competencies_json, score FROM stories WHERE retired=0"):
            for c in json.loads(s["competencies_json"] or "[]"): have.setdefault(c, []).append(s["score"] if s["score"] is not None else 5.0)
        ranking = sorted(memory.COMPS, key=lambda c: (c in have, sum(have.get(c, [0])) / max(len(have.get(c, [1])), 1)))
        db.ex("INSERT INTO prep(kind,payload,created_at) VALUES('ranking',?,?)", (json.dumps(ranking), db.now()))
    def questions():
        db.ex("INSERT INTO prep(kind,payload,created_at) VALUES('questions',?,?)",
              (json.dumps({"comps": coach.plan_rehearse(4, use_cache=False), "sig": memory.rules_sig(memory.rules())}), db.now()))
    def reminder():
        if not _pending("send_reminder"):
            safety.request_write("send_reminder", {"message": f"Practice your {(weak or ['next'])[0]} story tonight."})
    def calendar():
        if not _pending("calendar_ics"): safety.request_write("calendar_ics", {"minutes": 30})
    for n, f in (("rerank_story_bank", rerank), ("predraft_questions", questions), ("draft_reminder", reminder), ("draft_calendar", calendar)): step(n, f)
    safety.log("scheduler", {"steps": done}, f"ok={len(done)} errors={errors}")
    return {"done": done, "errors": errors}


def run_all_prep():
    results = {}
    for row in db.q("SELECT id FROM users ORDER BY id"):
        results[str(row["id"])] = run_prep(row["id"])
    return results

def start():
    from apscheduler.schedulers.background import BackgroundScheduler
    s = BackgroundScheduler(); s.add_job(run_all_prep, "interval", minutes=int(os.getenv("PREP_INTERVAL_MIN", "30")), id="prep", max_instances=1); s.start(); return s
