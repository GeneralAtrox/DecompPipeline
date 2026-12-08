"use strict";
// Game Monitor: the game page. One card says what to do now; the route is a strip; everything else is in three closed sections.
// Nearest existing: the previous version of this file (a step list, a card per step and several always-open boxes).

const BESPOKE = [2, 5, 6, 7];  // steps with a guided card of their own (boot, playtest, 60 fps, release): run.js, playtest.js, release.js
const addMore = h => { if (S.more) S.more.push(h); return ""; };  // a guide's secondary parts, drawn under More options
const dt = (k, title, html) => html ? `<details class="gd" data-k="${k}"${S.open[k] ? " open" : ""}><summary>${title}</summary>${html}</details>` : "";
document.addEventListener("toggle", e => { const k = e.target.dataset && e.target.dataset.k; if (k) S.open[k] = e.target.open; }, true);

function gamePage() {
  const g = game(S.id);
  if (!g) return `<h1>Overview</h1><div class="note">That game is not listed.</div>`;
  const n = nextStep(g.id);
  if (S.follow) S.sel = n ? n.i : 7;
  const i = S.sel, c = consoleOf(g.console), r = RUNSTEPS.includes(i) ? S.run[rkey(g.id, i)] : null;
  S.more = [];  // what a step's guide puts under More options
  S.collect = [];  // every "Details (for agents)" made below is gathered into the For agents section
  try {
    const card = nowCard(g, i, n), auto = autoBox(g), top = i === 1 && r ? rawcTop(g, r) : i === 3 && r ? nativTop(g, r) : "";
    const more = auto + top + S.more.join("") + (i === 2 ? automapBox(g) : "") + (i === 4 ? "" : `<h3>Where this step stands</h3>${stateBox(g, i)}`);
    const logs = (k => k ? `<div class="logw">${k}</div>` : "")(conBox(g, i)) + timesBox(g);
    const found = S.collect.join(""), strip = routeStrip(g, i, n);
    S.collect = null; S.more = null;
    return `<div class="row" style="justify-content:space-between"><div><h1>${esc(g.name)}</h1>
      <div class="mu">${c ? `<button class="lk"${at("opencon", {id: c.name})}>${esc(g.console)}</button>` : esc(g.console)}</div></div>
      <button class="b sm"${at("xadd", {gid: g.id, step: i === 4 ? "" : i})}>Add a task</button></div>
    ${autoLive(g)}${card}${strip}
    ${dt("more", "More options", more)}${dt("logs", "Log and times", logs)}
    ${dt("agents", "For agents", found + `<h3>Where the game lives</h3>${gameDet(g)}<h3>Recorded in the game's progress file</h3>${progressBox(g)}`)}`;
  } finally { S.collect = null; S.more = null; }
}

