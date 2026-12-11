"""Coach: runs the 5-stage state machine (Intake, Mine, Shape, Map, Rehearse). Feedback gates each stage."""
import json, re
from .. import db, memory, llm, safety
from ..memory import COMPS, PROMPTS
from . import intake, planner, learner

T = {  # kind: (core message, extra for 'medium' style, extra for 'long' style)
 "intake_q": ("{qs}", "Before we start, I need a few quick details so I do not have to guess anything.",
              "Welcome! I am your Story Bank Coach. I turn your real experience into reusable interview stories using the STAR method, and I would rather ask than guess, so I need a few details first."),
 "intake_done": ("Profile saved. Next we mine your real experiences.", "Thanks, that is everything I need for now, so we can move straight on to the real work.",
              "Thank you, that gives me a clear picture of your goal and your constraints, so we can move on to the real work now."),
 "mine_q": ("Tell me about a time you {prompt}. Three or four sentences, real facts only.{hint}", "Let us dig into your real experience, because strong interview stories come from things you actually did.",
              "Strong interview answers come from real experiences, not invented ones. I will ask a series of prompts, and you pick a genuine example for each one so we can shape it later."),
 "mine_done": ("Got it. That is enough raw material.", "Thanks, that gives us enough real material to start shaping your stories properly.",
              "Thank you, that is plenty of genuine material, and in the next stage I will turn it into polished STAR stories with a hook, a result and a lesson."),
 "shape": ("Shaped {n} STAR stories. Top hook: {hook}", "I turned your raw answers into structured STAR stories, so you can review each one now.",
              "I have turned your raw answers into structured STAR stories with a situation, a task, an action and a result, and you can review and edit each of them in the Story Bank."),
 "map": ("Covered: {covered}. Gaps: {gaps}.", "I tagged every story to a competency and checked which common interview themes are still missing.",
              "I have tagged each story with the competencies recruiters usually ask about, and I checked which common themes still have no story, because gaps are where you are most exposed."),
 "rehearse_q": ("Mock question: tell me about a time you {prompt}.{extra} Answer in under 120 words.", "Now we rehearse, so answer as you would in the real interview.",
              "Now we rehearse. I will ask a realistic interview question, you answer the way you would in the room, and I will score your structure, brevity and impact."),
 "score_blunt": ("Score {score}/10. Fix: {fix}", "Here is how that answer scored, and the one change that would improve it most.",
              "Here is my assessment of that answer, scored on structure, brevity and impact, along with the single change that would improve it the most."),
 "score_gentle": ("Nice work, that was a strong answer! Score {score}/10. A small idea: {fix}", "Thank you for sharing that, here is how it scored and one thing to try next time.",
              "Thank you for sharing that story, it is clear you put real thought into it, so here is how it scored on structure, brevity and impact and one thing to try next time."),
 "rehearse_done": ("Rehearsal complete. Average {avg}/10. Weakest area: {weak}.", "That is the end of this rehearsal round, so here is the summary of how you did.",
              "That is the end of this rehearsal round, and here is a short summary of how you did overall together with the area I suggest we focus on next."),
 "session_end": ("Session complete. Your story bank is saved.", "That wraps up this session, and everything you built is saved in your story bank.",
              "That wraps up this session. Everything you built today is saved in your story bank, and I will use your feedback to coach you differently next time."),
}
PRAISE = re.compile(r"\b(nice|great|well done|good job|strong answer)\b", re.I)
KEYWORDS = {"leadership": r"\b(led|mentored|managed)\b", "conflict": r"\b(disagree\w*|conflict|pushback)\b", "failure": r"\b(failed|mistake|outage)\b",
            "ownership": r"\b(owned|end to end)\b", "deadline": r"\b(deadline|ahead of schedule|due date)\b",
            "teamwork": r"\b(cross-functional|collaborat\w+)\b", "initiative": r"\b(proposed|on my own|nobody asked)\b"}

