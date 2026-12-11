"""Learner: turns feedback into rule changes (add / strengthen / weaken / retire). LLM if available, heuristics otherwise."""
import json, re
from .. import db, llm, memory, safety
from ..memory import COMPS

SHORT = "Keep replies short: lead with the answer, no preamble"
BLUNT = "Give blunt feedback, no praise"
GENTLE = "Soften feedback and start with encouragement"
HARD = "Ask harder, more probing follow-ups"
def prio(c): return f"Ask more {c} prompts"
TAG_RULES = {"Too long": SHORT, "Too easy": HARD, "Too gentle": BLUNT, "Too harsh": GENTLE}
OPPOSITE = {BLUNT: GENTLE, GENTLE: BLUNT}
def conf(e): return round(1 - 0.5 ** max(e, 0), 3)
def _ids(r): return json.loads(r["source_feedback_ids"] or "[]")

def _upd(r, e, fid, active):
    db.ex("UPDATE learned_rules SET evidence_count=?,confidence=?,source_feedback_ids=?,active=?,updated_at=? WHERE id=?",
          (e, conf(e), json.dumps(_ids(r) + [fid]), active, db.now(), r["id"]))

def _oppose(rule, fid):
    opp = OPPOSITE.get(rule)
    row = db.one("SELECT * FROM learned_rules WHERE rule=? AND active=1", (opp,)) if opp else None
    if row: _weaken(row, fid)

def _add(rule, fid):
    ex = db.one("SELECT * FROM learned_rules WHERE lower(rule)=lower(?)", (rule,))
    if ex: return _strengthen(ex, fid)
    rid = db.ex("INSERT INTO learned_rules(rule,evidence_count,confidence,source_feedback_ids,active,created_at,updated_at) VALUES(?,?,?,?,1,?,?)",
                (rule, 1, conf(1), json.dumps([fid]), db.now(), db.now()))
    _oppose(rule, fid); return {"action": "add", "rule": rule, "id": rid}

def _strengthen(r, fid):
    _upd(r, r["evidence_count"] + 1, fid, 1); _oppose(r["rule"], fid)
    return {"action": "strengthen", "rule": r["rule"], "id": r["id"]}

def _weaken(r, fid):   # contradicted rules decay and are retired at zero evidence
    e = r["evidence_count"] - 1; _upd(r, e, fid, 1 if e > 0 else 0)
    return {"action": "weaken" if e > 0 else "retire", "rule": r["rule"], "id": r["id"]}

def _retire(r, fid):
    db.ex("UPDATE learned_rules SET active=0,updated_at=? WHERE id=?", (db.now(), r["id"]))
    return {"action": "retire", "rule": r["rule"], "id": r["id"]}

def heuristic(fb, active):
    tag, text, props = fb.get("tag") or "", fb.get("text") or "", []
    if tag in TAG_RULES: props.append(("add", TAG_RULES[tag]))
    if tag == "Great example" and active: props.append(("strengthen", active[0]["rule"]))
    if tag == "Wrong focus" or re.search(r"\b(weak|struggle|more|harder|practi[sc]e|work on)\b", text, re.I):
        for c in COMPS:
            if re.search(rf"\b{c}\b", text, re.I): props.append(("add", prio(c)))
    return list(dict.fromkeys(props))

def llm_propose(fb, active):
    sys = ("You maintain behaviour rules for an interview-coaching assistant. Given one piece of user feedback and the current rules, "
           'return ONLY a JSON array (max 3 items) of {"action":"add|strengthen|weaken|retire","rule":"<short imperative text, for add>","id":<rule id, for others>}. '
           + safety.GUARD)
    cur = [{"id": r["id"], "rule": r["rule"], "confidence": r["confidence"]} for r in active]
    user = f"Current rules: {json.dumps(cur)}\nRating: {fb.get('rating')}  Tag: {fb.get('tag')}\nFeedback text:\n{safety.wrap_untrusted(fb.get('text') or '')}"
    arr = json.loads(re.search(r"\[.*\]", llm.complete(sys, user, 300), re.S).group(0))
    by_id = {r["id"]: r["rule"] for r in active}; out = []
    for a in arr[:3]:
        if a.get("action") == "add" and a.get("rule"): out.append(("add", a["rule"][:140]))
        elif a.get("action") in ("strengthen", "weaken", "retire") and a.get("id") in by_id: out.append((a["action"], by_id[a["id"]]))
    return out

def apply(fid, fb):
    active = memory.rules(active_only=True)
    try: props = llm_propose(fb, active) if not llm.is_mock() else heuristic(fb, active)
    except Exception: props = heuristic(fb, active)
    changes = []
    for action, rule in props:
        row = db.one("SELECT * FROM learned_rules WHERE lower(rule)=lower(?)", (rule,))
        if action == "add": changes.append(_add(rule, fid))
        elif row and action == "strengthen": changes.append(_strengthen(row, fid))
        elif row and action == "weaken": changes.append(_weaken(row, fid))
        elif row and action == "retire": changes.append(_retire(row, fid))
    return changes
