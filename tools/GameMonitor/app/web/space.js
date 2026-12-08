"use strict";
// Game Monitor: "Games on this machine" under each machine on the Machines page: the free space, each game's folder size, where its
// results are, and Bring back and clear / Clear from <machine>. Data: /api/space (gm_space.py, from its cached disk check; the page never
// asks a machine on its own). A press of the button asks once more, then starts a tracked run (tools/AutoOnboard/onboard_bring.py).
// Nearest existing: hosts.js hostBox (a machine's status line and its one next action) - this adds the games on it.

S.spConf = S.spConf || "";
const spaceOf = n => ((S.pg.space || {}).machines || {})[n];
const gbs = x => x >= 10 ? Math.round(x) + " GB" : x.toFixed(1) + " GB";

function spJob(j, m) {
  if (!j) return "";
  const last = j.lines.length ? esc(j.lines[j.lines.length - 1]) : "Starting...";
  if (j.running) return `<div class="note"><b>${j.clear ? "Bringing back and clearing" : "Bringing back"}.</b> ${last} <span class="mu">It carries on if you close this page.</span></div>
    <ul class="cl mu" style="font-size:12px">${j.lines.map(t => `<li>${esc(t)}</li>`).join("")}</ul>`;
  if (j.ok) return `<div class="okbar">${j.clear ? "Done. The results are on this laptop and the game is cleared from " + esc(m) + "." : "Done. The results are on this laptop; " + esc(m) + " is as it was."}</div>`;
  return `<div class="warn">It stopped: ${esc(j.msg || "it did not finish")}</div>`;
}

function spRow(m, r) {
  const k = m + "|" + r.gid, ask = S.spConf === k;
  const btn = r.action === "bring" ? `<button class="b sm"${at("spask", {k})}>Bring back and clear</button>`
    : r.action === "clear" ? `<button class="b sm"${at("spask", {k})}>Clear from ${esc(m)}</button>` : "";
  const run = r.job && r.job.running;
  const sure = ask && !run ? `<div class="note">${r.action === "clear" ? `This laptop already has everything ${esc(r.name)} keeps on ${esc(m)}. This deletes its folder there (${gbs(r.gb)}), after checking once more.`
      : `This copies ${esc(r.name)}'s results from ${esc(m)} to this laptop, checks the copy, and only then deletes its folder on ${esc(m)} (${gbs(r.gb)} freed). If anything fails, ${esc(m)} is left as it is.`}
    <div class="row" style="margin-top:6px"><button class="b sm dng"${at("spgo", {m, g: r.gid, c: 1})}>${r.action === "clear" ? "Clear from " + esc(m) : "Bring back and clear"}</button>
    ${r.action === "bring" ? `<button class="b sm"${at("spgo", {m, g: r.gid, c: 0})}>Bring back, keep it there</button>` : ""}<button class="b sm"${at("spask", {k: ""})}>Cancel</button></div></div>` : "";
  return `<div class="item"><div class="row" style="justify-content:space-between"><span><b>${esc(r.name)}</b>: ${gbs(r.gb)}, ${esc(r.where)}${r.differs ? " (and the copies differ: an agent must say which is current)" : ""}</span>
    ${run ? "" : btn}</div>${sure}${spJob(r.job, m)}${det(`<div>Folder: <code>${esc(r.path)}</code>, ${r.files} files</div>`)}</div>`;
}

function spaceBox(x) {
  const s = x.name === "Main laptop" ? null : spaceOf(x.name);
  if (!s) return "";
  const head = s.checking ? `<div class="note">Reading the disk on ${esc(x.name)}. This takes up to a minute or two for big folders.</div>`
    : s.error ? `<div class="warn">${esc(s.error)}</div>`
    : s.free_gb != null ? `<div class="mu">${s.free_gb} GB free of ${s.total_gb} GB (read ${fago(s.at)})${s.partial ? "; some sizes were cut short" : ""}.</div>` : `<div class="mu">Its disk has not been read yet.</div>`;
  return `<h3>Games on this machine</h3>${head}${s.games.length ? s.games.map(r => spRow(x.name, r)).join("") : (s.free_gb != null ? `<div class="mu">No game folder is stored here.</div>` : "")}
    <div class="row" style="margin-top:6px"><button class="lk"${at("spcheck", {n: x.name})}>${s.at ? "Read the disk again" : "Read the disk"}</button></div>`;
}

const spLoad = async () => { try { S.pg.space = await api("/api/space"); } catch (e) { /* the page keeps what it has */ } };
const loadPage1 = loadPage;
loadPage = async function () { if (S.view === "mach") await spLoad(); return loadPage1(); };
setInterval(async () => {  // while a read of a disk or a bring back is going, the page follows it
  const ms = Object.values((S.pg.space || {}).machines || {});
  if (S.view !== "mach" || S.dlg || !ms.some(m => m.checking || m.games.some(r => r.job && r.job.running))) return;
  await spLoad(); draw();
}, 3000);

Object.assign(A, {
  spask: d => { S.spConf = d.k; },
  spcheck: async d => { S.pg.space = await api("/api/space/check", {name: d.n}); },
  spgo: async d => { S.spConf = ""; try { S.pg.space = await api("/api/space/bring", {name: d.m, gid: d.g, clear: +d.c, confirm: 1}); say("Started. It carries on by itself."); }
    catch (e) { say(String(e.message || e)); } },
  spnav: d => { S.spConf = d.n + "|" + d.g; go("mach"); },
});
