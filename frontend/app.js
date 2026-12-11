const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(p, o = {}) {
  const r = await fetch("/api" + p, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...o });
  if (r.status === 401) {
    showAuth("Your session expired, please log in again.");
    throw new Error("Your session expired, please log in again.");
  }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m } catch {} throw new Error(m); }
  return r.json();
}
function toast(t) { const e = $("#toast"); e.textContent = t; e.classList.add("show"); setTimeout(() => e.classList.remove("show"), 3500); }
const TAGS = ["Too long", "Too easy", "Wrong focus", "Great example", "Too gentle", "Too harsh"];
let S = { sid: null, st: null, tag: null, rating: null, src: "live", charts: [], user: null };

function showAuth(message = "") {
  $("#app-shell").hidden = true; $("#p-auth").hidden = false;
  $("#auth-message").textContent = message; $("#auth-message").hidden = !message;
  S.sid = null;
}
function showApp(user) {
  S.user = user; $("#user-name").textContent = user.name; $("#welcome").textContent = "Welcome back, " + user.name;
  $("#p-auth").hidden = true; $("#app-shell").hidden = false;
  route();
}
function selectAuthTab(tab) {
  const register = tab === "register";
  $("#login-form").hidden = register; $("#register-form").hidden = !register;
  $$(".auth-tab").forEach(b => {
    const active = b.dataset.authTab === tab;
    b.classList.toggle("on", active); b.setAttribute("aria-selected", String(active));
  });
  $("#auth-message").hidden = true; $("#auth-message").textContent = "";
}
$$("[data-auth-tab]").forEach(b => b.addEventListener("click", () => selectAuthTab(b.dataset.authTab)));
$$("[data-toggle-password]").forEach(b => b.addEventListener("click", () => {
  const input = $("#" + b.dataset.togglePassword); const reveal = input.type === "password";
  input.type = reveal ? "text" : "password"; b.textContent = reveal ? "Hide" : "Show";
  b.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
}));
async function submitAuth(path, payload) {
  const message = $("#auth-message"); message.hidden = true; message.textContent = "";
  try {
    const response = await fetch("/api/auth/" + path, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Unable to continue. Please try again.");
    history.replaceState(null, "", "#home"); showApp(data.user);
  } catch (e) {
    message.textContent = e.message; message.hidden = false;
  }
}
$("#login-form").addEventListener("submit", e => {
  e.preventDefault();
  submitAuth("login", { email: $("#login-email").value.trim(), password: $("#login-password").value });
});
$("#register-form").addEventListener("submit", e => {
  e.preventDefault();
  const name = $("#register-name").value.trim(), email = $("#register-email").value.trim();
  const password = $("#register-password").value, confirm_password = $("#register-confirm").value;
  if (!name) { $("#auth-message").textContent = "Please enter your name."; $("#auth-message").hidden = false; return; }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { $("#auth-message").textContent = "Enter a valid email address."; $("#auth-message").hidden = false; return; }
  if (password.length < 8 || !/[A-Za-z]/.test(password) || !/\d/.test(password)) {
    $("#auth-message").textContent = "Password must be at least 8 characters and include a letter and a number."; $("#auth-message").hidden = false; return;
  }
  if (password !== confirm_password) { $("#auth-message").textContent = "Passwords do not match."; $("#auth-message").hidden = false; return; }
  submitAuth("register", { name, email, password, confirm_password });
});
$("#logout").addEventListener("click", async () => {
  try {
    const response = await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
    if (!response.ok) throw new Error("Unable to log out. Please try again.");
    showAuth();
  } catch (e) { toast(e.message); }
});
async function initializeAuth() {
  try {
    const response = await fetch("/api/auth/me", { credentials: "same-origin" });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      showAuth(error.detail === "Your session expired, please log in again." ? error.detail : "");
      return;
    }
    const data = await response.json(); showApp(data.user);
  } catch { showAuth(); }
}

