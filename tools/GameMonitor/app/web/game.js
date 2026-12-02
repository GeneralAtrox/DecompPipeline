"use strict";
// Game Monitor, slice 1: the game page. Eight steps, read only; start buttons are shown but cannot be pressed yet.
// Nearest existing: mockup/steps.js (the real page has no run state to draw, so it is much smaller).

function gamePage() {
  const g = game(S.id);
  if (!g) return `<h1>Overview</h1><div class="note">That game is not listed.</div>`;
  const i = S.sel, st = STEPS[i], c = consoleOf(g.console);
  const steps = STEPS.map((s, k) => `<button class="${k === i ? "on" : ""}"${at("step", {i: k})}>${k + 1}. ${esc(s.n)}<small>${k === 4 ? openFor(q => q.gid === g.id) + " open" : stText(g.id, k)}</small></button>`).join("");
  return `<div class="row" style="justify-content:space-between"><div><h1>${esc(g.name)}</h1>
    <div class="mu">${c ? `<button class="lk"${at("opencon", {id: c.name})}>${esc(g.console)}</button>` : esc(g.console)}</div></div>
    <button class="b sm"${at("xadd", {gid: g.id, step: i === 4 ? "" : i})}>Add a task</button></div>
  <div class="next">${nextLine(g)}</div>
  ${autoBox(g)}
  ${(con => `<div class="pipe${con ? " con" : ""}"><div class="steps">${steps}</div><div class="card">${stepBody(g, i, st)}</div>${con}</div>`)(conBox(g, i))}
  <div class="card"><h2>Recorded in the game's progress file</h2>${progressBox(g)}</div>
  ${det(gameDet(g))}`;
}

function stepBody(g, i, st) {
  if (i === 4) {
    const its = S.queue.filter(q => q.gid === g.id && openQ(q));
    return `<h2>${st.n}</h2><div class="gloss">${st.does}</div>${its.length ? `<ul class="cl">${its.slice(0, 8).map(q => `<li>${esc(q.text.slice(0, 90))}</li>`).join("")}</ul>
      <button class="lk"${at("qgame", {id: g.id})}>Open the fix queue for this game${its.length > 8 ? " (" + its.length + ")" : ""}</button>` : "<div>Nothing on the fix queue for this game.</div>"}`;
  }
  return `<h2>${i + 1}. ${esc(st.n)}</h2>${contBtn(g, i)}<div class="gloss">${esc(st.does)}</div>
  ${stateBox(g, i)}
  ${st.see.length ? `<h3>What you should see</h3><ul class="cl">${st.see.map(s => `<li>${esc(s)}</li>`).join("")}</ul>` : ""}
  ${RUNSTEPS.includes(i) ? `<div style="margin-top:8px">${runBody(g, i)}</div>` : `<div class="row" style="margin-top:8px"><button class="b pri" disabled>${esc(st.lab)}</button><span class="mu">Not built yet</span></div>`}
  ${i === 2 ? automapBox(g) : ""}
`;
}

const stText = (gid, i) => { const s = stOf(gid, i); return s ? SLAB[s.state] + (s.by === "files" ? " *" : "") : NOREC; };
function nextLine(g) {
  const n = nextStep(g.id);
  if (!n) return "<b>Next:</b> every step is recorded as done.";
  const s = n.st, nm = (n.i + 1) + ". " + esc(STEPS[n.i].n);
  return `<b>Next:</b> ${nm}: ${s ? SLAB[s.state] + (s.by === "you" ? "" : " (" + FROMFILES + ")") + (s.say ? ". " + esc(s.say) : "") : NOREC + ". Nothing records this step for the game, so say below where it stands."}`;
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
