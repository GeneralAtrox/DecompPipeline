"use strict";
// Game Monitor, slice 1: the fix queue page and the Add a task dialog. Items live on disk (one file each); the helper keeps the order.
// Nearest existing: mockup/pages.js, qorder.js, addtask.js (same wording; those redraw every item and keep everything in memory).

const XTYPES = [["problem", "A problem"], ["new", "Something new"], ["research", "Research"], ["tool", "A change to a tool"]];
const XPH = {problem: "what you did and what you saw", new: "what you would like added", research: "what you want found out and reported", tool: "what you want changed in the tool"};
const XINTRO = {problem: "Say what you did and what you saw. Your words go on the fix queue as written, with its prompt.",
  new: "Your words go on the fix queue as written, with its prompt.", tool: "Your words go on the fix queue as written, with its prompt.",
  research: "An agent reads and reports. It changes nothing and copies nothing into our projects. What it finds comes back as a list you can tick."};
const posWord = n => n === 1 ? "Next" : ord(n);

const whereOf = q => q.bw1 ? "Black & White 1 · " + q.bw1 : q.gid ? (game(q.gid) ? game(q.gid).name : q.gid) + (q.step != null ? " · " + STEPS[q.step].n : "")
  : q.con ? "Console support: " + q.con : "Tools" + (q.tn ? ": " + q.tn : "");
const groupOf = q => q.bw1 ? "Black & White 1" : q.gid ? (game(q.gid) ? game(q.gid).name : q.gid) : q.con ? q.con + " (console)" : "Tools";

// The build a fix made: the go-live checks compare it with the live build. A build only named in the report text waits for his yes.
function buildOf(q) {
  if (q.build) return `<div class="mu">The fix's new build is ready for the go-live checks (step 6).</div>`;
  if (!q.build_seen) return "";
  return `<div class="row"><span>The agent's report names a new build.</span><button class="b sm"${at("qusebuild", {q: q.id})}>Use it for the go-live checks</button></div>`;
}

function itemCard(q, queuedCount) {
  const sm = (t, a, cls, dis) => `<button class="b sm ${cls || ""}"${at(a, {q: q.id})}${dis ? " disabled" : ""}>${t}</button>`;
  const cp = sm(S.copied === q.id ? "&#10004; Copied" : "Copy prompt", "copy"), b = [cp, agentBtn(q)];
  if (q.s === "queued") b.push(q.pos > 1 ? sm("Work on this next", "qtop") : "", sm("&#9650;", "qup", "", q.pos === 1), sm("&#9660;", "qdn", "", q.pos === queuedCount),
    sm("Take off the queue", "qoff"), sm("Close", "qclose"));
  if (q.s === "ready") b.push(sm("Fixed: close it", "qfixed", "pos"), sm("Not fixed: back on the queue", "qnotfixed"));
  if (q.s === "off") b.push(sm("Put it back on the queue", "qback", "pri"), sm("Close", "qclose"));
  if (q.s === "closed") b.push(sm("Reopen: it came back", "qreopen"));
  if (q.s !== "closed") b.push(sm("Add a note", "qnote"));
  const badge = q.s === "ready" ? `<span class="badge ok">Fix ready: your test</span>` : q.s === "queued" ? `<span class="badge ${q.pos === 1 ? "ok" : "nt"}">${posWord(q.pos)}</span> <span class="badge nt">on the queue</span>`
    : `<span class="badge ${q.s === "off" ? "bad" : "ok"}">${q.s === "off" ? "taken off by you" : "closed"}</span>`;
  const sum = q.s === "ready" ? "An agent says it is fixed. Try it, then say Fixed or Not fixed." : q.s === "queued" ? (agActive(q.id) ? "" : `Waiting for an agent (${q.pos === 1 ? "next" : ord(q.pos)} in line).`) : q.s === "off" ? "You took it off the queue. Nothing works on it." : "Closed by you.";
  return `<div class="item"><div class="row" style="justify-content:space-between"><b>${esc(q.text.length > 110 ? q.text.slice(0, 107) + "..." : q.text)}</b><span>${badge}</span></div>
  <div class="mu">${esc(whereOf(q))}</div>${sum ? `<div>${sum}</div>` : ""}${q.notes.length ? `<div class="mu">${q.notes.length} note${q.notes.length > 1 ? "s" : ""}</div>` : ""}
  ${q.s === "ready" && q.report ? `<div class="quote">${esc(q.report)}</div>` : ""}${buildOf(q)}${agentLine(q)}<div class="row" style="margin-top:4px">${b.join("")}</div>${noticedBox(q)}
  <details class="ag" data-q="${q.id}"><summary>Details (for agents)</summary><div>${q.id}: ${esc(XTYPES.find(t => t[0] === q.type)[1])}, made ${esc(q.made)}</div>
   ${q.notes.map(n => `<div class="quote">Your note: ${esc(n)}</div>`).join("")}${q.hist.map(h => `<div class="mu">${esc(h.when)}: ${esc(h.what)}</div>`).join("")}
   <div class="mu">An agent reports a finished fix with POST /api/queue/${q.id}/report (text, build: the exe it made, noticed: [lines]) and header X-GM: 1.</div>${q.build || q.build_seen ? `<div>Build: <code>${esc(q.build || q.build_seen)}</code>${q.build ? "" : " (named in the report text, not confirmed)"}</div>` : ""}<div>Prompt:</div><pre id="pr-${q.id}">(open to load)</pre></details></div>`;
}