def say(kind, rl, mock=False, **ctx):
    st = memory.style(rl)
    if kind == "score": kind = "score_blunt" if st["blunt"] else "score_gentle"
    core, mid, lng = T[kind]
    core = core.format(**{"hint": "", "extra": "", **ctx})
    base = {"short": core, "medium": mid + " " + core, "long": lng + " " + core}[st["level"]]
    if mock or llm.is_mock(): return base
    try:
        out = llm.complete(memory.system_prompt(rl), f"Rewrite this message to the candidate. Keep every fact, question and number. Max {memory.LIMIT[st['level']]} words.\n\nMESSAGE:\n{core}", 300)
        return out.strip() or base
    except Exception: return base

# ---------- stage + message helpers ----------
def _stage(sid, idx):
    r = db.one("SELECT * FROM stages WHERE session_id=? AND idx=?", (sid, idx)); r["out"] = json.loads(r["output_json"] or "{}"); return r
def _save(sid, idx, out=None, status=None):
    if out is not None: db.ex("UPDATE stages SET output_json=? WHERE session_id=? AND idx=?", (json.dumps(out), sid, idx))
    if status: db.ex("UPDATE stages SET status=? WHERE session_id=? AND idx=?", (status, sid, idx))
def _msg(sid, idx, kind, role="assistant", text=None, **ctx):
    text = text if text is not None else say(kind, memory.rules(), **ctx)
    meta = {"kind": "question" if kind in ("mine_q", "rehearse_q") else kind, "comp": ctx.get("comp")}
    db.ex("INSERT INTO messages(session_id,stage_idx,role,content,meta,ts) VALUES(?,?,?,?,?,?)", (sid, idx, role, text, json.dumps(meta), db.now()))
    return {"role": role, "text": text, "kind": meta["kind"], "comp": meta["comp"], "stage": idx}
def current_idx(sid):
    r = db.one("SELECT idx FROM stages WHERE session_id=? AND status='active' ORDER BY idx LIMIT 1", (sid,))
    return r["idx"] if r else 5
def is_complete(sid): return bool(db.one("SELECT ended_at FROM sessions WHERE id=?", (sid,))["ended_at"])

def state(sid):
    cur = current_idx(sid); st = _stage(sid, cur)
    return {"session_id": sid, "stages": db.q("SELECT idx,name,status FROM stages WHERE session_id=? ORDER BY idx", (sid,)), "current": cur,
            "header": planner.header(cur), "awaiting_feedback": bool(st["out"].get("awaiting_feedback")) and not is_complete(sid), "complete": is_complete(sid)}

def history(sid):
    return [{"role": m["role"], "text": m["content"], "stage": m["stage_idx"], **{k: v for k, v in json.loads(m["meta"] or "{}").items() if k in ("kind", "comp")}}
            for m in db.q("SELECT * FROM messages WHERE session_id=? ORDER BY id", (sid,))]

# ---------- session lifecycle ----------
def start_session(new=False, uid=None):
    uid = db.current_user_id() if uid is None else uid
    last = db.one("SELECT id, ended_at FROM sessions ORDER BY id DESC LIMIT 1")
    if last and not last["ended_at"] and not new:
        sid = last["id"]; return {"session_id": sid, "messages": history(sid), "state": state(sid), "banner": memory.banner(), "resumed": True}
    snap = [{"id": r["id"], "rule": r["rule"], "confidence": r["confidence"], "evidence": r["evidence_count"]} for r in memory.rules()]
    sid = db.ex("INSERT INTO sessions(user_id,started_at,summary) VALUES(?,?,?)", (uid, db.now(), json.dumps({"rules_at_start": snap})))
    planner.create_stages(sid)
    if intake.missing(memory.get_profile()): msgs = activate(sid, 1)
    else:   # returning user: profile is remembered, so no clarifying questions
        _save(sid, 1, {"auto": True}, "done"); msgs = activate(sid, 2)
    return {"session_id": sid, "messages": msgs, "state": state(sid), "banner": memory.banner(), "resumed": False}

def activate(sid, idx):
    _save(sid, idx, status="active")
    return {1: _intake_ask, 2: _mine_start, 3: _shape, 4: _map, 5: _rehearse_start}[idx](sid)

