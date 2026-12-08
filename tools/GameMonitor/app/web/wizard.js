"use strict";
// Game Monitor, slice 2 (wizard): "Onboard a new game" with real data from /api/wizard, and games waiting on console support.
// Nearest existing: mockup/wizard.js and conform.js (same screens and wording; those used example consoles, discs and a simulated start).

S.waiting = []; S.wd = null;
const newWz = o => Object.assign({s: 0, con: "", name: "", auto: "", folder: "", disc: "", machine: "", from: "", pv: null, started: "", busy: 0,
  f: {name: "", q: "", r: "", sis: "", pdb: "", links: "", game: ""}}, o || {});
S.wz = newWz();
const wcon = n => S.wd && S.wd.consoles.find(c => c.name === n);
const linksOf = t => String(t || "").split(/\r?\n/).map(l => l.trim()).filter(Boolean);
const linkList = t => linksOf(t).map(l => `<li>${/^https?:\/\/\S+$/i.test(l) ? `<a href="${esc(l)}" target="_blank" rel="noopener" style="color:var(--prib)">${esc(l)}</a>` : esc(l)}</li>`).join("");
const NEWF = {name: "", q: "", r: "", sis: "", pdb: "", links: "", game: ""};

async function wizLoad() { S.wd = await api("/api/wizard"); }

function wizPage() {
  const W = S.wz;
  if (!S.wd) { wizLoad().then(draw).catch(e => say(e.message)); return `<h1>Onboard a new game</h1><div class="mu">Looking at the consoles and disc folders…</div>`; }
  const c = wcon(W.con), names = ["a. Console", "b. Disc", "c. Name", "What happens next"];
  const head = `<h1>${W.from ? "Continue onboarding " + esc(W.name) : "Onboard a new game"}</h1>
   <div class="row wzs">${names.map((n, k) => `<span class="pill ${k === W.s ? "on" : ""}">${n}</span>`).join("")}</div>`;
  if (W.started) return head + startedBox(W);
  return head + [wizConsole, wizDisc, wizName, wizNext][W.s](W, c);
}

function wizConsole(W, c) {
  const other = W.con === "?", pill = x => `<button class="pill ${!other && W.con === x.name ? "on" : ""}"${at("wcon", {c: x.name})}>${esc(x.name)}</button>`;
  const grp = (t, lv, more) => `<div class="mu" style="margin-top:8px">${t}</div><div class="row">${S.wd.consoles.filter(x => x.level === lv).map(pill).join("")}${more || ""}</div>`;
  const h = `<div class="card"><h2>a. Which console is the game for?</h2>${grp("Supported", "yes")}${grp("Partly supported", "partial")}
   ${grp("Not supported yet", "no", `<button class="pill ${other ? "on" : ""}"${at("wcon", {c: "?"})}>Another console</button>`)}`;
  if (other || (c && c.level === "no")) return h + "</div>" + wizForm(W, other ? null : c);
  if (!c) return h + "</div>";
  if (c.level === "yes") return h + `<div class="note">&#10004; <b>${esc(c.name)} is supported.</b></div><button class="b pri big"${at("wnext")}>Carry on</button>${det(c.det)}</div>`;
  return h + `<div class="warn">&#9888; <b>${esc(c.why)}</b></div><div class="row" style="margin-top:6px"><button class="b pri big"${at("wnext")}>Carry on</button>
   <button class="lk"${at("wconpage", {c: c.name})}>See the ${esc(c.name)} console page</button></div>${det(c.det)}</div>`;
}