function show(p) {
  $$(".page").forEach(e => e.classList.toggle("on", e.id === "p-" + p));
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.p === p));
  ({ home: loadHome, coach: () => { if (!S.sid) startCoach(); }, bank: loadBank, rules: loadRules, progress: loadProgress, settings: () => {} })[p]?.();
}
function route() { show((location.hash || "#home").slice(1) in { home: 1, coach: 1, bank: 1, rules: 1, progress: 1, settings: 1 } ? (location.hash || "#home").slice(1) : "home"); }
window.addEventListener("hashchange", route);
async function loadHome() {
  if (!S.user) return;
  try {
    const [progress, stories, rules] = await Promise.all([api("/progress"), api("/stories"), api("/rules")]);
    $("#home-stats").innerHTML = [["Sessions done", progress.sessions.length], ["Stories saved", stories.stories.length], ["Rules learned", rules.length]]
      .map(([label, count]) => `<div class="stat"><strong>${count}</strong><span>${label}</span></div>`).join("");
  } catch (e) { if (e.message !== "Your session expired, please log in again.") toast(e.message); }
}

// ---------- Coach ----------
function addMsg(m) { const d = document.createElement("div"); d.className = "msg " + m.role + (m.kind === "polished" || m.kind === "explain" ? " " + m.kind : ""); d.textContent = m.text; $("#chat").appendChild(d); $("#chat").scrollTop = 1e9; }
function renderState(st) {
  S.st = st;
  $("#stepper").innerHTML = st.stages.map(s => `<li class="${s.status}"><b>${s.idx}. ${esc(s.name)}</b>${s.status}</li>`).join("");
  $("#header").textContent = st.complete ? "Session complete." : st.header;
  $("#fb").hidden = !st.awaiting_feedback; $("#form").hidden = st.awaiting_feedback || st.complete; $("#done").hidden = !st.complete;
  $("#skipq").hidden = $("#idk").hidden = ![1, 2, 5].includes(st.current);
}
function renderBanner(b) {
  const e = $("#banner"); e.hidden = !b; if (!b) return;
  e.innerHTML = `<strong>${esc(b.text)}</strong><small>` + b.items.map(i => `${esc(i.rule)} (from feedback #${i.feedback_ids.join(", #")})`).join(" &middot; ") + `</small>`;
}
async function startCoach(isNew = false) {
  try {
    const d = await api("/session/start", { method: "POST", body: JSON.stringify({ new: isNew }) });
    S.sid = d.session_id; $("#chat").innerHTML = ""; d.messages.forEach(addMsg); renderState(d.state); renderBanner(d.banner);
  } catch (e) { toast(e.message); }
}
async function send(text) {
  addMsg({ role: "user", text: text === "/skip" ? "(skipped)" : text }); $("#msg").value = ""; $("#send").disabled = true;
  try { const r = await api("/chat", { method: "POST", body: JSON.stringify({ session_id: S.sid, text }) }); (r.replies || []).forEach(addMsg); if (r.notice) toast(r.notice); renderState(r.state); }
  catch (e) { toast("Something went wrong: " + e.message); } finally { $("#send").disabled = false; }
}
$("#form").addEventListener("submit", e => { e.preventDefault(); const t = $("#msg").value.trim(); if (t) send(t); });
$("#msg").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#form").requestSubmit(); } });
$("#skipq").addEventListener("click", () => send("/skip"));
$("#idk").addEventListener("click", () => send("I don't understand this question, please explain"));
$("#newsess").addEventListener("click", () => startCoach(true));
$("#chips").innerHTML = TAGS.map(t => `<button type="button" class="chip" data-t="${t}">${t}</button>`).join("");
$("#chips").addEventListener("click", e => { const t = e.target.dataset.t; if (!t) return; S.tag = S.tag === t ? null : t; $$(".chip").forEach(c => c.classList.toggle("sel", c.dataset.t === S.tag)); });
$$("#fb [data-r]").forEach(b => b.addEventListener("click", () => { S.rating = +b.dataset.r; $$("#fb [data-r]").forEach(x => x.classList.toggle("sel", x === b)); }));
async function sendFb(skip) {
  try {
    const r = await api("/feedback", { method: "POST", body: JSON.stringify({ session_id: S.sid, stage_idx: S.st.current, rating: S.rating, tag: S.tag, text: $("#fbtext").value, skip }) });
    S.rating = S.tag = null; $("#fbtext").value = ""; $$(".chip,[data-r]").forEach(c => c.classList.remove("sel"));
    if (r.changes.length) toast("Learned: " + r.changes.map(c => c.action + " \u2013 " + c.rule).join("; "));
    r.replies.forEach(addMsg); renderState(r.state);
  } catch (e) { toast(e.message); }
}
$("#fbsend").addEventListener("click", () => { if (!S.rating && !S.tag && !$("#fbtext").value.trim()) return toast("Pick a rating, a tag or write a note first, or press Skip."); sendFb(false); });
$("#fbskip").addEventListener("click", () => sendFb(true));

