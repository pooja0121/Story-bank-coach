"""Three memory layers: profile (stable), episodic log (sessions/messages), learned rules (adaptive)."""
import json, re, hashlib
from . import db, safety

COMPS = ["leadership", "teamwork", "initiative", "deadline", "ownership", "failure", "conflict"]
PROMPTS = {"leadership": "led others through something difficult", "teamwork": "worked closely with a team to deliver",
           "initiative": "started something nobody asked you to", "deadline": "hit a tight deadline",
           "ownership": "owned a problem end to end", "failure": "failed or made a mistake",
           "conflict": "disagreed with someone and resolved it"}
LIMIT = {"short": 26, "medium": 45, "long": 120}   # max words per assistant message by style level
PROFILE_COLS = {"name", "target_role", "seniority", "deadline", "time_per_day", "style_pref", "cv_text", "strengths", "gaps"}

def get_profile(uid=None):
    uid = db.current_user_id() if uid is None else uid
    return db.one("SELECT * FROM user_profile WHERE user_id=?", (uid,)) or {}

def update_profile(**kw):
    kw = {k: v for k, v in kw.items() if k in PROFILE_COLS}
    if kw:
        db.ex("UPDATE user_profile SET " + ",".join(f"{k}=?" for k in kw) + ",updated_at=? WHERE user_id=?",
              (*kw.values(), db.now(), db.current_user_id()))

def rules(active_only=True):
    rows = db.q("SELECT * FROM learned_rules ORDER BY updated_at DESC")
    return [r for r in rows if r["active"] and r["confidence"] >= 0.4] if active_only else rows

def rules_sig(rl): return hashlib.md5(json.dumps(sorted((r["rule"], r["evidence_count"]) for r in rl)).encode()).hexdigest()

def style(rl):
    """Turn learned rules into behaviour switches. Low-confidence rules are applied gently (tested), high-confidence fully."""
    s = {"level": "long", "blunt": False, "gentle": False, "hard": False, "prio_mine": [], "prio_reh": []}
    short = blunt = gentle = 0.0
    for r in rl:
        t, c = r["rule"], float(r.get("confidence", 1))
        if re.search(r"\b(short|shorter|brief|concise)\b", t, re.I): short = max(short, c)
        if re.search(r"\b(blunt|no praise|tough|direct)\b", t, re.I): blunt = max(blunt, c)
        if re.search(r"\b(gentle|soften|encourag\w*)\b", t, re.I): gentle = max(gentle, c)
        if re.search(r"\b(harder|probing)\b", t, re.I): s["hard"] = True
        m = re.search(r"(?:more (\w+) prompts|focus on (\w+))", t, re.I)
        if m:
            comp = (m.group(1) or m.group(2)).lower()
            if comp in COMPS:
                s["prio_mine"].append(comp)
                if c >= 0.75: s["prio_reh"].append(comp)
    if short: s["level"] = "short" if short >= 0.75 else "medium"
    s["blunt"], s["gentle"] = blunt > gentle, gentle > blunt
    return s

def system_prompt(rl):
    p = get_profile()
    prof = {k: p.get(k) for k in ("target_role", "seniority", "deadline", "time_per_day", "style_pref") if p.get(k)}
    lines = "\n".join(f"- {r['rule']}" for r in rl) or "- (none yet)"
    return ("You are Story Bank Coach, an interview coach that turns a candidate's REAL experience into STAR stories. "
            "Never invent experiences or facts the candidate did not state; ask instead. " + safety.GUARD +
            f"\nCandidate profile: {json.dumps(prof)}\nLearned rules about this person (follow them strictly):\n{lines}")

def cv_hint(n):
    cv = get_profile().get("cv_text") or ""
    bullets = [l.strip(" -*\u2022\t") for l in cv.splitlines() if l.strip()[:1] in "-*\u2022"]
    return f" Your CV mentions: '{bullets[n % len(bullets)][:90]}'." if bullets else ""

def banner(uid=1):
    n = db.one("SELECT COUNT(*) c FROM sessions WHERE ended_at IS NOT NULL")["c"]
    rl = [r for r in rules() if r["confidence"] >= 0.5]
    if not n or not rl: return None
    return {"text": "Based on your feedback, I now: " + "; ".join(r["rule"].rstrip(".") for r in rl[:4]) + ".",
            "items": [{"rule": r["rule"], "feedback_ids": json.loads(r["source_feedback_ids"] or "[]"), "confidence": r["confidence"]} for r in rl]}

def weak_comps(uid=1):
    out = []
    for r in rules(active_only=False):
        m = re.search(r"more (\w+) prompts", r["rule"], re.I)
        if m and m.group(1).lower() in COMPS and m.group(1).lower() not in out: out.append(m.group(1).lower())
    if out: return out
    best = None
    for s in db.q("SELECT competencies_json, score FROM stories WHERE retired=0 AND score IS NOT NULL"):
        for c in json.loads(s["competencies_json"] or "[]"):
            if best is None or s["score"] < best[0]: best = (s["score"], c)
    return [best[1]] if best else []
