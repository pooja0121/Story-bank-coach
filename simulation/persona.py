"""Simulated user with HIDDEN preferences: hates long answers, weak on conflict stories, wants blunt feedback."""
class Persona:
    name, weak, max_words = "Asha", "conflict", 26
    profile = {"target_role": "Backend Engineer", "seniority": "mid", "deadline": "2026-12-31", "time_per_day": "30 minutes", "style_pref": "no preference"}
    stories = {
     "leadership": "Our payment system migration was behind and the team was unsure of the plan. I was asked to run the project. I split it into phases and held a short daily sync. Downtime fell 40% and we finished two weeks early.",
     "teamwork": "Support and engineering kept blaming each other for slow ticket handling. I set up a shared dashboard and a weekly review. Average resolution time dropped 25% in a month.",
     "initiative": "Nobody was tracking flaky tests in our CI. I wrote a small script that ranked them by failure rate. The team fixed the top ten and CI time dropped 30%.",
     "deadline": "A client demo was moved up by a week. I cut scope to the three must-have features and worked with QA daily. We demoed on the new date with zero blockers.",
     "ownership": "Our nightly report job broke every few weeks. I took the problem on myself, traced it to a bad retry setting, and wrote a runbook. Failures dropped to zero over the next quarter.",
     "failure": "I shipped a config change without a review. It took the checkout page down for a short time. I rolled it back and wrote the postmortem. We added a mandatory review rule.",
     "conflict": ["My senior colleague wanted to rewrite the API while I wanted to fix it step by step. I asked for a one-week spike so we could compare both with data. The data favoured fixing it step by step and we agreed. We shipped in half the time.",
                  "Design and I clashed over a launch date. I suggested shipping the core flow first. We agreed and launched on time with 90% of the polish."]}
    def __init__(self): self.conflict_used = 0
    def answer_intake(self, asked): return "; ".join(self.profile[k] for k in asked)
    def answer_experience(self, comp):
        s = self.stories[comp]
        if isinstance(s, list): s = s[self.conflict_used % len(s)]; self.conflict_used += 1
        return s
    def answer_rehearse(self, comp):
        s = self.stories[comp]; return s[0] if isinstance(s, list) else s
    def feedback(self, stats):
        """Returns (rating, tag, text) consistent with the hidden preferences."""
        rating, issues = 5, []
        if stats["avg_words"] > self.max_words: rating -= 2; issues.append(("Too long", ""))
        if stats["stage"] in ("Mine", "Rehearse") and self.weak not in stats["comps"] and not (stats["stage"] == "Mine" and self.conflict_used >= 2):
            rating -= 1; issues.append(("Wrong focus", "I struggle with conflict stories. Ask me more conflict prompts."))
        if stats["stage"] == "Rehearse" and stats["praise"]: rating -= 1; issues.append(("Too gentle", "Be blunt, no praise."))
        tag, text = issues[0] if issues else ("Great example", "")
        return rating, tag, text
