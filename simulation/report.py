"""Writes report.md and chart PNGs (if matplotlib is installed) from results.json data."""
import os

def generate(res, outdir):
    os.makedirs(outdir, exist_ok=True); s = res["sessions"]
    md = ["# Session 1 vs Session %d\n" % len(s), "| Session | Avg rating | Clarifying Qs | Avg reply words | Rules followed % | Weak-area share % | Competencies covered |", "|---|---|---|---|---|---|---|"]
    for r in s: md.append(f"| {r['n']} | {r['avg_rating'] and round(r['avg_rating'],2)} | {r['clarifying']} | {r['avg_len']} | {r['rules_followed']} | {r['weak_share']} | {r['coverage']} |")
    md += ["", "## Rules at session 1 start", *([f"- {r}" for r in res["rules_first"]] or ["- (none)"]), "", "## Rules learned by the end", *(f"- {r['rule']} (confidence {r['confidence']})" for r in res["rules_last"])]
    md += ["", "## Trace: why behaviour changed"]
    for t in res["trace"]:
        md.append(f"- **{t['rule']}** (evidence {t['evidence_count']}): " + "; ".join(f"feedback #{f['feedback_id']} (session {f['session']}, {f['tag'] or 'text'})" for f in t["feedback"]))
    sb = res.get("side_by_side")
    if sb: md += ["", "## Same prompt, two memories", f"_{sb['prompt']}_", "", "**Session-1 memory**", *(f"> {x}" for x in sb["session_1_memory"]), "", "**Latest memory**", *(f"> {x}" for x in sb["latest_memory"])]
    open(os.path.join(outdir, "report.md"), "w", encoding="utf-8").write("\n".join(md))
    try:
        import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    except ImportError: return
    x = [r["n"] for r in s]
    for key, title in (("avg_rating", "Average rating (1-5)"), ("clarifying", "Clarifying questions"), ("avg_len", "Avg reply length (words)"), ("rules_followed", "Rules followed (%)"), ("weak_share", "Questions on weak area (%)"), ("coverage", "Competencies covered")):
        fig, ax = plt.subplots(figsize=(4, 3)); ax.plot(x, [r[key] if r[key] is not None else float("nan") for r in s], marker="o", color="#4F46E5")
        if key == "avg_len": ax.axhline(res["length_pref"], ls="--", color="#999", label="preferred max"); ax.legend()
        ax.set_title(title); ax.set_xlabel("Session"); ax.set_xticks(x); fig.tight_layout(); fig.savefig(os.path.join(outdir, f"{key}.png"), dpi=120); plt.close(fig)
