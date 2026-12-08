"use strict";
// Game Monitor, slice 6: the Tools page (the kit tools this app calls, three status symbols each) and the Missing automation page.
// Data: /api/tools (files and finished runs of this app) and /api/missing (app/missing.json). A symbol nobody recorded reads "?", never a guess.
// Nearest existing: mockup/tools.js and missing.js (same layout and wording; those drew example numbers and a benchmark that does not exist).

const SYM = {true: ["ok", "&#10004;", "yes"], false: ["nt", "&#10006;", "no"], null: ["nt", "?", NOREC]};
const dur = s => s < 90 ? s + " s" : s < 5400 ? Math.round(s / 60) + " min" : (s / 3600).toFixed(1) + " h";
const copyBtn = (id, text, name, lab) => `<button class="b sm"${at("pcopy", {id, x: text, n: name})}>${S.copied === id ? "&#10004; Copied" : lab || "Copy prompt"}</button>`;

function toolRow(t) {
  const one = (v, n) => `<span class="badge ${SYM[v][0]}" title="${n}: ${SYM[v][2]}">${SYM[v][1]}</span>`;
  const g = t.last && game(t.last.gid);
  return `<tr><td><b>${esc(t.name)}</b>${t.found ? "" : ` <span class="badge bad" title="The app cannot find this tool where it expects it.">not found</span>`}
   ${det(`<div>File: <code>${esc(t.file)}</code></div><div>Called by step${t.steps.length > 1 ? "s" : ""} ${t.steps.map(i => i + 1 + " (" + esc(STEPS[i].n) + ")").join(", ")}.</div>
     <div>Multicore and Multithreaded: nothing in the kit records them, so they read ${NOREC}. Optimised turns to yes when a closed fix queue item for this tool, marked a Tools item and saying "optimisation", exists.</div>`)}</td>
   <td>${esc(t.what)}</td><td class="c">${one(t.multicore, "Multicore")}</td><td class="c">${one(t.multithreaded, "Multithreaded")}</td><td class="c">${one(t.optimised, "Optimised")}</td>
   <td class="mu">${t.last ? `${esc(dur(t.last.secs))} on ${esc(t.last.machine)}${g ? " (" + esc(g.name) + ")" : ""}` : NOREC}</td></tr>`;
}

function toolsPage() {
  const d = S.pg.tools;
  if (!d) return `<h1>Tools</h1><div class="mu">Reading...</div>`;
  const b = d.benchmark;
  return `<h1>Tools</h1><div class="note">The kit tools this app starts. Each shows three symbols; they stay "?" until someone records the answer.</div>
  <div class="mu" style="margin:6px 0"><span class="badge ok">&#10004;</span> yes &middot; <span class="badge nt">&#10006;</span> no &middot; <span class="badge nt">?</span> ${NOREC}.
   Multicore: uses several cores. Multithreaded: runs several things at once. Optimised: an optimisation pass was done and closed.</div>
  <div class="card"><div class="row"><button class="b pri" disabled>Benchmark the tools</button>${copyBtn("bench", b.prompt, "benchmark of the tools")}</div>
   <div class="warn">${esc(b.why)}</div></div>
  <div class="card tw"><table><tr><th>Tool</th><th>What it does</th><th>Multicore</th><th>Multithreaded</th><th>Optimised</th><th>Last run</th></tr>${d.tools.map(toolRow).join("")}</table></div>`;
}

// the order the sections show in: one console at a time, then what holds back every console, then the app itself; a new console follows its own kind
const MGROUPS = ["Saturn", "Dreamcast", "GameCube", "Xbox 360", "Black & White 1", "Every console: the steps of a game", "Not tied to a console: this app, the laptops and the tools"];
const mIn = r => r.consoles && r.consoles.length ? r.consoles : [r.group];  // the sections an item shows under

function missingPage() {
  const l = S.pg.miss;
  if (!l) return `<h1>Missing automation</h1><div class="mu">Reading...</div>`;
  const seen = [...new Set(l.flatMap(mIn))];
  return `<h1>Missing automation (${l.length})</h1>
  <div class="note">Things this app needs that are not built yet. Each one is work for an agent: copy its prompt.</div>
  <div class="mu">Sorted by console. An item that holds back two consoles shows under both. What holds back every console, and the app itself, come last.</div>
  ${MGROUPS.concat(seen.filter(g => !MGROUPS.includes(g))).map(g => {
    const rows = l.filter(r => mIn(r).includes(g));
    return rows.length ? `<h2 style="margin-top:14px">${esc(g)} (${rows.length})</h2>` + rows.map(r => `<div class="card"><div><b>${esc(r.where)}</b></div><div>${esc(r.reason)}</div>
    <div class="row" style="margin-top:4px">${copyBtn("m:" + r.id, r.prompt, r.where)}</div>${det(`<div>Prompt:</div><pre>${esc(r.prompt)}</pre>`)}</div>`).join("") : "";
  }).join("")}`;
}

Object.assign(A, {
  // Copy prompt for a job with no fix queue item: the same one template (a tool item, not put on the queue).
  pcopy: async d => { const r = await api("/api/prompt", {type: "tool", text: d.x, tn: d.n || "", tl: 1}); await copy(r.text, d.id); },
});