function queuePage() {
  const names = ["All", ...new Set(S.queue.map(groupOf))].sort((a, b) => a === "All" ? -1 : b === "All" ? 1 : a.localeCompare(b));
  const mine = S.queue.filter(q => S.qf === "All" || groupOf(q) === S.qf);
  const openN = mine.filter(openQ).length, doneN = mine.length - openN, nq = S.queue.filter(openQ).length;
  const list = mine.filter(q => S.qv === "Open" ? openQ(q) : !openQ(q));
  const rank = {ready: 0, queued: 0, off: 1, closed: 2};
  list.sort((a, b) => rank[a.s] - rank[b.s] || (a.s === "queued" && b.s === "queued" ? a.pos - b.pos : b.id.localeCompare(a.id)));
  const pill = (v, n) => `<button class="pill ${S.qv === v ? "on" : ""}"${at("qview", {v})}>${v} (${n})</button>`;
  const shown = list.slice(0, S.qshow);
  return `<div class="row" style="justify-content:space-between"><h1>Fix queue</h1><button class="b sm"${at("xadd", {})}>Add a task</button></div>
  <div class="note">Agents read the queue and take items with their prompt attached. Agents take items from the top.</div>${agentsBar()}
  <div class="row" style="margin-bottom:8px"><select id="qf" style="width:auto">${names.map(n => `<option${n === S.qf ? " selected" : ""}>${esc(n)}</option>`).join("")}</select>
   ${pill("Open", openN)}${pill("Closed", doneN)}</div>
  ${shown.map(q => itemCard(q, nq)).join("") || "Nothing here."}
  ${list.length > shown.length ? `<button class="b"${at("qmore")}>Show ${Math.min(50, list.length - shown.length)} more (${list.length - shown.length} not shown)</button>` : ""}`;
}

