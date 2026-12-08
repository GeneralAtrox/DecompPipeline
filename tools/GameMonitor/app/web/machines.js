"use strict";
// Game Monitor, slice 6: the Machines page (holds, what is working now, Pause everything) and the Storage page (list only).
// Data: /api/machines and /api/storage, read from the run registry's files; nothing here asks another laptop anything.
// Nearest existing: mockup/machines.js and storage.js (same words; those drew example data and a mockup-only pause).

S.pg = S.pg || {};
const fsize = b => b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : b >= 1e6 ? (b / 1e6).toFixed(1) + " MB" : b >= 1e3 ? Math.round(b / 1e3) + " KB" : b + " bytes";
const fdate = t => t ? new Date(t * 1000).toLocaleString("en-GB", {day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"}) : NOREC;
const fago = t => { const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60)); return m < 1 ? "just now" : m < 60 ? m + " min ago" : Math.round(m / 60) + " h ago"; };

function workLine(w) {
  const where = w.kind === "game" ? "" : w.remote ? (w.read ? ` (as last read ${fago(w.read)}; the app does not ask that laptop on its own)` : ` (that laptop has not been read yet)`) : "";
  return `<li><b>${esc(w.game)}</b>: ${esc(w.what)}, started ${esc(fago(w.started))}${esc(where)}</li>`;
}

function machinesPage() {
  const m = S.pg.mach;
  if (!m) return `<h1>Machines</h1><div class="mu">Reading what the app started...</div>`;
  const runs = m.working.filter(w => w.kind === "run"), games = m.working.filter(w => w.kind === "game");
  const added = m.machines.filter(x => x.added), local = m.machines.filter(x => !x.added);
  const localCard = x => `<div class="card"><div class="row" style="justify-content:space-between"><h2 style="margin:0">${esc(x.name)}</h2>
    ${x.hold ? `<span class="badge warn">On hold</span>` : `<span class="badge ok">Ready</span>`}</div>
    <div style="margin-top:6px">${x.work.length ? `<ul class="cl">${x.work.map(workLine).join("")}</ul>` : `<div class="mu">Idle</div>`}</div>
    ${det(`${x.hold_file ? `<div>Hold file: <code>${esc(x.hold_file)}</code></div>` : ""}${x.checkout ? `<div>Job folder: <code>${esc(x.checkout)}</code></div>` : ""}`)}</div>`;
  const serverCard = x => `<div class="card">${cloudBox(x) || (`<h2>${esc(x.name)}</h2>` + hostBox(x) + spaceBox(x))}</div>`;
  return `<div class="row" style="justify-content:space-between;margin-bottom:10px">
    <h1 style="margin:0">Machines</h1>
    <div class="row">
      <button class="b"${at("haddtog")}>${S.showAdd ? "Close Add machine" : "+ Add a machine"}</button>
      <button class="b dng"${m.working.length ? at("pauseopen") : " disabled"}>Pause everything</button>
    </div></div>
  ${S.showAdd ? addMachineCard() : ""}
  ${added.length ? added.map(serverCard).join("") : ""}
  <h3>Local machines</h3>
  <div class="grid g3">${local.map(localCard).join("")}</div>
  <details style="margin-top:10px"><summary>Automatic run &amp; machine tick settings</summary>${autoSettings()}</details>
  ${det(`<div>Pause everything stops each run by its recorded PID (${runs.length} run${runs.length === 1 ? "" : "s"}, ${games.length} game${games.length === 1 ? "" : "s"} active).</div>`)}`;
}

