"""Planner: the 5 stages, persisted as pending/active/done."""
from .. import db
STAGES = ["Intake", "Mine", "Shape", "Map", "Rehearse"]
NEXT = {1: "Answer the questions so I know your goal.", 2: "Tell me one real experience in 3-4 sentences.",
        3: "Review your shaped stories, then rate this stage.", 4: "Check your coverage and gaps, then rate this stage.",
        5: "Answer the mock question as you would in the interview."}
def create_stages(sid):
    for i, n in enumerate(STAGES, 1):
        db.ex("INSERT INTO stages(session_id,idx,name,status,output_json) VALUES(?,?,?,?,?)", (sid, i, n, "pending", "{}"))
def header(idx): return f"Stage {idx} of 5: {STAGES[idx-1]}. Next action: {NEXT[idx]}"
