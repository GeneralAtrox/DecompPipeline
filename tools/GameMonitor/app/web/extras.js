"use strict";
// Game Monitor, slice 6: page loading, the console's eight steps and sister projects, the Automap section of step 3, and
// "The agent also noticed" with Fixed / Not fixed on the fix queue. Only real data: what no file records reads "not recorded yet" or "not built yet".
// Nearest existing: mockup/consoles.js, sister.js, automap.js and noticed.js (same wording; those drew example data and example tools).

const PAGES = {mach: ["mach", "/api/machines"], store: ["store", "/api/storage"], tools: ["tools", "/api/tools"], miss: ["miss", "/api/missing"], bw1: ["bw1", "/api/bw1"]};
async function loadPage() {
  const v = S.view;
  try {
    if (PAGES[v]) S.pg[PAGES[v][0]] = await api(PAGES[v][1]);
    else if (v === "con" && S.id) S.pg.sis = await api("/api/sister?con=" + encodeURIComponent(S.id));
    else return;
    draw();
  } catch (e) { say("Could not read this page: " + e.message); }
}
setInterval(() => { if (S.view === "mach" && !S.dlg) loadPage(); }, 10000);  // the Machines page re-reads the app's own files; no ssh

// ---------------------------------------------------------------- a console's eight steps
const CSTEPS = [
  ["Research", "Your questions and notes for the agent, and what it reported back. Done when you say the research is enough."],
  ["Games", "One focus game, at least two more so the work is not fitted to one game, and related games with where their symbols come from."],
  ["Disc and catalog", "Reads the disc, pulls out the program and finds every function."],
  ["Translator and judge", "Turns the console's code into Raw C and checks every function against the original."],
  ["Port kit", "Picture, sound, controller, disc and BIOS for this console."],
  ["Onboarding automation", "So \"Onboard a new game\" works for this console."],
  ["Focus game reaches the main menu", "You start the focus game on your laptop and say whether it reached the main menu."],
  ["Other games reach the main menu", "Each further game starts and reaches its main menu. Then you mark the console as supported."]];

function consoleRoute(c) {
  const sis = (S.pg.sis || {}).items || [];
  return `<div class="card"><h2>The eight steps</h2><div class="mu">The same eight steps bring any console up to the level of Saturn and Dreamcast.</div>
  ${CSTEPS.map(([n, does], i) => `<div class="item"><div class="row" style="justify-content:space-between"><b>${i + 1}. ${esc(n)}</b>
    <span class="${i === 1 && c.games.length ? "" : "n"}">${i === 1 && c.games.length ? c.games.length + " game" + (c.games.length === 1 ? "" : "s") + " listed" : NOREC}</span></div><div class="mu">${esc(does)}</div>
    ${i === 0 ? sisterBlock(c.name, sis) : ""}</div>`).join("")}</div>`;
}

function sisterBlock(con, items) {
  const d = S.sd || (S.sd = {link: "", why: ""});
  return `<h3>Sister projects</h3><div class="mu">Projects that already work on this console. An agent studies one and reports what it can teach us.</div>
  ${items.length ? items.map(e => { const q = S.queue.find(x => x.id === e.q), open = q && openQ(q);
    return `<div class="item"><div>${/^https?:\/\/\S+$/.test(e.link) ? `<a href="${esc(e.link)}" target="_blank" rel="noopener" style="color:var(--prib)">${esc(e.link)}</a>` : esc(e.link)}</div>
     ${e.why ? `<div class="mu">${esc(e.why)}</div>` : ""}<div class="mu">What it can teach us: ${NOREC}.</div>
     <div class="row" style="margin-top:4px">${copyBtn("sis:" + e.id, "Study the sister project " + e.link + " for " + con + (e.why ? " (the user's note: " + e.why + ")" : "") + " and report what it can teach us (licence first: what we may reuse and what is for reading only)", "sister project", "Copy prompt")}
     ${open ? `<span class="mu">On the fix queue (${esc(q.id)}).</span>` : `<button class="b sm pri"${at("sisq", {c: con, id: e.id})}>Put it on the fix queue</button>`}</div></div>`; }).join("") : `<div class="mu">None yet.</div>`}
  <div class="row" style="margin-top:6px"><input type="text" style="width:min(100%,300px)" data-sd="link" value="${esc(d.link)}" placeholder="a link to the project">
   <input type="text" style="width:min(100%,300px)" data-sd="why" value="${esc(d.why)}" placeholder="why it matters (optional, one line)">
   <button class="b sm"${at("sisadd", {c: con})}>Add a sister project</button></div>`;
}
document.addEventListener("input", e => { if (e.target.dataset.sd && S.sd) S.sd[e.target.dataset.sd] = e.target.value; });