function taskDlg() {
  const D = S.dlg, g = D.where.startsWith("gid:") && game(D.where.slice(4));
  const pills = XTYPES.map(([k, t]) => `<button class="pill${D.ty === k ? " on" : ""}"${at("xtype", {t: k})}>${t}</button>`).join("");
  const opt = (v, t, cur) => `<option value="${esc(v)}"${String(cur) === String(v) ? " selected" : ""}>${esc(t)}</option>`;
  let where = "";
  if (D.free) where = `<h3>Where</h3><select data-in="where">${opt("tl:", "The tools", D.where)}${S.world.consoles.map(c => opt("con:" + c.name, c.name + " (console)", D.where)).join("")}
    ${S.world.games.map(x => opt("gid:" + x.id, x.name, D.where)).join("")}</select>`;
  const stepSel = D.where.startsWith("gid:") ? `<h3>Which step</h3><select data-in="step">${opt("", "Not about one step", D.step)}${STEPS.map((s, i) => i === 4 ? "" : opt(i, i + 1 + ". " + s.n, D.step)).join("")}</select>` : "";
  const gid = D.where.startsWith("gid:") ? D.where.slice(4) : "";
  // The list is fetched each time the dialog opens (kept on the dialog, not on the page), so a state saved a minute ago is there;
  // the newest one is linked unless he chose otherwise: "the save state you just made".
  D.ss = D.ss || {};
  if (gid && D.ty === "problem" && !D.ss[gid]) { D.ss[gid] = {files: []}; api("/api/savestates", {gid}).then(r => { D.ss[gid] = r; if (D.state == null && r.files.length) D.state = r.files[0].name; draw(); }).catch(() => {}); }
  const fs = gid && D.ty === "problem" ? D.ss[gid].files : [];
  const ss = gid && D.ty === "problem" ? `<h3>Link a save state (optional)</h3>${fs.length ? `<select data-in="state">${opt("", "No save state", D.state || "")}${fs.map(f => opt(f.name, f.name + " (" + f.when + ")", D.state || "")).join("")}</select>
    <div class="mu">From the game's own save-state folder, the newest one first (the one you just made). An agent can then start the game right where you saw the problem.</div>` : `<div class="mu">This game has no save states yet. Save one in the game, then open this again.</div>`}` : "";
  const tool = D.ty === "tool" || D.where === "tl:" ? `<h3>Which tool (optional)</h3><input type="text" data-in="tn" value="${esc(D.tn)}" placeholder="the tool's name">` : "";
  const name = D.free ? "" : ": " + esc(g ? g.name : D.where.startsWith("con:") ? D.where.slice(4) + " console" : "Tools");
  return `<h2>Add a task${name}</h2><div class="row">${pills}</div><div class="mu" style="margin-top:6px">${XINTRO[D.ty]}</div>
  <h3>What do you want?</h3><textarea id="dtxt" rows="4" data-in="txt" placeholder="${esc(XPH[D.ty])}">${esc(D.txt)}</textarea>${where}${stepSel}${ss}${tool}
  <div class="row" style="margin-top:12px;justify-content:flex-end"><button class="b"${at("close")}>Cancel</button><button class="b"${at("xcopy")}>Copy prompt</button>
  <button class="b pri" id="dok"${at("xok")}${D.txt.trim().length < 3 ? " disabled" : ""}>Put it on the fix queue</button></div>`;
}

function noteDlg() {
  const D = S.dlg, re = D.kind === "reopen" || D.kind === "notfixed", nf = D.kind === "notfixed";
  return `<h2>${nf ? "Not fixed" : re ? "Reopen: it came back" : "Add a note"}</h2><div class="mu">${nf ? "What do you still see? It goes back on the queue with your words." : re ? "What do you see again? It goes back on the queue with your words." : "Kept as written and given to the agent."}</div>
  <textarea id="dtxt" rows="3" data-in="txt" placeholder="${re ? "what you see again (optional)" : "your note"}">${esc(D.txt)}</textarea>
  <div class="row" style="margin-top:12px;justify-content:flex-end"><button class="b"${at("close")}>Cancel</button>
  <button class="b pri"${at("nok")}>${re ? "Put it back on the queue" : "Add the note"}</button></div>`;
}

// The item a dialog would make: what Copy prompt copies before it is on the queue, and what Put it on the fix queue saves.
function draftOf(D) {
  const [kind, id] = D.where.split(":"), d = {type: D.ty, text: D.txt};
  if (kind === "gid") { d.gid = id; if (D.step !== "" && D.step != null) d.step = +D.step; } else if (kind === "con") d.con = id; else d.tl = 1;
  if (D.ty === "tool" || kind === "tl") d.tn = D.tn;
  if (kind === "gid" && D.ty === "problem" && D.state) d.state = D.state;  // a file name from the listed folder; the helper turns it into the path
  return d;
}