def handle_message(sid, text):
    if is_complete(sid): return {"replies": [], "notice": "This session is complete. Start a new one.", "state": state(sid)}
    cur = current_idx(sid); st = _stage(sid, cur)
    if st["out"].get("awaiting_feedback"):
        return {"replies": [], "notice": "Please rate this stage first (or skip feedback).", "state": state(sid)}
    _msg(sid, cur, "user", role="user", text=text)
    if classify_reply(text) == "help" and cur in (1, 2, 5):
        return {"replies": _explain(sid, cur, text), "state": state(sid)}
    replies = {1: _intake_answer, 2: _mine_answer, 5: _rehearse_answer}.get(cur, lambda s, t: [])(sid, text)
    return {"replies": replies, "state": state(sid)}

def submit_feedback(sid, idx, rating=None, tag=None, text=None, skip=False):
    st = _stage(sid, idx)
    if not st["out"].get("awaiting_feedback") or st["status"] != "active": raise ValueError("This stage is not waiting for feedback")
    changes = []
    if not skip:
        fid = db.ex("INSERT INTO feedback(session_id,stage_id,rating,tag,text,created_at) VALUES(?,?,?,?,?,?)", (sid, st["id"], rating, tag, text, db.now()))
        changes = learner.apply(fid, {"rating": rating, "tag": tag, "text": text})
    _save(sid, idx, status="done")
    replies = activate(sid, idx + 1) if idx < 5 else _finish(sid)
    return {"changes": changes, "replies": replies, "state": state(sid)}

def _finish(sid):
    from .. import metrics, scheduler
    m = _msg(sid, 5, "session_end")
    metrics.close_session(sid)
    try: scheduler.run_prep()
    except Exception: pass
    return [m]

def expecting(sid):
    """What the user is being asked right now (used by the simulator and UI)."""
    cur = current_idx(sid); o = _stage(sid, cur)["out"]
    if cur == 1: return {"stage": 1, "asked": o.get("asked", [])}
    if cur == 2 and "comps" in o: return {"stage": 2, "comp": o["comps"][min(o["i"], len(o["comps"]) - 1)]}
    if cur == 5 and "qs" in o and o["i"] < len(o["qs"]): return {"stage": 5, "comp": o["qs"][o["i"]]}
    return {"stage": cur}

def stage_stats(sid, idx):
    ms = [m for m in db.q("SELECT * FROM messages WHERE session_id=? AND stage_idx=? AND role='assistant'", (sid, idx)) if json.loads(m["meta"] or "{}").get("kind") not in ("explain", "polished")]
    meta = [json.loads(m["meta"] or "{}") for m in ms]
    words = [len(m["content"].split()) for m in ms]
    return {"stage": planner.STAGES[idx - 1], "avg_words": sum(words) / len(words) if words else 0,
            "comps": [x["comp"] for x in meta if x.get("kind") == "question"], "praise": any(PRAISE.search(m["content"]) for m in ms if json.loads(m["meta"] or "{}").get("kind") == "score")}

# ---------- stage 1: intake ----------
def _intake_ask(sid):
    miss = intake.missing(memory.get_profile())[:2]
    _save(sid, 1, {"asked": miss})
    db.ex("UPDATE sessions SET clarifying_questions=clarifying_questions+? WHERE id=?", (len(miss), sid))
    return [_msg(sid, 1, "intake_q", qs=intake.ask_text(miss))]
def _intake_answer(sid, text):
    intake.apply(_stage(sid, 1)["out"].get("asked", []), text)
    if intake.missing(memory.get_profile()): return _intake_ask(sid)
    _save(sid, 1, {"awaiting_feedback": True}); return [_msg(sid, 1, "intake_done")]

# ---------- stage 2: mine ----------
def plan_mine(n):
    stories = db.q("SELECT competencies_json FROM stories WHERE retired=0")
    count = {c: 0 for c in COMPS}
    for s in stories:
        for c in json.loads(s["competencies_json"] or "[]"): count[c] = count.get(c, 0) + 1
    order = [c for c in memory.style(memory.rules())["prio_mine"] if count.get(c, 0) < 2]
    order += [c for c in COMPS if count[c] == 0] + COMPS
    return list(dict.fromkeys(order))[: n + 2]

