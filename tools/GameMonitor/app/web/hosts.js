"use strict";
// Game Monitor: Add a machine, and each added machine's one status line with its one next action (Check this machine, Set it up),
// on the Machines page. Data: /api/hosts (gm_hostjobs.py), read from the app's own files; a check or a set-up asks the machine only on his press.
// Nearest existing: machines.js card() (a machine's card: holds and what is working) - this adds the lines a machine he added needs.

S.hf = S.hf || {name: "", host: "", kit: "", games: "", os: "windows", user: ""}; S.keepOn = S.keepOn || {}; S.hidle = S.hidle || {};
const hostOf = n => ((S.pg.hosts || {}).machines || []).find(m => m.name === n);
const setupLink = p => p.needs_setup ? ` <button class="lk"${at("nav", {v: "mach"})}>Open the Machines page</button>` : "";
const HCLS = {ready: "okbar", setup: "warn", unreach: "warn", warming: "note", off: "note", unknown: "note"};  // switched off is not an error
// Beside Runs on, when the machine picked shuts itself down after the run (gm_autostop.py): one tick that keeps it on for this run only.
const keepTick = (k, cur) => cur && cur.autostop ? `<div class="mu" style="font-size:12px;margin:2px 0 4px">${esc(cur.m)} is shut down when this finishes, to save cost.
  <label style="margin-left:8px"><input type="checkbox"${S.keepOn[k] ? " checked" : ""}${at("hkeep", {k})}> Keep it on this time</label></div>` : "";

function hostBox(x) {
  const h = hostOf(x.name);
  if (!h || h.builtin) return "";
  const s = h.status || {}, su = h.setup, run = su && su.running, rm = S.hrm === h.name;
  let line, act = "";
  if (h.checking) line = `<div class="note">Checking ${esc(h.name)} now. This takes a few seconds, up to a few minutes on a machine that was just started.</div>`;
  else if (run) line = `<div class="note"><b>Setting it up.</b> ${esc(su.now || "Starting...")} <span class="mu">It carries on if you close this page.</span></div>`
    + `<ul class="cl mu" style="font-size:12px">${su.steps.slice(-6).map(t => `<li>${esc(t)}</li>`).join("")}</ul>`;
  else {
    line = `<div class="${HCLS[s.state] || "note"}">${s.state === "ready" ? "<b>Ready.</b> " : ""}${esc(s.plain || "")}</div>`;
    act = s.state === "setup" ? `<button class="b pri"${at("hsetup", {n: h.name})}>Set it up</button> <button class="lk"${at("hcheck", {n: h.name})}>Check again</button>`
      : s.state === "ready" ? `<button class="lk"${at("hcheck", {n: h.name})}>Check again</button>`
      : `<button class="b pri"${at("hcheck", {n: h.name})}>Check this machine</button>`;
  }
  const stop = `<label class="chk" style="margin-top:6px"><input type="checkbox"${h.stop_when_done ? " checked" : ""}${at("hstop", {n: h.name, on: h.stop_when_done ? "" : "1"})}>
    Shut this machine down when a run finishes</label>${h.cloud ? idleBox(h, s) + spotBox(h) : ""}`;
  const facts = s.free_gb != null ? `<div class="mu">${[s.free_gb + " GB free", s.cores && s.cores + " cores", s.ram_gb && s.ram_gb + " GB memory"].filter(Boolean).map(esc).join(", ")} at the last check.</div>` : "";
  const del = rm ? `<div class="note">This only takes ${esc(h.name)} off this list. Nothing on that machine is changed or deleted, and your ssh settings stay as they are.
      <div class="row" style="margin-top:6px"><button class="b sm dng"${at("hrmgo", {n: h.name})}>Remove it from the list</button> <button class="b sm"${at("hrm", {n: ""})}>Keep it</button></div></div>`
    : `<button class="lk"${at("hrm", {n: h.name})}>Remove from this list</button>`;
  return `<div style="margin:6px 0">${line}<div class="row" style="margin-top:6px">${act}</div></div>${facts}${stop}
    ${det(`<div>SSH nickname: <code>${esc(h.host)}</code> (the key and address stay in your own ssh settings; the app keeps only this name)</div>
      <div>Kit folder there: <code>${esc(h.kit)}</code></div><div>Games folder there: <code>${esc(h.games)}</code></div>
      ${(s.missing || []).length ? `<div>Missing: ${esc(s.missing.join(", "))}</div>` : ""}${s.detail ? `<div>ssh said: <code>${esc(s.detail)}</code></div>` : ""}
      ${su ? `<div>Set-up log: <code>${esc(su.log)}</code></div>` : ""}`)}<div style="margin-top:4px">${del}</div>`;
}

