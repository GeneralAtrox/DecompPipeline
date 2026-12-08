"use strict";
// Game Monitor, slice 1: shared helpers, the data from the helper, Overview and Consoles. Nothing here runs a game or a tool.
// Nearest existing: mockup/app.js (same wording and layout; it drew example data and redrew everything on each click).

const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const at = (a, o = {}) => ` data-a="${a}"` + Object.keys(o).map(k => ` data-${k}="${esc(o[k])}"`).join("");
const det = h => !h ? "" : S.collect ? (S.collect.push(h), "") : `<details class="ag"><summary>Details (for agents)</summary>${h}</details>`;  // S.collect: the game page gathers them under For agents
const ord = n => n + (n % 10 === 1 && n !== 11 ? "st" : n % 10 === 2 && n !== 12 ? "nd" : n % 10 === 3 && n !== 13 ? "rd" : "th");
const NOREC = "not recorded yet";

const STEPS = [
  {n: "Onboard", lab: "Start onboarding", does: "Checks the console is supported, then sets up the game's folder and reads the disc.",
   see: ["the game's folder with Start Game.bat", "the disc read", "Start Game.bat opens a black Phangrade window (right: no game is made yet)"]},
  {n: "Raw C", lab: "Start translate and judge", does: "Converts the game's code to C, then checks every part against the original.",
   see: ["every part converted and matching the original"]},
  {n: "Boot to main menu", lab: "Start the game", does: "Checks that the build boots with no window, then you play it to the main menu on your laptop.",
   see: ["the game reaches its main menu with no errors"]},
  {n: "Nativiser", lab: "Start the nativiser", does: "Speeds the game up automatically, checks nothing changed, and lists the slow parts it could not fix.",
   see: ["the game runs faster", "a list of slow parts it could not fix, biggest first"]},
  {n: "Fix queue", lab: "", does: "Always open: one queue for every game and step. Agents read the queue and take items with their prompt attached.", see: []},
  {n: "Playtest loop", lab: "Run the go-live checks", does: "You playtest the live build: front end first, then gameplay. When agents have fixed something, you run the go-live checks on the new build, put it live and play that one.", see: []},
  {n: "60 fps check", lab: "Time it on my laptop", does: "Times the game on your laptop at full size, with no window. Only this run gives a pass or fail.", see: []},
  {n: "Release", lab: "Approve the release", does: "Signs the game with your key and publishes it. This is the only way a release goes out.", see: []}];

const S = {collect: null, follow: true, open: {}, world: {consoles: [], games: []}, queue: [], states: {}, view: "home", id: "", sel: 0, qf: "All", qv: "Open", qshow: 50, dlg: null, toast: ""};
const game = id => S.world.games.find(g => g.id === id);
const consoleOf = name => S.world.consoles.find(c => c.name === name);
const openQ = q => q.s === "queued" || q.s === "ready";
const gamesOf = c => c.games.map(game).filter(Boolean);

async function api(path, body) {
  const r = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"X-GM": "1", "Content-Type": "application/json"}, body: JSON.stringify(body)});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || "failed");
  return j;
}
function say(t, err) { S.toast = t; S.toastErr = !!(err || /^Could not |^Error\b/i.test(String(t || ""))); draw(); setTimeout(() => { if (S.toast === t) { S.toast = ""; S.toastErr = false; draw(); } }, 4500); }
async function refresh() { [S.world, S.queue, S.states, S.waiting] = await Promise.all([api("/api/world"), api("/api/queue"), api("/api/states"), api("/api/waiting")]); }

// A step's state: his answer if he gave one, else the one worked out from files, else "not recorded yet" (null).
const SLAB = {done: "done", part: "in progress", failed: "failed", "not started": "not started"};
const SCLS = {done: "p", part: "w", failed: "f", "not started": "n"};
const FROMFILES = "worked out from files, not confirmed by you";
const stOf = (gid, i) => ((S.states[gid] || {}).steps || {})[i] || null;
const liveOf = (gid, i) => ((S.states[gid] || {}).live || {})[i] || "";  // "running" / "waiting": a run is going, so the last result is not shown
// The earliest step (not the fix queue) that is not done: {i, st} where st is null when nothing is recorded for it.
function nextStep(gid) { for (let i = 0; i < 8; i++) { if (i === 4) continue; const s = stOf(gid, i); if (!s || s.state !== "done") return {i, st: s}; } return null; }

// How many items of a game, console or the tools are open on the fix queue.
const openFor = f => S.queue.filter(q => openQ(q) && f(q)).length;