def _mine_start(sid):
    n = 3 if not db.one("SELECT 1 FROM stories WHERE retired=0") else 1
    o = {"comps": plan_mine(n), "i": 0, "answers": [], "target": n}; _save(sid, 2, o); return [_ask_mine(sid, o)]
def _ask_mine(sid, o):
    c = o["comps"][o["i"]]; short = memory.style(memory.rules())["level"] == "short"
    return _msg(sid, 2, "mine_q", prompt=PROMPTS[c], comp=c, hint="" if short else memory.cv_hint(o["i"]))
def _mine_answer(sid, text):
    o = _stage(sid, 2)["out"]; comp = o["comps"][o["i"]]
    if text.strip().lower() not in ("/skip", "skip"): o["answers"].append({"comp": comp, "text": safety.sanitize(text.strip())[:1500]})
    o["i"] += 1
    if len(o["answers"]) >= o["target"] or o["i"] >= len(o["comps"]):
        for a in o["answers"]:
            db.ex("INSERT INTO stories(user_id,session_id,title,raw_text,competencies_json,retired) VALUES(?,?,?,?,?,0)",
                  (db.current_user_id(), sid, a["comp"].title() + " story", a["text"], json.dumps([a["comp"]])))
        o["awaiting_feedback"] = True; _save(sid, 2, o); return [_msg(sid, 2, "mine_done")]
    _save(sid, 2, o); return [_ask_mine(sid, o)]

# ---------- stage 3: shape ----------
def shape_story(raw, comp):
    if not llm.is_mock():
        try:
            out = llm.complete(memory.system_prompt([]) , "Turn this candidate answer into STAR. Use ONLY facts in it; leave a field empty if not stated. Return ONLY JSON with keys "
                               f"hook (max 12 words), situation, task, action, result, lesson.\n{safety.wrap_untrusted(raw)}", 500)
            d = json.loads(re.search(r"\{.*\}", out, re.S).group(0)); return {k: str(d.get(k, "")) for k in ("hook", "situation", "task", "action", "result", "lesson")}
        except Exception: pass
    s = [x.strip() for x in re.split(r"(?<=[.!?])\s+", raw.strip()) if x.strip()]
    n = len(s); S, Tk, A, R = (s[0], s[1], " ".join(s[2:-1]), s[-1]) if n >= 4 else (s[0], "", s[1], s[2]) if n == 3 else (s[0], "", s[1] if n == 2 else "", "")
    base = R or A or S
    return {"hook": " ".join(base.split()[:12]).rstrip(".") + ".", "situation": S, "task": Tk, "action": A, "result": R, "lesson": ""}

FILLER = re.compile(r"\b(um+|uh+|you know|basically|actually|kind of|sort of|i guess)\b,?\s*", re.I)
def _clean(t):
    t = re.sub(r"\s+", " ", FILLER.sub("", t or "")).strip(); t = re.sub(r"\bi\b", "I", t)
    if t: t = t[0].upper() + t[1:]
    return t + "." if t and t[-1] not in ".!?" else t
def _lc(t):
    w = t.split()[0] if t else ""
    return t if (w == "I" or w.startswith("I'") or w[:1].isdigit() or sum(c.isupper() for c in w) > 1) else t[:1].lower() + t[1:]