function pauseDlg() {
  const D = S.dlg, m = S.pg.mach, runs = m.working.filter(w => w.kind === "run"), games = m.working.filter(w => w.kind === "game");
  return `<h2>Pause everything</h2><div class="mu">This stops these runs now. What they did so far is kept in their logs.</div>
  ${runs.length ? `<h3>Runs the app started (${runs.length})</h3><ul class="cl">${runs.map(w => `<li><b>${esc(w.game)}</b>: ${esc(w.what)} on ${esc(w.machine)}</li>`).join("")}</ul>` : `<div class="mu">No run is going.</div>`}
  ${games.length ? `<h3>Games you started from here</h3>${games.map(w => `<label class="chk"><input type="checkbox"${(D.vis || []).includes(w.gid) ? " checked" : ""}${at("pausevis", {g: w.gid})}>
    Also stop ${esc(w.game)} (it is open on your laptop; left alone unless you tick it)</label>`).join("")}` : ""}
  <div class="row" style="margin-top:12px;justify-content:flex-end"><button class="b"${at("close")}>Cancel</button>
  <button class="b dng"${at("pausego")}>Stop ${runs.length} run${runs.length === 1 ? "" : "s"}${(D.vis || []).length ? " and the game" : ""}</button></div>`;
}

function storagePage() {
  const s = S.pg.store;
  if (!s) return `<h1>Storage</h1><div class="mu">Counting...</div>`;
  const total = s.games.reduce((a, g) => a + g.size, 0);
  const rp = (id, game) => `<button class="b sm"${at("pcopy", {id: "st:" + id, n: "Game Monitor run logs", x: "Remove the Game Monitor's spent run logs and run temp folders for " + game + ": only the files inside its .work\\gm-runs and .work\\tmp\\gm-run that no running run uses, and nothing else. List what you removed and how much space it freed."})}>${S.copied === "st:" + id ? "&#10004; Copied" : "Copy prompt to remove"}</button>`;
  return `<h1>Storage</h1>
  <div class="note">A list only: nothing here deletes anything. To remove something, copy the prompt and give it to an agent.</div>
  <div class="card"><h2>What the app's own runs left on this laptop</h2>
  ${s.games.length ? `<div>${esc(fsize(total))} in ${s.games.length} game${s.games.length === 1 ? "" : "s"}.${s.none ? ` <span class="mu">${s.none} more have nothing left.</span>` : ""}</div>
   ${s.games.map(g => `<div class="item"><div class="row" style="justify-content:space-between"><b>${esc(g.game)}</b><span>${esc(fsize(g.size))} &middot; ${g.files} files &middot; newest ${esc(fdate(g.newest))}</span></div>
     <div class="row" style="margin-top:4px">${rp(g.gid, g.game)}</div>${det(g.parts.map(p => `<div><code>${esc(p.path)}</code>: ${esc(fsize(p.size))}, ${p.files} files</div>`).join(""))}</div>`).join("")}`
   : `<div class="mu">The app's own runs have left nothing in any game's folder.</div>`}</div>
  <div class="card"><h2>On laptop2 and MAGNUS</h2><div class="mu">How big the job folders are on the other laptops is ${NOREC}.</div>
   ${s.remote.map(r => `<div class="kv"><span>${esc(r.machine)}</span><span>${r.runs ? r.runs + " run" + (r.runs === 1 ? "" : "s") + " recorded; " : "no runs recorded; "}size ${NOREC}</span></div>
     ${det(`<div>The app's job folder: ${r.checkout ? `<code>${esc(r.checkout)}</code>` : NOREC}</div>${r.folders.map(f => `<div>Run folder: <code>${esc(f)}</code></div>`).join("")}`)}`).join("")}</div>`;
}

Object.assign(A, {
  pauseopen: () => { S.dlg = {type: "pause", vis: []}; },
  pausevis: d => { const v = S.dlg.vis, i = v.indexOf(d.g); if (i < 0) v.push(d.g); else v.splice(i, 1); },
  pausego: async () => {
    const m = S.pg.mach, r = await api("/api/machines/pause", {confirm: 1, runs: m.working.filter(w => w.kind === "run").map(w => w.id), visible: S.dlg.vis});
    S.dlg = null; S.pg.mach = await api("/api/machines");
    say(r.failed.length ? "Could not stop: " + r.failed.join("; ") : r.stopped.length ? "Stopped " + r.stopped.length + "." : "Nothing was running.");
  },
});