// The new-console form: for a console the onboarding tool refuses, or one it does not know ("Another console").
function conForm(f, other) {
  const ta = (k, t, ph, rows) => `<h3>${t}</h3><textarea rows="${rows || 2}" data-w="${k}" placeholder="${esc(ph)}">${esc(f[k])}</textarea>`;
  return (other ? `<h3>Console name</h3><input type="text" style="width:240px" data-w="name" value="${esc(f.name)}" placeholder="the console's name">` : "")
    + ta("q", "Questions for the agent", "what you want to know", 3) + ta("r", "Research notes", "anything you already know or have read")
    + ta("sis", "Sister decomp projects", "projects that already decompile games on this console") + ta("pdb", "PDBs and symbols", "where function names could come from")
    + ta("links", "Links (one per line)", "https://...", 3) + `<ul class="cl" id="cflinks">${linkList(f.links)}</ul>`
    + `<h3>The game you want (optional)</h3><input type="text" data-w="game" value="${esc(f.game)}" placeholder="the game's name">`;
}
function wizForm(W, c) {
  const other = !c, nm = other ? W.f.name.trim() : c.name, exist = other ? S.wd.consoles.find(x => x.name.toLowerCase() === nm.toLowerCase()) : null;
  return `<div class="card"><h2>${other ? "A new console" : esc(c.name) + " is not supported yet"}</h2>
   <div class="gloss">Fill in what you can, then copy the prompt for your agent: it researches what it takes to bring ${esc(nm || "this console")} up to the level of Saturn and Dreamcast.</div>
   <div id="cfsugg">${exist ? `<div class="note"><b>${esc(exist.name)}</b> is already listed. <button class="b sm pri"${at("wcon", {c: exist.name})}>Use ${esc(exist.name)}</button></div>` : ""}</div>
   ${conForm(W.f, other)}
   <div class="row" style="margin-top:10px"><button class="b sm"${at("wres")}>Copy prompt</button>
    <button class="b pri" id="cfsave"${at("wsave")}${nm ? "" : " disabled"}>Save and open the console page</button>
    <button class="b sm" id="cfq"${at("wsave", {q: 1})}${nm ? "" : " disabled"}>Save and put it on the fix queue</button></div>
   <div class="mu">Nothing goes on the fix queue unless you press that button.</div>
   ${det(`<div>${esc(c ? c.det : "Not known to the onboarding tool (tools/AutoOnboard/onboard_stages.py lists the consoles it knows).")}</div>
    <div>Saving adds the console to the Consoles page. A game you name is saved as waiting on the console, in tools/GameMonitor/.data/waiting.</div>`)}</div>`;
}

