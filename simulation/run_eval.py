"""Runs N sessions with the simulated persona against the real engine (mock LLM) and writes results.json.
Usage: python -m simulation.run_eval [--sessions 5] [--db data/sim.db]   (use --db data/app.db to seed demo data into the app)"""
import argparse, json, os

def run(db_path, n_sessions=5):
    os.environ["STORY_DB"] = db_path; os.environ["MOCK_MODE"] = "1"
    for ext in ("", "-journal"):
        if os.path.exists(db_path + ext) and "app.db" not in db_path: os.remove(db_path + ext)
    from app import db, metrics
    from app.agents import coach
    from simulation.persona import Persona
    from simulation import report
    db.init()
    demo = db.one("SELECT id FROM users WHERE email=? COLLATE NOCASE", ("demo@example.com",))
    db.set_user_id(demo["id"])
    p = Persona()
    for _ in range(n_sessions):
        sid = coach.start_session(new=True)["session_id"]
        for _guard in range(60):
            st = coach.state(sid)
            if st["complete"]: break
            if st["awaiting_feedback"]:
                rating, tag, text = p.feedback(coach.stage_stats(sid, st["current"]))
                coach.submit_feedback(sid, st["current"], rating, tag, text); continue
            e = coach.expecting(sid)
            text = p.answer_intake(e["asked"]) if e["stage"] == 1 else p.answer_experience(e["comp"]) if e["stage"] == 2 else p.answer_rehearse(e["comp"])
            coach.handle_message(sid, text)
    res = metrics.progress(weak=[p.weak]); res["persona"] = {"name": p.name, "hidden_preferences": ["hates long answers", "weak on conflict stories", "wants blunt feedback"]}
    here = os.path.dirname(os.path.abspath(__file__))
    json.dump(res, open(os.path.join(here, "results.json"), "w"), indent=2)
    report.generate(res, os.path.join(here, "output")); return res

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--sessions", type=int, default=5); ap.add_argument("--db", default="data/sim.db"); a = ap.parse_args()
    r = run(os.path.abspath(a.db), a.sessions)
    print("session  rating  clarifying  avg_words  rules_followed  weak_share  coverage")
    for s in r["sessions"]: print(f"{s['n']:>7}  {s['avg_rating'] or 0:>6.2f}  {s['clarifying']:>10}  {s['avg_len']:>9}  {str(s['rules_followed']):>14}  {str(s['weak_share']):>10}  {s['coverage']:>8}")
    print("\nResults: simulation/results.json, report: simulation/output/report.md")