// The one card: what to do now for the step being looked at.
function nowCard(g, i, n) {
  const st = STEPS[i], r = RUNSTEPS.includes(i) ? S.run[rkey(g.id, i)] : null;
  const prev = r && (r.times || []).filter(t => t.step === i && t.state === "finished").sort((a, b) => b.started - a.started)[0];
  const label = !n ? "Every step is recorded as done" : n.i === i ? "What to do now" : "You are looking at another step";
  S.see = null;  // a guided step sets what he will see for the stage he is at
  const body = nowBody(g, i), see = S.see || st.see;
  return `<div class="card now">${doneBanner(g, i)}<div class="mu">${label}</div><h2>Step ${i + 1} of 8: ${esc(st.n)}</h2><div class="gloss">${esc(st.does)}</div>
   ${prev ? `<div class="mu">Last time it took about ${dur(prev.secs)} on ${esc(prev.machine)}.</div>` : ""}
   ${body}
   ${see.length ? `<h3>When it finishes you will see</h3><ul class="cl">${see.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>`;
}

function nowBody(g, i) {
  if (i === 4) {
    const its = S.queue.filter(q => q.gid === g.id && openQ(q));
    return its.length ? `<ul class="cl">${its.slice(0, 8).map(q => `<li>${esc(q.text.slice(0, 90))}</li>`).join("")}</ul>
      <button class="lk"${at("qgame", {id: g.id})}>Open the fix queue for this game${its.length > 8 ? " (" + its.length + ")" : ""}</button>` : "<div>Nothing on the fix queue for this game.</div>";
  }
  if (!RUNSTEPS.includes(i)) return `<div class="row"><button class="b pri" disabled>${esc(STEPS[i].lab)}</button><span class="mu">Not built yet</span></div>`;
  ensureRun(g.id, i);
  const r = S.run[rkey(g.id, i)];
  if (!r) return `<div class="mu">Reading this game's files…</div>`;
  const [mv, only] = moveBox(g, r, i);  // moving the working files (move.js): while it runs, that is all the card shows
  if (only) return mv;
  if (BESPOKE.includes(i)) return mv + contBtn(g, i) + (r.active ? runStrip(g, r.active, i) : [null, null, bootGuide, null, null, playGuide, timeGuide, relGuide][i](g, r));
  return mv + (i === 1 ? estLine(r) : "") + stepBody(g, i, r);
}

// Step 2 only: how long the whole pass takes (the onboarding's own estimate) and how long one press runs.
function estLine(r) {
  const e = r.est;
  if (!e || (r.chain && r.chain.on)) return "";
  const hrs = e.hi >= 1.5, f = x => hrs ? Math.round(x) : Math.max(1, Math.round(x * 60)), u = x => hrs ? (f(x) === 1 ? "hour" : "hours") : (f(x) === 1 ? "minute" : "minutes");
  const ps = r.picks || [], cur = ps.find(p => p.m === S.rn.m && p.ok) || ps.find(p => p.ok), secs = cur && (r.limits || {})[cur.m], mins = secs ? Math.round(secs / 60) : e.press_min;  // the limit the start path really gives the run
  return `<div style="margin:6px 0">About ${f(e.hours)} ${u(e.hours)} in all${e.machine ? " on " + esc(e.machine) : ""} (estimate: ${f(e.lo)} to ${f(e.hi)}). ${r.mode === "hand" ? "A press runs for up to about " + mins + " minutes." : "Press once: it carries on by itself until it is finished, and Stop ends it."}</div>`;
}

function stepBody(g, i, r) {
  if (i === 1 && r.chain && r.chain.on) return chainBox(g, r);  // Raw C carries on by itself: one card, Stop is the only button
  if (r.active) return runStrip(g, r.active, i);
  const box = quiet => r.ok ? startBox(g, r, i, quiet) : offBox(g, r, i), last = r.last ? lastResult(g, r.last, i) : "";
  if (isDone(g, i)) return contBtn(g, i) + box() + last;
  if (r.last && lastFailed(r.last, i)) return last + (r.ok ? box(true) : `<div class="warn">${esc(r.why)}</div>`);
  if ((stOf(g.id, i) || {}).state === "failed") return `<div class="fail">This step is recorded as having gone wrong.</div>${failBox(g, "It is recorded as having gone wrong.", i)}${box(true)}`;
  return box() + last;
}

// The route: eight small steps in a row, each marked done / now / later / went wrong. A click looks at that step.
function routeStrip(g, i, n) {
  const mark = k => { if (k === 4) return ["q", openFor(q => q.gid === g.id) + " open"]; const s = stOf(g.id, k);
    const lv = liveOf(g.id, k); if (lv) return ["now", lv];  // a run is going: that, never the last result
    return s && s.state === "done" ? ["done", "done"] : s && s.state === "failed" ? ["bad", "went wrong"] : n && n.i === k ? ["now", "now"] : ["later", "later"]; };
  return `<div class="strip">${STEPS.map((s, k) => { const m = mark(k); return `<button class="sg ${m[0]}${k === i ? " on" : ""}"${at("step", {i: k})}><b>${k + 1}</b> ${esc(s.n)}<small>${m[1]}</small></button>`; }).join("")}</div>`;
}

// The state of one step, where it came from, and how he confirms or changes it. The evidence sits under Details.
function stateBox(g, i) {
  const s = stOf(g.id, i), opt = v => `<option value="${v}"${s && s.state === v ? " selected" : ""}>${SLAB[v]}</option>`;
  const ev = s && s.ev ? s.ev.map(e => `<div>${esc(e.what)} <span class="mu">(${esc(e.date)})</span><br><code>${esc(e.file)}</code></div>`).join("") : "";
  const conf = ((S.states[g.id] || {}).conflicts || []);
  return `<div class="kv"><span>State</span><span class="${s ? SCLS[s.state] : "n"}">${s ? SLAB[s.state] : NOREC}</span></div>
  ${s ? `<div class="mu">${s.by === "you" ? "Set by you" + (s.when ? " (" + esc(s.when) + ")" : "") : s.by === "run" ? "Set by a finished run (" + esc(s.when) + ")" : FROMFILES[0].toUpperCase() + FROMFILES.slice(1)}.</div>${s.say ? `<div>${esc(s.say)}</div>` : ""}` : `<div class="mu">Nothing in the game's files records this step.</div>`}
  <div class="row" style="margin-top:6px"><select id="stsel" style="width:auto">${s ? "" : `<option value="">Say where it stands</option>`}${["done", "part", "failed", "not started"].map(opt).join("")}</select>
   <button class="b sm pri"${at("stset", {g: g.id, i})}>${s && s.by === "files" ? "Confirm" : "Save"}</button>
   ${s && s.by === "you" ? `<button class="b sm"${at("stclear", {g: g.id, i})}>Go back to the files' answer</button>` : ""}</div>
  ${det((ev ? "<h3>Evidence</h3>" + ev : "<div>No evidence: nothing in the files records this step.</div>") + (conf.length ? "<h3>Files that disagree</h3>" + conf.map(c => `<div>${esc(c)}</div>`).join("") : ""))}`;
}

function progressBox(g) {
  const p = g.progress;
  if (!p) return `<div class="mu">This game has no progress notes, so nothing is recorded.</div>`;
  const kv = (k, v) => v ? `<div class="kv"><span>${k}</span><span>${esc(v)}</span></div>` : "";
  return `<div>${esc(plainLine(p))}</div>` + det(kv("Now", p.now) + kv("Next", p.next) + kv("Updated", p.updated) + `<div class="mu">These are the game's own notes. They do not say which of the eight steps is done.</div>`);
}
// One plain line from the game's notes: its first sentence when that has no hash, path, flag, file name or kit word; else only when they were updated.
function plainLine(p) {
  const s = String(p.now || "").split(/(?<=[.!?])\s/)[0].trim();
  const jargon = /\b[0-9a-f]{7,}\b|[\\/`_]|--|\.(py|exe|json|md|c|h|bat|ps1)\b|\b(judge|harness|ledger|oracle|census|stub|translator|nativiser|kit|VB|PASS|FAIL|U\d+)\b/i;
  return s && s.length <= 160 && !jargon.test(s) ? s + (p.updated ? " (" + p.updated + ")" : "") : p.updated ? "The game's notes were last updated " + p.updated + "." : "The game's notes have no date.";
}

function gameDet(g) {
  const loc = g.loc || {};
  const rows = Object.keys(loc).map(m => `<h3>${esc(m)}</h3>` + loc[m].map(e => `<div>${esc(e.what)}: <code>${esc(e.path)}</code></div>`).join("")).join("");
  return `<div>Game folder: <code>${esc(g.dir || "not found")}</code></div>${g.repo ? `<div>Repository: <code>${esc(g.repo)}</code></div>` : ""}
    <div>In the catalogue: ${g.catalogue ? "yes" : "no (found as a folder)"}</div>
    <div>LOCATIONS.md: ${g.locations ? `<code>${esc(g.locations)}</code>` : "none"}</div>${rows}`;
}