def polish_story(raw, comp, d=None):
    """Returns {"text": polished first-person story, "notes": what would make it stronger}. Uses ONLY facts the user gave;
    missing pieces become [add ...] placeholders, never invented content."""
    d = d or shape_story(raw, comp)
    if not llm.is_mock():
        try:
            out = llm.complete(memory.system_prompt([]), "Rewrite this candidate answer as a polished, spoken-style interview story (90-120 words, first person, "
                "clear Situation, Task, Action, Result). Fix grammar and remove filler. Use ONLY facts in the answer: never invent numbers, names or outcomes. "
                "Where something is missing write a short placeholder like [add a number]. Return ONLY the story, then a line starting 'NOTES:' with 1-3 short tips.\n" + safety.wrap_untrusted(raw), 450)
            body, _, notes = out.partition("NOTES:")
            if body.strip(): return {"text": body.strip(), "notes": [n.strip(" -") for n in notes.strip().split("\n") if n.strip()][:3]}
        except Exception: pass
    S, T, A, R = (_clean(d[k]) for k in ("situation", "task", "action", "result")); parts, notes = [], []
    if S: parts.append(S)
    if T: parts.append(T)
    else: parts.append("[Add one line: what was your goal?]"); notes.append("add one line on your goal (the Task)")
    if A: parts.append("So " + _lc(A) if re.match(r"I\b", A) else A)
    if R: parts.append("As a result, " + _lc(R))
    if not re.search(r"\d", R or ""): parts.append("[Add a number: how much, how many, how fast?]"); notes.append("add a number to the result")
    if not d.get("lesson"): notes.append("finish with one sentence on what you learned")
    text = " ".join(parts)
    if len(text.split()) > 130: notes.append("trim it to about 110 words so it is easy to speak")
    return {"text": text, "notes": notes}

def polished_message(sid, idx, comp, label, pol):
    tips = f"\n\nTo make it stronger: {'; '.join(pol['notes'])}." if pol["notes"] else ""
    return _msg(sid, idx, "polished", text=f"{label}\n{pol['text']}{tips}", comp=comp)

def _shape(sid):
    top = "none yet"; polished_msgs = []; rows = db.q("SELECT * FROM stories WHERE hook IS NULL AND retired=0")
    for r in rows:
        comp = json.loads(r["competencies_json"])[0]; d = shape_story(r["raw_text"], comp)
        tags = [comp] + [c for c, p in KEYWORDS.items() if c != comp and re.search(p, r["raw_text"], re.I)]
        pol = polish_story(r["raw_text"], comp, d)
        db.ex("UPDATE stories SET hook=?,situation=?,task=?,action=?,result=?,lesson=?,title=?,competencies_json=?,polished=? WHERE id=?",
              (d["hook"], d["situation"], d["task"], d["action"], d["result"], d["lesson"], f"{comp.title()}: " + " ".join(d["situation"].split()[:6]), json.dumps(tags), pol["text"], r["id"]))
        polished_msgs.append((comp, pol))
        if top == "none yet": top = d["hook"]
    _save(sid, 3, {"awaiting_feedback": True, "shaped": len(rows)})
    return [_msg(sid, 3, "shape", n=len(rows), hook=top)] + [polished_message(sid, 3, c, f"Polished story ({c}):", p) for c, p in polished_msgs]

# ---------- stage 4: map ----------
def coverage():
    cov = set()
    for s in db.q("SELECT competencies_json FROM stories WHERE retired=0 AND hook IS NOT NULL"): cov |= set(json.loads(s["competencies_json"] or "[]"))
    return [c for c in COMPS if c in cov], [c for c in COMPS if c not in cov]
def _map(sid):
    cov, gaps = coverage()
    memory.update_profile(strengths=json.dumps(cov), gaps=json.dumps(gaps))
    _save(sid, 4, {"awaiting_feedback": True, "covered": cov, "gaps": gaps})
    return [_msg(sid, 4, "map", covered=", ".join(cov) or "none", gaps=", ".join(gaps) or "none")]

# ---------- stage 5: rehearse ----------
def plan_rehearse(n=2, use_cache=True):
    rl = memory.rules()
    if use_cache:
        row = db.one("SELECT payload FROM prep WHERE kind='questions' ORDER BY id DESC LIMIT 1")
        if row:
            p = json.loads(row["payload"])
            if p.get("sig") == memory.rules_sig(rl) and p.get("comps"): return p["comps"][:n]
    have = {}
    for s in db.q("SELECT competencies_json, score FROM stories WHERE retired=0 AND hook IS NOT NULL"):
        for c in json.loads(s["competencies_json"] or "[]"): have.setdefault(c, []).append(s["score"] if s["score"] is not None else 5.0)
    avg = {c: sum(v) / len(v) for c, v in have.items()}
    order = [c for c in memory.style(rl)["prio_reh"] if c in avg] + sorted(avg, key=lambda c: (avg[c], COMPS.index(c)))
    return list(dict.fromkeys(order))[:n]