function home() {
  const rows = S.world.games.map(g => `<tr class="game"${at("open", {id: g.id})}><td><b>${esc(g.name)}</b> <span class="mu">${esc(g.console)}</span></td>
    ${STEPS.map((s, i) => { if (i === 4) return `<td class="c n">${openFor(q => q.gid === g.id)} open</td>`; const s2 = stOf(g.id, i), lv = liveOf(g.id, i);
      if (lv) return `<td class="c w">${lv}</td>`;
      return s2 ? `<td class="c ${SCLS[s2.state]}" title="${s2.by === "you" ? "set by you" : FROMFILES}">${SLAB[s2.state]}${s2.by === "you" ? "" : " *"}</td>` : `<td class="c n nr">${NOREC}</td>`; }).join("")}</tr>`).join("");
  const open = S.queue.filter(openQ).length;
  const last = g => Math.max(0, ...Object.values((S.states[g.id] || {}).steps || {}).map(s => s.when ? Date.parse(s.when.replace(" ", "T")) || 0 : 0));
  const pick = S.world.games.map(g => ({g, n: nextStep(g.id), t: last(g)})).filter(x => x.n && Object.keys((S.states[x.g.id] || {}).steps || {}).length).sort((a, b) => b.t - a.t).slice(0, 6);
  const left = pick.length ? `<div class="card"><h2>Pick up where you left off</h2><ul class="cl">${pick.map(x => `<li><button class="lk"${at("open", {id: x.g.id})}>${esc(x.g.name)}</button>: next is ${esc(STEPS[x.n.i].n)}</li>`).join("")}</ul></div>` : "";
  return `<h1>Overview</h1>
  <div class="card"><h2>Waiting on you</h2>${open ? `${open} item${open > 1 ? "s" : ""} on the <button class="lk"${at("nav", {v: "queue"})}>fix queue</button>.` : "Nothing."}
   <div class="mu">Nothing else is listed: a game's next step shows on its own page.</div></div>
  ${busyHome()}
  ${waitingHome()}
  ${left}
  ${autoHome()}
  <div class="card"><h2>Games</h2><div class="tw"><table><tr><th>Game</th>${STEPS.map((s, i) => `<th>${i === 4 ? "Fix queue" : i + 1 + ". " + s.n}</th>`).join("")}</tr>
  ${rows}</table></div><div class="mu" style="margin-top:6px">* ${FROMFILES}. Open a game to see why, and to confirm or change it.</div></div>`;
}

function consolesPage() {
  const rows = S.world.consoles.map(c => `<tr class="game"${at("opencon", {id: c.name})}><td><b>${esc(c.name)}</b></td><td>${c.games.length}</td>
    <td>${esc(gamesOf(c).map(g => g.name).join(", "))}</td><td>${openFor(q => q.con === c.name)} open</td></tr>`).join("")
    + [...new Set(S.waiting.map(w => w.console).filter(n => !consoleOf(n)))].map(n => `<tr class="game"${at("opencon", {id: n})}><td><b>${esc(n)}</b></td><td>0</td>
    <td class="n">${esc(S.waiting.filter(w => w.console === n && w.game).map(w => w.game + " (waiting on console support)").join(", ") || "saved, nothing started")}</td><td>${openFor(q => q.con === n)} open</td></tr>`).join("");
  return `<h1>Consoles</h1><div class="card"><div class="tw"><table><tr><th>Console</th><th>Games</th><th>Which</th><th>Console tasks on the fix queue</th></tr>${rows}</table></div></div>`;
}

function consolePage() {
  const c = consoleOf(S.id);
  if (!c && S.waiting.some(w => w.console === S.id)) return `<div class="row" style="justify-content:space-between"><h1>${esc(S.id)}</h1><button class="b sm"${at("xadd", {con: S.id})}>Add a task</button></div>${waitCard(S.id)}
    <div class="card"><div class="mu">Nothing is built for this console yet. Which of its own steps are done is not recorded yet.</div></div>`;
  if (!c) return `<h1>Consoles</h1><div class="note">That console is not listed.</div>`;
  const gl = gamesOf(c);
  return `<div class="row" style="justify-content:space-between"><h1>${esc(c.name)}</h1><button class="b sm"${at("xadd", {con: c.name})}>Add a task</button></div>
  ${waitCard(c.name)}
  ${consoleRoute(c)}
  <div class="card"><h2>Games</h2><ul class="cl">${gl.map(g => `<li><button class="lk"${at("open", {id: g.id})}>${esc(g.name)}</button></li>`).join("")}</ul></div>
  <div class="card">${det(`<div>Folder: <code>${esc(c.path)}</code></div>` + (c.locations ? `<div>LOCATIONS.md: <code>${esc(c.locations)}</code></div>` : `<div>No LOCATIONS.md for this console.</div>`))}</div>`;
}
