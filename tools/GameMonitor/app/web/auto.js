"use strict";
// Game Monitor: automatic mode on the page - the Run panel and morning summary on each game, a summary card on the Overview, and his
// settings on the Machines page (machines for heavy work, stop after every step, agents, night limits). Data: /api/auto (gm_autoview.py).
// Nearest existing: agents.js (the agent parts of the Fix queue page, drawn into queue.js) - same idea: this file draws into game.js, main.js and machines.js.

S.auto = {}; S.autoAll = null; S.aset = null;
const MNAME = m => m === "Main laptop" ? "This laptop (the main one)" : m;
async function loadAuto(gid) { try { S.auto[gid] = await api("/api/auto?gid=" + encodeURIComponent(gid)); } catch (e) { S.auto[gid] = false; } }
async function loadAutoAll() { try { S.autoAll = await api("/api/auto"); if (!S.asetEdit) S.aset = S.autoAll.settings; } catch (e) { S.autoAll = false; } }
function needAll() { if (S.autoAll === null && !S.autoAllBusy) { S.autoAllBusy = 1; loadAutoAll().then(() => { S.autoAllBusy = 0; draw(); }); } }

const sumList = (h, xs, cls) => xs.length ? `<h3>${h} (${xs.length})</h3><ul class="cl ${cls || ""}">${xs.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
function summaryBox(s) {
  if (!s) return "";
  const any = s.passed.length + s.fixed.length + s.parked.length + s.waits.length + s.skipped.length;
  return `<h3>Summary${s.since ? " since " + esc(s.since) : ""}</h3>${any ? "" : `<div class="mu">Nothing has happened yet.</div>`}
   ${sumList("Waits for you", s.waits, "amber")}${sumList("Passed", s.passed)}${sumList("Fixed by an agent, the check passes", s.fixed)}
   ${sumList("Parked for you", s.parked)}${s.skipped.length ? `<div class="mu">${s.skipped.length} step${s.skipped.length === 1 ? " was" : "s were"} already done and skipped.</div>` : ""}
   ${s.stopped.length ? `<div class="mu">Last stop: ${esc(s.stopped[0])}</div>` : ""}`;
}

// One line (its Run button on it); the fix items, summary and events go under For agents.
function autoBox(g) {
  const a = S.auto[g.id];
  if (a === undefined && !S.autoBusy) { S.autoBusy = 1; loadAuto(g.id).then(() => { S.autoBusy = 0; if (S.view === "game") draw(); }); }
  if (!a) return "";
  const hand = a.running && !a.running.own, line = hand ? esc(runLine(a.running)) + " (you started it)." : a.on ? `Running: ${esc(a.now)}${a.machine && a.phase === "run" ? " on " + esc(MNAME(a.machine)) : ""}${a.phase === "fix" ? ", fixing what failed" : ""}${a.pause ? ". It stops after this step." : "."}`
    : a.done ? "The route is finished." : a.ask ? "Waits for you: " + esc(a.ask)
    : a.fresh ? "Goes through the steps by itself; it always stops for you at your playtest, Go live and Release."
    : (a.why === "step" ? "Stopped after a step, as your setting says." : a.why === "paused" ? "Paused." : a.why === "error" ? "Stopped on an error." : "Stopped.") + " Next: " + esc(a.now) + ".";
  const btn = hand ? "" : a.on ? `<button class="b"${at("apause", {g: g.id})}${a.pause ? " disabled" : ""}>Pause</button>` : a.done ? "" : `<button class="b pri"${at("arun", {g: g.id})}>${esc(a.button || "Run")}</button>`;
  const items = (a.items || []).length ? `<h3>Fix items of this step</h3><ul class="cl">${a.items.map(i => `<li><b>${esc(i.q)}</b> (${esc(i.pb)}): ${esc(i.phase)}${i.tried ? ", " + i.tried + " tr" + (i.tried === 1 ? "y" : "ies") + " so far" : ""}${i.why ? ": " + esc(i.why) : ""}</li>`).join("")}</ul>` : "";
  return `<div class="row" style="justify-content:space-between;margin:4px 0"><div><b>Automatic run</b>: ${line}</div><div>${btn}</div></div>
   ${det(items + summaryBox(a.summary) + ((a.events || []).map(e => `<div>${esc(e.when)}: ${esc(e.text)}</div>`).join("") || "No events yet."))}`;
}
// Shown above the card, whatever is open, while an automatic run is going.
const autoLive = g => { const a = S.auto[g.id]; return a && a.on ? `<div class="run"><b>An automatic run is going:</b> ${esc(a.now)}. Open More options to pause it.</div>` : ""; };

const runLine = x => `${x.what} running on ${x.machine} since ${hm(x.started)}`;
function busyHome() {  // one plain line per machine that is working for a game
  needAll();
  const b = (S.autoAll && S.autoAll.busy) || [];
  return b.length ? `<div class="card"><h2>Machines at work</h2>${b.map(x => `<div>${esc(x.line)} <button class="lk"${at("open", {id: x.gid})}>Open ${esc(x.game)}</button></div>`).join("")}
    <div class="mu">A machine takes one game at a time. Another game can start there when this one finishes.</div></div>` : "";
}

function autoHome() {
  needAll();
  const A2 = S.autoAll;
  if (!A2) return "";
  const gs = Object.values(A2.games || {}).filter(a => !a.fresh);
  if (!gs.length) return "";
  const row = a => { const g = game(a.gid), s = a.summary || {passed: [], fixed: [], parked: [], waits: []};
    return `<tr class="game"${at("open", {id: a.gid})}><td><b>${esc(g ? g.name : a.gid)}</b></td><td>${a.running && !a.running.own ? esc(runLine(a.running)) + " (you started it)" : a.on ? "running: " + esc(a.now) : a.done ? "finished" : a.ask ? "waits for you" : "stopped before: " + esc(a.now)}</td>
      <td>${s.passed.length}</td><td>${s.fixed.length}</td><td>${s.parked.length}</td><td class="${s.waits.length ? "w" : ""}">${s.waits.length}</td></tr>`; };
  return `<div class="card"><h2>Automatic runs: the morning summary</h2><div class="tw"><table><tr><th>Game</th><th>Where it is</th><th>Passed</th><th>Fixed</th><th>Parked</th><th>Waits for you</th></tr>
    ${gs.map(row).join("")}</table></div><div class="mu">Open a game to read each line.</div></div>`;
}

function autoSettings() {
  needAll();
  const s = S.aset;
  if (!s) return "";
  const box = (k, on, label) => `<label class="chk"><input type="checkbox"${on ? " checked" : ""}${at("aset", {k})}> ${label}</label>`;
  const main = s.machines.includes("Main laptop");
  return `<div class="card"><h2>Automatic mode</h2>
   <h3>Machines that may take heavy work</h3>${s.all.map(m => box("m:" + m, s.machines.includes(m), esc(MNAME(m)))).join("")}
   ${main ? `<div class="warn">${esc(s.warn)}</div>` : ""}
   <div class="mu">Heavy jobs go only to ticked machines; with several games running, each job goes to a free one. Unticking stops new work there; what runs now finishes.
    ${esc(s.exempt.join(", "))} always run on this laptop, as the rules say.</div>
   <h3>How it runs</h3>${box("stop_each", s.stop_each, "Stop after every step (run one step, then wait for me)")}
   ${box("agents", s.agents, "Start agents on fix items by themselves (off: fix items wait for me to send them)")}
   ${s.agents_now ? `<div class="mu">${esc(s.agents_now)}</div>` : ""}
   <h3>Limits per night (noon to noon)</h3>
   <div class="row">Agent runs at most <input id="anr" type="number" min="0" max="100" style="width:5em" value="${s.night_runs}">
    hours of agent work at most <input id="anh" type="number" min="0" max="24" step="0.5" style="width:5em" value="${s.night_hours}"></div>
   <div class="mu">Tonight so far: ${s.night_now.runs} run${s.night_now.runs === 1 ? "" : "s"}, ${s.night_now.hours} hours.</div>
   <div class="row" style="margin-top:8px"><button class="b pri"${at("asave")}>Save</button>${S.asetEdit ? `<span class="mu">Not saved yet.</span>` : ""}</div></div>`;
}

Object.assign(A, {
  arun: async d => { S.auto[d.g] = await api("/api/auto/run", {gid: d.g}); S.autoAll = null; say("Started."); },
  apause: async d => { S.auto[d.g] = await api("/api/auto/pause", {gid: d.g}); say("It stops after the current step."); },
  aset: d => { const s = S.aset; S.asetEdit = 1;
    if (d.k.startsWith("m:")) { const m = d.k.slice(2), i = s.machines.indexOf(m); if (i < 0) s.machines.push(m); else s.machines.splice(i, 1); } else s[d.k] = !s[d.k]; },
  asave: async () => { const s = S.aset;
    S.aset = await api("/api/auto/settings", {machines: s.machines, stop_each: s.stop_each, agents: s.agents, night_runs: +$("anr").value, night_hours: +$("anh").value});
    S.asetEdit = 0; S.autoAll = null; S.run = {};  // every step asks again which machines can take it: the ticks decide that
    say("Saved."); },
});

setInterval(async () => {  // a running game's panel stays current; it redraws only when something changed
  if (S.view !== "game" || S.dlg || !S.auto[S.id]) return;
  const was = JSON.stringify(S.auto[S.id]);
  if (!S.auto[S.id].on && !was.includes('"phase":"run"')) return;
  await loadAuto(S.id);
  if (JSON.stringify(S.auto[S.id]) !== was) draw();
}, 8000);