// "Shut this machine down when idle": its own tick and minutes (machine_setup.py --idle-stop, set by gm_hostjobs.idle_route); the line
// under it is what the machine said at its last check.
function idleBox(h, s) {
  const on = !!h.idle_stop_minutes, v = S.hidle[h.name] != null ? S.hidle[h.name] : (h.idle_stop_minutes || 10), i = h.idle || {};
  const now = "idle_stop_minutes" in s ? (s.idle_stop_minutes ? `Shuts down after ${s.idle_stop_minutes} idle minutes` : "Stays on until you stop it") + " (at the last check)." : "";
  return `<label class="chk"><input type="checkbox"${on ? " checked" : ""}${at("hidle", {n: h.name, on: on ? "" : "1"})}> Shut this machine down when idle for
    <input type="number" min="5" max="120" data-hidle="${esc(h.name)}" value="${esc(String(v))}" style="width:56px"> minutes</label>
    <div class="mu">${esc(i.ok === false ? i.plain : now)}</div>`;
}

function addMachineCard() {
  const f = S.hf, lin = f.os === "linux", d = (S.pg.hosts || {}).defaults || {},
    inp = (k, ph) => `<input data-hf="${k}" value="${esc(f[k] || "")}" placeholder="${esc(ph)}" style="width:100%;max-width:420px">`;
  return `<div class="card"><h2>Add a machine</h2>
   <div class="mu">A Windows or Linux computer you can reach with ssh from this laptop. The app keeps only its name and nickname.</div>
   <div class="row" style="margin-top:8px"><b>System:</b>
    <button class="pill${!lin ? " on" : ""}"${at("hos", {os: "windows"})}>Windows</button>
    <button class="pill${lin ? " on" : ""}"${at("hos", {os: "linux"})}>Linux</button></div>
   <div style="margin-top:8px"><b>Name</b><br>${inp("name", lin ? "for example LinuxProof" : "for example AWS server")}</div>
   <div style="margin-top:8px"><b>SSH nickname</b><br>${inp("host", "for example aws")}
    <div class="mu">The name after <code>ssh</code> that already works in a terminal, for example <code>aws</code>.</div></div>
   ${lin ? `<div style="margin-top:8px"><b>SSH user</b><br>${inp("user", "ubuntu")}</div>` : ""}
   <details style="margin-top:8px"><summary>More options</summary>
    <div style="margin-top:6px">Kit folder there<br>${inp("kit", lin ? "/home/ubuntu/dp/.work/gm" : (d.kit || ""))}</div>
    <div style="margin-top:6px">Games folder there<br>${inp("games", lin ? "/home/ubuntu/dp/games" : (d.games || ""))}</div>
    <div class="mu">Leave them blank to use the default ${lin ? "Linux" : "Windows"} paths.</div></details>
   <label class="chk" style="margin-top:8px"><input type="checkbox"${f.cloud ? " checked" : ""}${at("hcloud")}> This is a rented cloud server (costs money while on)</label>
   ${f.cloud ? `<label class="chk" style="margin-left:22px"><input type="checkbox"${f.stop !== false ? " checked" : ""}${at("hstopnew")}> Shut it down when a run finishes</label>
     <label class="chk" style="margin-left:22px"><input type="checkbox"${f.idleOn !== false ? " checked" : ""}${at("hidlenew")}> Shut it down when idle for
     <input type="number" min="5" max="120" data-hf="idle" value="${esc(String(f.idle || 10))}" style="width:56px"> minutes</label>` : ""}
   <div class="row" style="margin-top:10px"><button class="b pri"${at("hadd")}>Add and check it</button></div></div>`;
}

