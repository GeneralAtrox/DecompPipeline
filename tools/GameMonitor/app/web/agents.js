"use strict";
// Game Monitor: the agent parts of the Fix queue page: Start an agent (one task, a window he sees), Start agents on the whole queue
// (one at a time, unattended), Stop. Nothing here marks a task fixed: he does.
// Nearest existing: queue.js itemCard and queuePage - they draw the items; this adds the agent parts so queue.js stays short.

S.agents = null;
async function loadAgents() { try { S.agents = await api("/api/agents"); } catch (e) { S.agents = false; } }
const agTask = id => { const q = S.queue.find(x => x.id === id); return q ? "“" + (q.text.length > 60 ? q.text.slice(0, 57) + "..." : q.text) + "”" : "another task"; };

function agentBtn(q) {
  const G = S.agents;
  if (!G || q.s !== "queued") return "";
  const v = G.items[q.id], off = !G.can.ok || G.busy || G.sweep.on;
  return `<button class="b sm"${at("agone", {q: q.id})}${off ? " disabled" : ""}>${v && v.state !== "waiting" ? "Start again" : "Start an agent"}</button>`;
}

function agentDet(v) {
  const d = v.det || {}, row = (k, x) => x || x === 0 ? `<div>${k}: <code>${esc(x)}</code></div>` : "";
  return det(row("Command", d.shown) + row("Prompt file", d.prompt) + row("Report file", d.report_file) + row("Log", d.log) + row("Exit code", d.rc) + row("Minutes", d.minutes)
    + row("Cost (USD)", d.cost) + row("Could not start", d.error) + (d.tail && d.tail.length ? `<pre>${esc(d.tail.join("\n"))}</pre>` : ""));
}

const agActive = id => { const v = S.agents && S.agents.items[id]; return !!v && (v.state === "working" || v.state === "done"); };

function agentLine(q) {
  const v = S.agents && S.agents.items[q.id];
  if (!v) return "";
  const bad = ["failed", "timeout", "stopped", "lost", "closed"].includes(v.state);
  return `<div class="${bad ? "warn" : v.state === "working" ? "note" : "mu"}">${esc(v.say)}</div>${v.report ? `<div class="quote" style="white-space:pre-wrap">${esc(v.report)}</div>` : ""}${v.state === "waiting" ? "" : agentDet(v)}`;
}

function agentsBar() {
  const G = S.agents;
  if (G === null && !S.agload) { S.agload = 1; loadAgents().then(() => { S.agload = 0; draw(); }); }
  if (!G) return "";
  const btn = dis => `<button class="b"${at("agsweep")}${dis ? " disabled" : ""}>Start agents on the whole queue</button>`;
  if (!G.can.ok) return `<div class="row">${btn(true)}<span class="mu">${esc(G.can.why)}</span></div>`;
  if (G.sweep.on) return `<div class="note row" style="justify-content:space-between"><b>Agents are working through the queue: task ${Math.min(G.sweep.done + 1, G.sweep.n)} of ${G.sweep.n}, one at a time.</b>
    <button class="b"${at("agstop")}>Stop</button></div>`;
  const n = S.queue.filter(q => q.s === "queued").length;
  const busy = G.busy ? `An agent is working on ${esc(agTask(G.busy.q))} in its own window. Close that window first.` : "";
  const last = G.sweep.ended ? `<div class="mu">The last run through the queue ${G.sweep.why === "stopped" ? "was stopped by you" : "finished"} at ${esc(G.sweep.ended)}. Each task below says how it went.</div>` : "";
  return `${n ? `<div class="warn">${n} task${n > 1 ? "s" : ""} waiting. Agents take them one at a time, unattended, up to ${G.limit} minutes each: they cannot ask you anything. Only you say Fixed or Not fixed.</div>` : ""}
  <div class="row">${btn(!n || G.busy || !G.can.signed)}${busy ? `<span class="mu">${busy}</span>` : !G.can.signed ? `<span class="mu">${esc(G.can.unsigned)}</span>` : ""}</div>${last}
  ${det(`<div>Each task: <code>${esc(G.shown.sweep)}</code></div><div>${esc(G.shown.perm)}</div><div>${esc(G.can.det)}</div>`)}`;
}

Object.assign(A, {
  agone: async d => { S.agents = await api("/api/agents/start", {q: d.q}); say("An agent is starting in its own window."); },
  agsweep: async () => { S.agents = await api("/api/agents/sweep", {}); S.queue = await api("/api/queue"); },
  agstop: async () => { S.agents = await api("/api/agents/stop", {}); },
});

// While an agent works, the page looks again every few seconds and redraws only when something changed (so an open Details stays open).
setInterval(async () => {
  if (S.view !== "queue" || S.dlg || !S.agents || !(S.agents.busy || S.agents.sweep.on)) return;
  const was = JSON.stringify(S.agents);
  await loadAgents();
  if (JSON.stringify(S.agents) !== was) { S.queue = await api("/api/queue"); draw(); }
}, 5000);