// ---------------------------------------------------------------- Automap (inside step 3 of a game): gm_automap.py
S.am = {}; S.amBusy = {};
function amLoad(gid) {
  if (S.amBusy[gid]) return;
  S.amBusy[gid] = 1;
  api("/api/automap?gid=" + encodeURIComponent(gid)).then(r => { S.am[gid] = r; delete S.amBusy[gid]; if (S.view === "game" && S.id === gid) draw(); })
    .catch(e => { S.am[gid] = {ok: false, why: "Could not read the automap: " + e.message}; delete S.amBusy[gid]; });
}
setInterval(() => { if (S.view === "game" && S.sel === 2 && !S.dlg && (S.am[S.id] || {}).active) amLoad(S.id); }, 30000);  // a run on MAGNUS: one read per 30 s
const AMKIND = {still: "waits for a press", loop: "waits for a press (animated)", moving: "plays by itself", control: "you are in control", broken: "did not draw"};
function automapBox(g) {
  const r = S.am[g.id];
  if (!r) { amLoad(g.id); return `<h3>Automap</h3><div class="mu">Reading…</div>`; }
  const a = r.active, l = r.last, m = r.map;
  let top;
  if (a) top = `<div class="note">The automap is running on MAGNUS (started ${ago(a.started)} ago). It ends by itself within 50 minutes.</div>
    <div class="row"><button class="b"${at("amstop", {g: g.id})}>Stop it</button></div>`;
  else if (r.ok) top = `<div class="row"><button class="b pri"${at("amstart", {g: g.id})}>${m ? "Run the automap again (it carries on the map)" : "Run the automap"}</button>
    <span class="mu">on MAGNUS, no window; your saves are copied, never changed</span></div>`;
  else top = `<div class="note">${esc(r.why)}</div>`;
  const last = l ? `<div class="mu">Last run: ${l.state === "finished" && l.rc === 0 ? "finished" : esc(l.state)}${l.ended ? ", " + when(l.ended) : ""}.</div>` : "";
  const shots = m ? `<div class="mu">${(m.summary || []).slice(1, 4).map(esc).join("<br>")}</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px;margin-top:6px">${m.screens.map(n => `<div>
      ${n.shot ? `<img loading="lazy" style="width:100%;border:1px solid var(--bd)" src="/api/automap/shot?gid=${encodeURIComponent(g.id)}&n=${n.id}">` : `<div class="mu">no screenshot</div>`}
      <div><b>${n.id}</b> ${esc(AMKIND[n.kind] || n.kind)}${n.status === "open" ? " (not explored yet)" : ""}</div><div class="mu">${esc(n.route)}</div></div>`).join("")}</div>` : "";
  return `<h3>Automap</h3><div class="mu">One unattended run finds each screen and menu, presses every choice, and keeps a screenshot and a save state at each, until you are in control.</div>
  ${top}${last}${shots}${det((r.det ? `<div>${esc(r.det)}</div>` : "") + (r.shown ? `<div>Command: <code>${esc(r.shown)}</code></div>` : "")
    + (m ? `<div>Map: <code>${esc(m.folder)}</code> (routes.txt: each screen's presses); save states: <code>${esc(m.states_on)}</code></div>` : "")
    + (l && l.tail ? `<div>Last lines:</div><pre>${esc((l.tail || []).join("\n"))}</pre>` : ""))}`;
}
Object.assign(A, {
  amstart: async d => { say("Sending the build to MAGNUS and starting the automap…"); S.am[d.g] = await api("/api/automap/start", {gid: d.g}); say("The automap is running on MAGNUS."); },
  amstop: async d => { S.am[d.g] = await api("/api/automap/stop", {gid: d.g}); say("Stopped."); },
});

// ---------------------------------------------------------------- "The agent also noticed" and Fixed / Not fixed on a fix queue item
const nti = (q, i) => q.id + ":" + i;
function noticedBox(q) {
  const l = q.noticed || [];
  if (!l.length || (q.s !== "ready" && q.s !== "closed")) return "";
  S.nt = S.nt || {};
  const tk = l.map((n, i) => i).filter(i => S.nt[nti(q, i)] && !l[i].item), open = l.some(n => !n.item);
  return `<h3>The agent also noticed (${l.length})</h3>${l.map((n, i) => { const it = n.item && S.queue.find(x => x.id === n.item);
    return `<div style="padding:5px 0;border-top:1px solid var(--bd)"><label class="chk"><input type="checkbox"${S.nt[nti(q, i)] && !n.item ? " checked" : ""}${n.item ? " disabled" : ""}${at("ntk", {k: nti(q, i)})}> ${esc(n.t)}</label>
     ${n.item ? `<div><span class="badge ${it && it.s === "closed" ? "ok" : "nt"}">${it && it.s === "closed" ? "Done" : "on the queue: " + esc(n.item)}</span></div>` : ""}</div>`; }).join("")}
   ${open ? `<div class="row" style="margin-top:6px"><button class="b sm pri"${at("nput", {q: q.id, i: tk.join(",")})}${tk.length ? "" : " disabled"}>Put the ticked ones on the fix queue${tk.length ? " (" + tk.length + ")" : ""}</button>
    <button class="b sm"${at("ncopy", {q: q.id, i: tk.join(",")})}${tk.length ? "" : " disabled"}>Copy prompt</button></div>` : ""}`;
}
Object.assign(A, {
  sisadd: async d => { await api("/api/sister/add", {con: d.c, link: S.sd.link, why: S.sd.why}); S.sd = null; await loadPage(); say("Saved."); },
  sisq: async d => { await api("/api/sister/queue", {con: d.c, id: d.id}); S.queue = await api("/api/queue"); await loadPage(); say("Put on the fix queue."); },
  ntk: d => { S.nt[d.k] = !S.nt[d.k]; },
  nput: async d => { await qact(d.q, "noticed", d.i); S.nt = {}; say("Put on the fix queue."); },
  ncopy: async d => { const q = S.queue.find(x => x.id === d.q), ix = d.i.split(",").map(Number);
    const r = await api("/api/prompt", {type: "problem", gid: q.gid, con: q.con, tl: q.tl, step: q.step, text: ix.map(i => q.noticed[i].t).join("; ")}); await copy(r.text, "nc:" + d.q); },
  qfixed: d => qact(d.q, "fixed"),
  qusebuild: d => qact(d.q, "usebuild"),
  qnotfixed: d => { S.dlg = {type: "note", kind: "notfixed", q: d.q, txt: ""}; },
});
