"""Tools with an allow-list. Read tools run freely (and are logged); write tools need explicit approval."""
import os, json
from datetime import date, timedelta
from . import db, safety

READ_TOOLS = {"read_cv", "web_research"}
WRITE_TOOLS = {"export_markdown", "calendar_ics", "send_reminder"}

def _exports():
    d = os.path.join(os.path.dirname(db.path()), "exports", str(db.current_user_id()))
    os.makedirs(d, exist_ok=True)
    return d

def read_cv(path):
    if path.lower().endswith(".pdf"):
        from pypdf import PdfReader
        text = "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    else:
        text = open(path, encoding="utf-8", errors="ignore").read()
    return safety.sanitize(text)[:6000]

def web_research(company=""):
    return "Web research is a stub in this build. Plug a search API in here; results must be wrapped with safety.wrap_untrusted."

def export_markdown(**_):
    rows = db.q("SELECT * FROM stories WHERE retired=0 ORDER BY id")
    md = "# My Story Bank\n\n"
    for s in rows:
        md += f"## {s['title']}\n*Hook:* {s['hook'] or ''}\n\n- Situation: {s['situation']}\n- Task: {s['task']}\n- Action: {s['action']}\n- Result: {s['result']}\n- Tags: {s['competencies_json']}\n\n"
    p = os.path.join(_exports(), "story_bank.md"); open(p, "w", encoding="utf-8").write(md); return f"Wrote {p}"

def calendar_ics(minutes=30, **_):
    ev = ""
    for i in range(1, 6):
        d = (date.today() + timedelta(days=i)).strftime("%Y%m%d")
        ev += f"BEGIN:VEVENT\nUID:sbc-{d}@storybank\nDTSTART:{d}T180000\nDTEND:{d}T183000\nSUMMARY:Story practice ({minutes} min)\nEND:VEVENT\n"
    p = os.path.join(_exports(), "practice.ics")
    open(p, "w").write("BEGIN:VCALENDAR\nVERSION:2.0\n" + ev + "END:VCALENDAR\n"); return f"Wrote {p}"

def send_reminder(message="", **_):
    p = os.path.join(_exports(), "reminders.txt")  # stub: a real build would call an email API here
    open(p, "a", encoding="utf-8").write(message + "\n"); return f"Reminder saved to {p} (email sending is stubbed)"

def run_tool(name, args=None, confirmed=False, _log=True):
    args = args or {}
    if name not in READ_TOOLS | WRITE_TOOLS: raise PermissionError(f"Tool '{name}' is not on the allow-list")
    if name in WRITE_TOOLS and not confirmed: raise PermissionError(f"'{name}' writes data and needs user approval")
    out = globals()[name](**args)
    if _log and name in READ_TOOLS: safety.log(name, args, f"ok ({len(str(out))} chars)")
    return out