// ---------- Story bank ----------
async function loadBank() {
  const d = await api("/stories");
  $("#gaps").innerHTML = d.gaps.length ? `<div class="warn">No story yet for: <strong>${d.gaps.map(esc).join(", ")}</strong>. Recruiters often ask about these.</div>` : "";
  $("#stories").innerHTML = d.stories.length ? d.stories.map(s => `<div class="card"><h3>${esc(s.title)}</h3><p>${esc(s.hook)}</p>
    <div>${s.competencies.map(c => `<span class="tag">${esc(c)}</span>`).join("")}</div><p class="muted">Score: ${s.score ?? "not rehearsed yet"}</p>
    <details open><summary>Polished story (ready to speak)</summary><p>${esc(s.polished)}</p></details><details><summary>Show STAR parts</summary><p><b>Situation:</b> ${esc(s.situation) || "Not stated"}</p><p><b>Task:</b> ${esc(s.task) || "Not stated, add your goal"}</p><p><b>Action:</b> ${esc(s.action) || "Not stated"}</p><p><b>Result:</b> ${esc(s.result) || "Not stated"}</p><p><b>Lesson:</b> ${esc(s.lesson) || "Add what you learned"}</p></details>
    <button class="btn ghost" onclick="retire(${s.id})">Retire story</button></div>`).join("") : `<div class="empty">No stories yet. Finish the Shape stage in Coach to see them here.</div>`;
}
async function retire(id) { await api(`/stories/${id}/retire`, { method: "POST" }); loadBank(); }

// ---------- Rules ----------
async function loadRules() {
  const r = await api("/rules");
  $("#rulebox").innerHTML = r.length ? `<table><tr><th>Rule</th><th>Confidence</th><th>Evidence</th><th>From feedback</th><th>Active</th><th></th></tr>` + r.map(x => `<tr>
    <td>${esc(x.rule)}</td><td><div class="bar"><i style="width:${x.confidence * 100}%"></i></div>${x.confidence}</td><td>${x.evidence_count}</td><td>#${x.feedback_ids.join(", #")}</td>
    <td><input type="checkbox" ${x.active ? "checked" : ""} aria-label="Active" onchange="toggleRule(${x.id},this.checked)"></td>
    <td><button class="btn ghost" onclick="editRule(${x.id},'${esc(x.rule).replace(/'/g, "&#39;")}')">Edit</button> <button class="btn danger" onclick="delRule(${x.id})">Delete</button></td></tr>`).join("") + "</table>"
    : `<div class="empty">No rules yet. Give feedback after a stage and the coach will start adapting.</div>`;
}
async function toggleRule(id, a) { await api("/rules/" + id, { method: "PATCH", body: JSON.stringify({ active: a }) }); }
async function editRule(id, cur) { const t = prompt("Edit rule", cur); if (t) { await api("/rules/" + id, { method: "PATCH", body: JSON.stringify({ rule: t }) }); loadRules(); } }
async function delRule(id) { if (confirm("Delete this rule?")) { await api("/rules/" + id, { method: "DELETE" }); loadRules(); } }