def score_answer(text):
    n = len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]); words = len(text.split())
    dims = {"structure": 10 if n >= 4 else 7 if n == 3 else 4, "brevity": 10 if words <= 130 else 6, "impact": 10 if re.search(r"\d", text) else 5}
    fixes = {"structure": "state the Task in one line: what was your goal?", "brevity": "cut it to under 130 words.", "impact": "add a number to your result."}
    low = min(dims, key=dims.get)
    return round(sum(dims.values()) / 3), (fixes[low] if dims[low] < 10 else "open with your result in one line.")

def _ask_rehearse(sid, o):
    c = o["qs"][o["i"]]; extra = " Then say what you would change." if memory.style(memory.rules())["hard"] else ""
    return _msg(sid, 5, "rehearse_q", prompt=PROMPTS[c], comp=c, extra=extra)
def _rehearse_start(sid):
    qs = plan_rehearse(); o = {"qs": qs, "i": 0, "scores": []}
    if not qs: _save(sid, 5, {**o, "awaiting_feedback": True}); return [_msg(sid, 5, "rehearse_done", avg=0, weak="no stories yet")]
    _save(sid, 5, o); return [_ask_rehearse(sid, o)]
def _rehearse_answer(sid, text):
    o = _stage(sid, 5)["out"]; comp = o["qs"][o["i"]]; replies = []
    if text.strip().lower() not in ("/skip", "skip"):
        sc, fix = score_answer(text); o["scores"].append({"comp": comp, "score": sc})
        for s in db.q("SELECT id, score, competencies_json FROM stories WHERE retired=0 AND hook IS NOT NULL"):
            if comp in json.loads(s["competencies_json"]):
                db.ex("UPDATE stories SET score=? WHERE id=?", (sc if s["score"] is None else round((s["score"] + sc) / 2, 1), s["id"])); break
        replies.append(_msg(sid, 5, "score", score=sc, fix=fix))
        replies.append(polished_message(sid, 5, comp, "Your answer, polished:", polish_story(text, comp)))
    o["i"] += 1
    if o["i"] >= len(o["qs"]):
        sc = o["scores"]; avg = round(sum(x["score"] for x in sc) / len(sc), 1) if sc else 0
        weak = min(sc, key=lambda x: x["score"])["comp"] if sc else "n/a"
        o["awaiting_feedback"] = True; _save(sid, 5, o); replies.append(_msg(sid, 5, "rehearse_done", avg=avg, weak=weak))
    else:
        _save(sid, 5, o); replies.append(_ask_rehearse(sid, o))
    return replies


# ---------- help requests: explain the question, never skip it ----------
STRONG_HELP = re.compile(r"(don'?t|do not|didn'?t|did not|can'?t|cannot) (really |fully )?(understand|get (it|this|that))|not sure what|confus|what do you mean|what does (this|that|it) mean|i have no idea what", re.I)
WEAK_HELP = re.compile(r"\bexplain\b|\bhelp\b|give me an example|for example\?|\bmean\b|\bclarify\b|what is (a |the )?(star|task|situation|result)|\b(what|why|how|which)\b.*\?\s*$", re.I)

def classify_reply(text):
    """'skip' | 'help' | 'answer'. Long replies are always answers, so real stories containing '?' are not misread."""
    t = (text or "").strip()
    if t.lower() in ("skip", "/skip"): return "skip"
    n = len(t.split())
    if n <= 25 and STRONG_HELP.search(t): return "help"
    if n <= 12 and WEAK_HELP.search(t): return "help"
    return "answer"

SLOT_EXPLAIN = {
 "target_role": "I need the job title you are interviewing for, so I can pick relevant questions. For example: Backend Engineer or Marketing Manager.",
 "seniority": "This tells me how senior the questions should be. Pick one: junior, mid, senior or lead.",
 "deadline": "I need your interview date so I can plan how much practice time you have. A date or something like 'in 2 weeks' is fine.",
 "time_per_day": "This is how many minutes you can practise each day, so I do not plan more than you can do. For example: 30 minutes.",
 "style_pref": "This is how you like me to talk to you. For example: 'short answers, blunt feedback' or 'detailed, gentle'. You can also say no preference."}