function wizDisc(W, c) {
  const list = c.discs, cur = W.disc;
  const folders = list.map(d => `<div style="margin:4px 0"><b>${esc(d.name)}</b>${d.images.map(i => `<label class="chk"><input type="radio" name="wdisc"${i.path === cur ? " checked" : ""}${at("wpick", {f: d.dir, p: i.path, n: d.name})}> ${esc(i.name)}</label>`).join("")}</div>`).join("");
  const what = "Find the disc image for a " + c.name + " game the user wants to onboard. Put it in a new folder under " + S.wd.root + "\\" + c.folder + "\\<the game's name>, never in an existing game's folder. Get the folder name from the kit, never by hand: py -3.12 tools/AutoOnboard/onboard_safename.py --name \"<the name as typed>\" --disc <the disc image> --parent <the console folder> (it keeps A-Z a-z 0-9 space ( ) ' - . _ only, writes & as 'and', uses the disc's own title when the typed name is Japanese or otherwise non-Latin, and stops with a sentence when the name is taken); report the folder it printed and its one-line reason. the game's display name stays as the user typed it";
  return `<div class="card"><h2>b. The disc</h2><div class="mu">Disc files found in the ${esc(c.name)} folder that are not a listed game yet (formats: ${esc(c.formats)}):</div>
   ${folders ? folders : unpCards(c) ? "" : `<div class="warn">No disc was found for a game that is not listed yet.</div>`}
   ${unpCards(c)}
   <div class="chk">${cur ? `<span class="p">&#10004; Picked.</span>` : `<span class="mu">Pick the disc file.</span>`}</div>
   <div class="row" style="margin-top:4px"><span class="mu">${list.length ? "Disc not in the list?" : "No disc here?"}</span>
    <button class="b sm pri"${at("wfind", {x: what})}>Ask an agent to find the disc</button>
    <button class="b sm"${at("wfindq", {x: what})}>Put it on the fix queue</button></div>
   <div style="margin-top:6px">BIOS: ${c.bios ? esc(c.bios) : NOREC}</div>
   <div class="row" style="margin-top:8px"><button class="b"${at("wback")}>Back</button><button class="b pri"${at("wnext")}${cur ? "" : " disabled"}>Next</button></div>
   ${det(list.map(d => `<div><code>${esc(d.dir)}</code></div>`).join("") + `<div>Looked in <code>${esc(S.wd.root + "\\" + c.folder)}</code>, up to 4 folders deep, read only.</div>`
     + (c.bios ? `<div>BIOS line from <code>${esc(S.wd.root + "\\" + c.folder + "\\LOCATIONS.md")}</code></div>` : ""))}</div>`;
}

const dupName = W => S.world.games.some(g => g.console === W.con && g.name.toLowerCase() === W.name.trim().toLowerCase());
const nameOk = W => W.name.trim().length > 1 && !dupName(W);
function wizName(W) {
  return `<div class="card"><h2>c. The game's name</h2>
   <input type="text" data-w="wname" value="${esc(W.name)}" placeholder="the game's name, as on the disc"><div id="wfold" style="margin:6px 0">${dupName(W) ? `<div class="warn">A ${esc(W.con)} game with this name is already listed.</div>` : ""}</div>
   <div class="row"><button class="b"${at("wback")}>Back</button><button class="b pri" id="wnext"${at("wnext")}${nameOk(W) ? "" : " disabled"}>Next</button></div></div>`;
}

function wizNext(W, c) {
  const p = W.pv;
  if (!p) { api("/api/wizard/preview", wbody(W)).then(r => { W.pv = r; draw(); }).catch(e => { W.pv = {ok: false, why: e.message, picks: [], shown: ""}; draw(); }); return `<div class="card"><div class="mu">Checking…</div></div>`; }
  const cur = p.picks.find(x => x.m === W.machine && (x.ok || x.busy)) || p.picks.find(x => x.ok) || p.picks.find(x => x.busy), wait = cur && !cur.ok;
  const pills = p.picks.map(x => `<button class="pill${cur && x.m === cur.m ? " on" : ""}"${x.ok || x.busy ? at("wmach", {m: x.m}) : x.needs_setup ? at("nav", {v: "mach"}) : " disabled"}>${esc(x.m)}${x.ok ? "" : x.busy ? " (busy)" : x.off ? " (switched off)" : x.needs_setup ? " (needs setup)" : " (cannot run this yet)"}</button>`).join(" ");
  const why = p.picks.filter(x => !x.ok && !x.busy).map(x => `<div class="mu">${esc(x.why)}${setupLink(x)}${cur && cur.ok && cur.m === "Main laptop" && x.m !== "Main laptop" ? " You can run it on the Main laptop instead." : ""}</div>`).join("");
  const sees = STEPS[0].see.map(s => `<li>${esc(s)}</li>`).join("");
  return `<div class="card"><h2>What happens next</h2>
   <div class="kv"><span>Game</span><span>${esc(W.name.trim())} (${esc(W.con)})</span></div>
   <div class="gloss">${esc(STEPS[0].does)} It does these, in order: the game's folder and git, this machine's build settings, reading the disc, pulling out the game's files, listing every function, finding the game's names.</div>
   <h3>What you will see when it works</h3><ul class="cl">${sees}</ul>
   ${!p.ok ? `<div class="fail">&#10006; ${esc(p.why)}</div>` : !cur ? `${noMachine(p.picks)}${why}` : `${p.picks.filter(x => x.busy).map(busyLine).join("")}<div class="row" style="margin:6px 0">Runs on ${pills}</div>${keepTick("wiz", cur)}${why}
    ${cur.m === "Main laptop" ? `<div class="warn">Heavy: this will slow your laptop while it runs.</div>` : ""}`}
   <div class="row" style="margin-top:8px"><button class="b"${at("wback")}>Back</button>
    <button class="b pos big"${at("wgo", {m: cur ? cur.m : "", wait: wait ? 1 : ""})}${W.busy || !p.ok || !cur ? " disabled" : ""}>${wait ? "Start when " + esc(cur.m === "Main laptop" ? "this laptop" : cur.m) + " is free" : "Start onboarding"}</button></div>
   <div class="mu">${wait ? "Pressing it adds the game and opens its page; Onboard starts by itself when that machine is free, in the order pressed." : "Ends by itself at the time limit. No window. Starting adds the game and opens its page."}</div>
   ${det(`<div>A click runs this exactly (the same start as the game page's button):</div><pre class="log">${esc(p.shown)}</pre>
     <div>Folder: <code>${esc(W.folder)}</code></div><div>Disc: <code>${esc(W.disc)}</code></div>`
     + p.picks.filter(x => !x.ok && x.det).map(x => `<div>${esc(x.m)}: ${esc(x.det)}</div>`).join(""))}</div>`;
}

function startedBox(W) {
  const g = game(W.started);
  return `<div class="card"><div class="note"><b>Onboarding started on ${esc(W.machine)}.</b> The game's folder gets its files in the first minute.</div>
   <div class="row" style="margin-top:6px">${g ? `<button class="b pri"${at("open", {id: g.id})}>Open ${esc(g.name)}</button>` : `<button class="b pri"${at("wopen")}>Open the game's page</button>`}
   <button class="lk"${at("nav", {v: "home"})}>Back to the Overview</button></div></div>`;
}

const wbody = W => ({con: W.con, folder: W.folder, disc: W.disc, name: W.name, machine: W.machine, from: W.from});

// ---------------------------------------------------------------- games waiting on console support
function waitCard(conName) {
  const l = S.waiting.filter(w => w.console === conName);
  if (!l.length) return "";
  return `<div class="card"><h2>Waiting on console support</h2>${l.map(w => `<div class="item"><b>${w.game ? esc(w.game) : "The console itself"}</b> <span class="mu">${esc(w.console)}, saved ${esc(w.made)}</span>
   <div>${w.game ? "The game waits until " + esc(w.console) + " is supported." : esc(w.console) + " is not supported yet."}</div>
   ${w.task ? `<div class="mu">On the fix queue as ${esc(w.task)}.</div>` : `<div class="mu">Not on the fix queue.</div>`}
   <div class="row" style="margin-top:4px"><button class="b sm"${at("wcopy", {id: w.id})}>Copy prompt</button>
    ${w.task ? "" : `<button class="b sm"${at("wqueue", {id: w.id})}>Put it on the fix queue</button>`}
    ${w.level === "yes" || w.level === "partial" ? `<button class="b sm pri"${at("wcont", {id: w.id})}>Continue onboarding</button>` : ""}
    <button class="b sm"${at("wforget", {id: w.id})}>Not waiting any more</button></div>
   ${det(`<div>Saved in <code>tools\\GameMonitor\\.data\\waiting\\${esc(w.id)}.json</code></div>` + Object.keys(w.form).filter(k => w.form[k] && k !== "game").map(k => `<div>${esc(k)}: ${esc(w.form[k])}</div>`).join(""))}</div>`).join("")}</div>`;
}
function waitingHome() {
  if (!S.waiting.length) return "";
  return `<div class="card"><h2>Waiting on console support</h2><ul class="cl">${S.waiting.map(w =>
    `<li>${w.game ? "<b>" + esc(w.game) + "</b> waits on " : "The console "}<button class="lk"${at("wconpage", {c: w.console})}>${esc(w.console)}</button>${w.task ? ` <span class="mu">(${esc(w.task)} on the fix queue)</span>` : ""}</li>`).join("")}</ul></div>`;
}

// ---------------------------------------------------------------- clicks and typing
const wsel = (W, c) => { W.con = c; W.disc = ""; W.folder = ""; W.pv = null; W.s = 0; };
Object.assign(A, {
  wiznew: () => { S.wz = newWz(); S.wd = null; go("wiz"); },
  wcon: d => { const W = S.wz; wsel(W, d.c); if (d.c === "?") W.f = Object.assign({}, NEWF); },
  wnext: () => { const W = S.wz; if (W.s === 2 && !nameOk(W)) return; W.s++; W.pv = null; },
  wback: () => { S.wz.s = Math.max(0, S.wz.s - 1); S.wz.pv = null; },
  wpick: d => { const W = S.wz; W.disc = d.p; W.folder = d.f; if (!W.name.trim() || W.name === W.auto) { W.name = d.n; W.auto = d.n; } W.pv = null; S.keep = 1; },
  wmach: d => { S.wz.machine = d.m; },
  wgo: async d => { const W = S.wz; W.busy = 1; draw(); try { W.machine = d.m; const r = await api("/api/wizard/start", Object.assign(wbody(W), {keep_on: S.keepOn.wiz ? 1 : 0, wait: d.wait ? 1 : 0})); W.started = r.gid; S.run[r.gid] = undefined;
    setTimeout(async () => { S.world = await api("/api/world"); draw(); }, 6000); } finally { W.busy = 0; } },
  wopen: async () => { S.world = await api("/api/world"); if (game(S.wz.started)) go("game", S.wz.started); else say("The game's folder is not set up yet. Try again in a minute."); },
  wres: async () => { const W = S.wz, nm = W.con === "?" ? W.f.name.trim() : W.con; const r = await api("/api/wizard/prompt", {console: nm, form: W.f}); await copy(r.text, "wres"); },
  wsave: async d => { const W = S.wz, nm = W.con === "?" ? W.f.name.trim() : W.con; if (!nm) return;
    await api("/api/wizard/save", {console: nm, form: W.f, queue: d.q ? 1 : 0}); await wrefresh(); S.wz = newWz(); go("con", nm); say("Saved. " + (W.f.game.trim() ? W.f.game.trim() + " waits on " + nm + "." : nm + " is saved.")); },
  wfind: async d => { const r = await api("/api/prompt", {type: "new", text: d.x, con: S.wz.con, notes: []}); await copy(r.text, "wfind"); },
  wfindq: async d => { await api("/api/queue", {type: "new", text: d.x, con: S.wz.con}); S.queue = await api("/api/queue"); say("Put on the fix queue."); },
  wconpage: d => { if (consoleOf(d.c) || S.waiting.some(w => w.console === d.c)) go("con", d.c); else go("cons"); },
  wcopy: async d => { const w = S.waiting.find(x => x.id === d.id); const r = await api("/api/wizard/prompt", {console: w.console, form: w.form}); await copy(r.text, d.id); },
  wqueue: async d => { await api("/api/wizard/queue", {id: d.id}); await wrefresh(); S.queue = await api("/api/queue"); say("Put on the fix queue."); },
  wforget: async d => { await api("/api/wizard/forget", {id: d.id}); await wrefresh(); },
  wcont: d => { const w = S.waiting.find(x => x.id === d.id); S.wz = newWz({from: w.id, name: w.game, con: w.console, s: 0}); S.wd = null; go("wiz"); },
});
async function wrefresh() { S.waiting = await api("/api/waiting"); }
document.addEventListener("input", e => {
  const k = e.target.dataset.w; if (!k || S.view !== "wiz") return;
  const W = S.wz;
  if (k === "wname") { W.name = e.target.value; W.auto = ""; const n = $("wnext"); if (n) n.disabled = !nameOk(W); const f = $("wfold"); if (f) f.innerHTML = dupName(W) ? `<div class="warn">A ${esc(W.con)} game with this name is already listed.</div>` : ""; return; }
  W.f[k] = e.target.value;
  if (k === "links" && $("cflinks")) $("cflinks").innerHTML = linkList(e.target.value);
  if (k === "name") { const ok = e.target.value.trim().length > 0; ["cfsave", "cfq"].forEach(i => { if ($(i)) $(i).disabled = !ok; }); }
});