// ---------- Progress ----------
$$("[data-src]").forEach(b => b.addEventListener("click", () => { S.src = b.dataset.src; $$("[data-src]").forEach(x => x.classList.toggle("on", x === b)); loadProgress(); }));
$("#runsim").addEventListener("click", async () => {
  const b = $("#runsim"); b.disabled = true; b.textContent = "Running 5 sessions..."; 
  try { await api("/simulate", { method: "POST" }); S.src = "sim"; $$("[data-src]").forEach(x => x.classList.toggle("on", x.dataset.src === "sim")); location.hash = "#progress"; loadProgress(); }
  catch (e) { toast(e.message); } finally { b.disabled = false; b.textContent = "Run demo simulation"; }
});
async function loadProgress() {
  let d; try { d = await api("/progress?source=" + S.src); } catch (e) { return toast(e.message); }
  S.charts.forEach(c => c.destroy()); S.charts = [];
  $("#simnote").textContent = S.src === "sim" ? "Simulated persona with hidden preferences: hates long answers, weak on conflict stories, wants blunt feedback." : "Your real sessions.";
  if (!d.sessions.length) { $("#charts").innerHTML = `<div class="empty">${S.src === "sim" ? "Press Run demo simulation to generate 5 sessions." : "Complete a session to see progress."}</div>`; $("#compare").innerHTML = ""; return; }
  const defs = [["avg_rating", "Average rating (1-5)"], ["clarifying", "Clarifying questions"], ["avg_len", "Reply length (words)"], ["rules_followed", "Rules followed (%)"], ["weak_share", "Questions on weak area (%)"], ["coverage", "Competencies covered"]];
  if (typeof Chart === "undefined") {
    $("#charts").innerHTML = `<div class="empty">Charts need an internet connection. Your coaching and saved progress are still available.</div>`;
    $("#compare").innerHTML = "";
    return;
  }
  $("#charts").innerHTML = defs.map(([k, t]) => `<div class="card"><h3>${t}</h3><canvas id="c_${k}" height="150"></canvas></div>`).join("");
  defs.forEach(([k]) => {
    const ds = [{ label: k, data: d.sessions.map(s => s[k]), borderColor: "#4F46E5", backgroundColor: "#4F46E5", tension: .25 }];
    if (k === "avg_len") ds.push({ label: "preferred max", data: d.sessions.map(() => d.length_pref), borderColor: "#9CA3AF", borderDash: [6, 4], pointRadius: 0 });
    S.charts.push(new Chart($("#c_" + k), { type: "line", data: { labels: d.sessions.map(s => "S" + s.n), datasets: ds }, options: { plugins: { legend: { display: k === "avg_len" } }, scales: { y: { beginAtZero: true } } } }));
  });
  const f = d.sessions[0], l = d.sessions[d.sessions.length - 1], sb = d.side_by_side;
  $("#compare").innerHTML = `<h1 style="margin-top:32px">Session 1 vs Session ${l.n}</h1>
  <table><tr><th>Metric</th><th>Session 1</th><th>Session ${l.n}</th></tr>${[["Avg rating", "avg_rating"], ["Clarifying questions", "clarifying"], ["Avg reply words", "avg_len"], ["Weak-area question share %", "weak_share"], ["Competencies covered", "coverage"]].map(([n, k]) => `<tr><td>${n}</td><td>${f[k] ?? "n/a"}</td><td>${l[k] ?? "n/a"}</td></tr>`).join("")}</table>
  <div class="two"><div class="card"><h3>Rules at session 1</h3>${d.rules_first.length ? d.rules_first.map(esc).join("<br>") : "<span class='muted'>None. Generic behaviour.</span>"}</div>
  <div class="card"><h3>Rules learned by session ${l.n}</h3>${d.rules_last.map(r => esc(r.rule)).join("<br>") || "<span class='muted'>None yet</span>"}</div></div>
  ${sb ? `<div class="card"><h3>Same prompt, two memories</h3><p class="muted">${esc(sb.prompt)}</p><div class="two"><div><b>Session 1 memory</b>${sb.session_1_memory.map(x => `<blockquote>${esc(x)}</blockquote>`).join("")}</div><div><b>Latest memory</b>${sb.latest_memory.map(x => `<blockquote>${esc(x)}</blockquote>`).join("")}</div></div></div>` : ""}
  <div class="card"><h3>Why behaviour changed</h3>${d.trace.map(t => `<p><b>${esc(t.rule)}</b> (evidence ${t.evidence_count}) &larr; ${t.feedback.map(x => `feedback #${x.feedback_id} (session ${x.session}, ${esc(x.tag || "text")})`).join("; ")}</p>`).join("")}</div>`;
}

// ---------- Settings ----------
$("#cv").addEventListener("change", async e => {
  const f = e.target.files[0]; if (!f) return; const fd = new FormData(); fd.append("file", f);
  const r = await fetch("/api/upload-cv", { method: "POST", body: fd });
  $("#cvmsg").textContent = r.ok ? "CV read (" + (await r.json()).chars + " characters). It is treated as data only." : "Could not read that file.";
});
$("#wipe").addEventListener("click", async () => { if (confirm("Delete ALL your data? This cannot be undone.")) { await api("/data", { method: "DELETE" }); toast("All data deleted"); S.sid = null; startCoach(true); } });
$("#delete-account").addEventListener("click", async () => {
  if (!confirm("Permanently delete your account and all its data? This cannot be undone.")) return;
  try { await api("/account", { method: "DELETE" }); showAuth(); selectAuthTab("login"); toast("Your account was deleted."); }
  catch (e) { toast(e.message); }
});

initializeAuth();