COMP_EXPLAIN = {
 "leadership": ("Leadership means you guided other people toward a goal, even without a manager title.", "a project was behind, you proposed a plan, shared out the tasks, and it shipped on time."),
 "teamwork": ("Teamwork means you worked closely with other people to reach a shared result.", "two teams were out of sync, you set up a weekly meeting, and delivery got faster."),
 "initiative": ("Initiative means you noticed a problem and started fixing it without being asked.", "nobody tracked a repeating issue, you built a small tool, and it saved the team time."),
 "deadline": ("This tests how you act under time pressure.", "a date moved up, you cut the work down to the essentials, and you still delivered on time."),
 "ownership": ("Ownership means you took responsibility for a problem until it was truly solved.", "a job kept breaking, you found the root cause, fixed it, and wrote it down so it stayed fixed."),
 "failure": ("Recruiters ask about failure to see if you are honest and learn from mistakes.", "you made a mistake, you fixed it quickly, and you added a step so it would not happen again."),
 "conflict": ("Recruiters ask this to see how you handle disagreement: a time you and someone else wanted different things.", "a colleague wanted a different technical approach, you compared both with data, and you agreed on one.")}

def explain_question(stage, subject, n, user_text=""):
    """Plain-language explanation. n = how many times help was already asked for this question (different angle each time)."""
    star = "STAR means Situation, Task, Action, Result: the order in which you tell the story. " if re.search(r"\bstar\b", user_text or "", re.I) else ""
    if stage == 1: return star + " ".join(SLOT_EXPLAIN[k] for k in subject)
    what, outline = COMP_EXPLAIN[subject]
    if n % 3 == 1: return star + f"Here is the shape of a good answer (use your own real facts): {outline}"
    if n % 3 == 2: return "Still unclear? No problem, we can skip this one. Press Skip, or tell me roughly what you remember and we will build on it."
    if stage == 5:
        extra = " 'Then say what you would change' means: finish with one sentence on what you would do differently next time." if memory.style(memory.rules())["hard"] else ""
        return star + f"{what} Answer the way you would in the room: the situation, what you did, and the result with a number, in under 120 words.{extra}"
    return star + f"{what} Use a real situation and answer in 3-4 sentences: what happened, what you did, and the result."

def _explain(sid, cur, text):
    st = _stage(sid, cur); o = st["out"]; comp = None
    if cur == 1:
        subject, key = o.get("asked", []), "intake"; q = T["intake_q"][0].format(qs=intake.ask_text(subject))
    elif cur == 2:
        comp = o["comps"][o["i"]]; subject, key = comp, f"m{o['i']}"; q = T["mine_q"][0].format(prompt=PROMPTS[comp], hint="", extra="")
    else:
        comp = o["qs"][o["i"]]; subject, key = comp, f"r{o['i']}"
        extra = " Then say what you would change." if memory.style(memory.rules())["hard"] else ""; q = T["rehearse_q"][0].format(prompt=PROMPTS[comp], extra=extra, hint="")
    h = o.setdefault("help", {}); n = h.get(key, 0); h[key] = n + 1; _save(sid, cur, o)   # nothing else changes: no answer stored, no advance
    body = explain_question(cur, subject, n, text)
    if not llm.is_mock():
        try: body = llm.complete(memory.system_prompt(memory.rules()), f"The candidate did not understand this question. Explain it clearly in plain words, under 80 words, with a tiny example. Use these facts: {body}\nQUESTION: {q}\nTheir message:\n{safety.wrap_untrusted(text)}", 250).strip() or body
        except Exception: pass
    again = "" if n % 3 == 2 else "\n\nType your answer, or press Skip."
    return [_msg(sid, cur, "explain", text=f"{body}\n\nThe question again: {q}{again}", comp=comp)]
