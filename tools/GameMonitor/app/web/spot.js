"use strict";
// Game Monitor: a rented AWS Spot server taken back (gm_spot.py). A game's page says so in one sentence with a Continue button, and a rented
// machine's card on the Machines page has the tick box that installs the watcher on it and shows when AWS took it back.
// Nearest existing: hosts.js idleBox() (the idle-shutdown tick under a rented machine's card): same shape, another setting.

// The last run was cut off because AWS took its server back: not a failure, so no Try again / agent note. r.spot.say is the sentence.
function spotResult(g, r, i) {
  const rr = S.run[rkey(g.id, i)] || {}, cur = (rr.picks || []).find(p => p.ok && p.m === r.machine), sp = r.spot || {};
  const btn = cur ? `<button class="b pri"${at("rstart", {g: g.id, m: cur.m, i})}>Continue</button>` : `<button class="b pri" disabled>Continue</button>`;
  return `<h3>Last result</h3><div class="note">${esc(sp.say || "AWS took the server back.")} <span class="mu">(${esc(r.machine)}, ${when(r.started)})</span></div>
   <div class="row" style="margin-top:6px">${btn}${cur ? "" : `<span class="mu">Continue works once ${esc(r.machine)} is back and checked: press Check this machine on the Machines page.</span>`}</div>
   ${det(`<div>Pressing Continue carries on from the functions already done; nothing done so far is repeated.</div>` + logBlock(r))}`;
}

// Under a rented machine's card: "Watch for AWS taking this server back (Spot servers)", off by default, and what the last note said.
function spotBox(h) {
  const sp = h.spot || {}, res = sp.result;
  return `<label class="chk"><input type="checkbox"${sp.on ? " checked" : ""}${at("hspot", {n: h.name, on: sp.on ? "" : "1"})}> Watch for AWS taking this server back (Spot servers)</label>
    ${sp.line ? `<div class="${sp.taken ? "warn" : "mu"}">${esc(sp.line)}</div>` : ""}${res && res.ok === false ? `<div class="mu">${esc(res.plain)}</div>` : ""}`;
}

Object.assign(A, {
  hspot: async d => { try { const r = await api("/api/hosts/spot", {name: d.n, on: d.on ? 1 : 0}); S.pg.hosts = r; say(r.said); } catch (e) { say(String(e.message || e)); } },
});