const hostsLoad = async () => { try { S.pg.hosts = await api("/api/hosts"); } catch (e) { /* the page keeps what it has */ } };
const loadPage0 = loadPage;
loadPage = async function () { if (S.view === "mach") await hostsLoad(); return loadPage0(); };
setInterval(async () => {  // while a check or a set-up is going, the card follows it
  const ms = (S.pg.hosts || {}).machines || [];
  if (S.view !== "mach" || S.dlg || !ms.some(m => m.checking || (m.setup && m.setup.running))) return;
  await hostsLoad(); draw();
}, 3000);
document.addEventListener("input", e => { const k = e.target.dataset && e.target.dataset.hf; if (k) S.hf[k] = e.target.value;
  const n = e.target.dataset && e.target.dataset.hidle; if (n) S.hidle[n] = e.target.value; });
const idleSet = async (n, minutes) => { try { const r = await api("/api/hosts/idle", {name: n, minutes}); S.pg.hosts = r; delete S.hidle[n]; say(r.said); }
  catch (e) { say(String(e.message || e)); } draw(); };
document.addEventListener("change", e => { const n = e.target.dataset && e.target.dataset.hidle, h = n && hostOf(n);
  if (h && h.idle_stop_minutes) idleSet(n, e.target.value); });  // a new number on a ticked box takes effect at once

Object.assign(A, {
  hadd: async () => { const f = S.hf, lin = f.os === "linux", d = (S.pg.hosts || {}).defaults || {};
    const r = await api("/api/hosts/add", {name: f.name, host: f.host, os: f.os || "windows", user: lin ? (f.user || "ubuntu") : "",
      kit: f.kit || (lin ? "" : d.kit), games: f.games || (lin ? "" : d.games), cloud: f.cloud ? 1 : 0, stop: f.cloud && f.stop !== false ? 1 : 0,
      idle: f.cloud && f.idleOn !== false ? (f.idle || 10) : "off"});
    S.pg.hosts = r; S.hf = {name: "", host: "", kit: "", games: "", os: "windows", user: ""}; S.showAdd = false; S.pg.mach = await api("/api/machines"); say(r.said); },
  haddtog: () => { S.showAdd = !S.showAdd; },
  hos: d => { S.hf.os = d.os === "linux" ? "linux" : "windows"; if (S.hf.os === "linux" && !S.hf.user) S.hf.user = "ubuntu"; },
  hcheck: async d => { S.pg.hosts = await api("/api/hosts/check", {name: d.n}); },
  hsetup: async d => { S.pg.hosts = await api("/api/hosts/setup", {name: d.n}); say("Setting up " + d.n + ". It carries on by itself."); },
  hrm: d => { S.hrm = d.n; },
  hcloud: () => { S.hf.cloud = !S.hf.cloud; S.hf.stop = S.hf.cloud ? true : false; },
  hstopnew: () => { S.hf.stop = S.hf.stop === false; },
  hidlenew: () => { S.hf.idleOn = S.hf.idleOn === false; },
  hidle: d => idleSet(d.n, d.on ? (S.hidle[d.n] || 10) : "off"),
  hstop: async d => { const r = await api("/api/hosts/autostop", {name: d.n, on: d.on ? 1 : 0}); S.pg.hosts = r; say(r.said); },
  hkeep: d => { S.keepOn[d.k] = !S.keepOn[d.k]; },
  hrmgo: async d => { const r = await api("/api/hosts/remove", {name: d.n}); S.hrm = ""; S.pg.hosts = r; S.pg.mach = await api("/api/machines"); say(r.said); },
});
