"""Intake agent: a checklist of required slots; asks at most 2 questions at a time."""
import re
from .. import memory

SLOTS = [("target_role", "What role are you interviewing for?"),
         ("seniority", "What seniority level: junior, mid, senior or lead?"),
         ("deadline", "When is your interview?"),
         ("time_per_day", "How many minutes a day can you practise?"),
         ("style_pref", "Do you prefer short or long answers, blunt or gentle feedback?")]

def missing(profile): return [k for k, _ in SLOTS if not (profile.get(k) or "").strip()]
def ask_text(keys): return " ".join(q for k, q in SLOTS if k in keys)

def apply(asked, text):
    """Store the user's answer for the slots we just asked. 'skip' marks them skipped."""
    t = (text or "").strip()
    if t.lower() in ("/skip", "skip"):
        memory.update_profile(**{k: "skipped" for k in asked}); return
    parts = [p.strip() for p in re.split(r"[\n;]+", t) if p.strip()]
    if len(asked) == 1: memory.update_profile(**{asked[0]: t})
    elif len(parts) >= len(asked): memory.update_profile(**{k: parts[i] for i, k in enumerate(asked)})
    elif parts: memory.update_profile(**{asked[0]: parts[0]})   # second slot is asked again next turn
