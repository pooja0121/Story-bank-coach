"""Per-session metrics and the 'session 5 vs session 1' proof (diff, side-by-side, trace)."""
import json
from . import db, memory
from .agents import coach

def _meta(m): return json.loads(m["meta"] or "{}")
def _msgs(sid): return [m for m in db.q("SELECT * FROM messages WHERE session_id=? AND role='assistant'", (sid,)) if _meta(m).get("kind") not in ("explain", "polished")]

def close_session(sid):
    ms = _msgs(sid); fb = db.q("SELECT rating FROM feedback WHERE session_id=? AND rating IS NOT NULL", (sid,))
    ln = sum(len(m["content"].split()) for m in ms) / len(ms) if ms else 0
    r = sum(f["rating"] for f in fb) / len(fb) if fb else None
    db.ex("UPDATE sessions SET ended_at=?, avg_rating=?, avg_response_len=? WHERE id=?", (db.now(), r, round(ln, 1), sid))

def rules_followed(sid, snap):
    ms = _msgs(sid); words = [len(m["content"].split()) for m in ms]; avg = sum(words) / len(words) if words else 0
    st = memory.style(snap); checks = []; qs = {_meta(m).get("comp") for m in ms if _meta(m).get("kind") == "question"}
    if st["level"] != "long": checks.append(avg <= memory.LIMIT[st["level"]])
    if st["blunt"]: checks.append(not any(coach.PRAISE.search(m["content"]) for m in ms if _meta(m).get("kind") == "score"))
    for c in set(st["prio_mine"]): checks.append(c in qs)
    return round(100 * sum(checks) / len(checks)) if checks else None

def progress(uid=1, weak=None):
    weak = weak if weak is not None else memory.weak_comps()
    sess = db.q("SELECT * FROM sessions WHERE ended_at IS NOT NULL ORDER BY id"); rows = []
    for i, s in enumerate(sess, 1):
        qs = [_meta(m) for m in _msgs(s["id"]) if _meta(m).get("kind") == "question"]
        cov = set()
        for st in db.q("SELECT competencies_json FROM stories WHERE session_id<=? AND retired=0 AND hook IS NOT NULL", (s["id"],)): cov |= set(json.loads(st["competencies_json"]))
        snap = json.loads(s["summary"] or "{}").get("rules_at_start", [])
        rows.append({"n": i, "session_id": s["id"], "avg_rating": s["avg_rating"], "clarifying": s["clarifying_questions"], "avg_len": s["avg_response_len"],
                     "rules_followed": rules_followed(s["id"], snap), "weak_share": round(100 * sum(q["comp"] in weak for q in qs) / len(qs)) if qs and weak else None,
                     "coverage": len(cov), "n_rules_at_start": len(snap)})
    out = {"sessions": rows, "length_pref": memory.LIMIT["short"], "weak": weak, "rules_first": [], "rules_last": [], "trace": [], "side_by_side": None}
    if not sess: return out
    first = json.loads(sess[0]["summary"] or "{}").get("rules_at_start", [])
    cur = memory.rules(); idx = {s["id"]: i for i, s in enumerate(sess, 1)}
    out["rules_first"] = [r["rule"] for r in first]; out["rules_last"] = [{"rule": r["rule"], "confidence": r["confidence"]} for r in cur]
    for r in cur:
        ev = []
        for fid in json.loads(r["source_feedback_ids"] or "[]"):
            f = db.one("SELECT * FROM feedback WHERE id=?", (fid,))
            if f: ev.append({"feedback_id": fid, "session": idx.get(f["session_id"]), "tag": f["tag"], "rating": f["rating"], "text": f["text"]})
        out["trace"].append({"rule": r["rule"], "evidence_count": r["evidence_count"], "confidence": r["confidence"], "feedback": ev})
    c = (weak or ["conflict"])[0]
    out["side_by_side"] = {"prompt": f"Same task, two memories: ask a '{c}' question, then score an answer (7/10).",
        "session_1_memory": [coach.say("mine_q", first, mock=True, prompt=memory.PROMPTS[c], comp=c), coach.say("score", first, mock=True, score=7, fix="add a number to your result.")],
        "latest_memory": [coach.say("mine_q", cur, mock=True, prompt=memory.PROMPTS[c], comp=c), coach.say("score", cur, mock=True, score=7, fix="add a number to your result.")]}
    return out
