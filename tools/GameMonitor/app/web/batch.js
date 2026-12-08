"use strict";
// Game Monitor: under a server's queue on the Machines page: "Add several games" (every disc found for the consoles a queue takes, tick the ones to send, one press
// adds them) and "Batch results" (how each finished game went and what stopped its functions, across games). Data: /api/srvq/discs,
// /api/srvq/addmany (gm_srvbatch.py), /api/batch (gm_batchview.py, tools/batch_summary.py). Nothing here starts a server or a queue.
// Nearest existing: cloud.js queueBox (add one game from a list); this adds many at once and shows the results.

S.cb = S.cb || {};
const cbOf = n => S.cb[n] || (S.cb[n] = {open: false, rows: null, tick: {}, machines: null, share: false, res: null, resOpen: false, cov: true, con: "", showLocal: false});

function batchRow(n, r, b) {
  const on = b.tick[r.key] != null ? b.tick[r.key] : r.tick;
  const tag = r.in_bucket === true ? "ready in S3" : r.in_bucket === false ? "local only (needs upload)" : (r.packed ? "packed" : "");
  return `<li><label><input type="checkbox" data-cbx="${esc(n)}|${esc(r.key)}"${on ? " checked" : ""}${r.can ? "" : " disabled"}> <b>${esc(r.name)}</b></label>
    <span class="mu">${esc(r.size_h)}${tag ? " · " + esc(tag) : ""}${r.state ? " · " + esc(r.state) : ""}${r.why ? " · " + esc(r.why) : ""}</span></li>`;
}

function batchAdd(x, q) {
  const n = x.name, b = cbOf(n);
  if (!b.open) return `<button class="b sm"${at("cbopen", {n})}>Add several games</button>`;
  if (!b.rows) return `<div class="mu" style="margin-top:8px">Looking for discs...</div>`;
  const allRows = b.has_bucket && !b.showLocal ? b.rows.filter(r => r.in_bucket === true) : b.rows;
  const hiddenLocal = b.has_bucket ? b.rows.filter(r => r.in_bucket === false).length : 0;
  const cons = (b.consoles || []).filter(c => allRows.some(r => (r.con || "") === c));
  const curCon = (b.con && (b.con === "ALL" || cons.includes(b.con))) ? b.con : (cons[0] || "ALL");
  const shown = curCon === "ALL" ? allRows : allRows.filter(r => (r.con || "") === curCon);
  const left = shown.filter(r => (b.tick[r.key] != null ? b.tick[r.key] : r.tick) && r.can).length, ms = b.machines || [];
  const pills = cons.length > 1
    ? `<div class="row" style="margin:6px 0">${cons.map(c => `<button class="pill${curCon === c ? " on" : ""}"${at("cbcon", {n, c})}>${esc(c)} (${allRows.filter(r => (r.con || "") === c).length})</button>`).join("")}
       <button class="pill${curCon === "ALL" ? " on" : ""}"${at("cbcon", {n, c: "ALL"})}>All (${allRows.length})</button></div>` : "";
  const share = ms.length > 1 ? `<div style="margin-top:6px"><label><input type="checkbox" data-cbs="${esc(n)}"${b.share ? " checked" : ""}> Share across servers</label>
    ${b.share ? `<div class="row">${ms.map(m => `<label><input type="checkbox" data-cbm="${esc(n)}|${esc(m)}"${(b.pick || ms).includes(m) ? " checked" : ""}> ${esc(m)}</label>`).join("")}</div>` : ""}</div>` : "";
  const pend = (b.pending || []).map(p => `<li><b>${esc(p.name)}</b>: ${esc(p.line)} <span class="mu">(for ${esc(p.machine)})</span>${p.state === "failed" ? ` <button class="lk"${at("cbpend", {n, k: p.key})}>Take off</button>` : ""}</li>`).join("");
  return `<div class="sub" style="width:100%;margin-top:8px"><h3>Add several games</h3>
    ${pills}
    <div class="row" style="margin:4px 0">
      <button class="b sm"${at("cball", {n, c: curCon, v: "1"})}>Select all</button>
      <button class="b sm"${at("cball", {n, c: curCon, v: ""})}>Select none</button>
      ${hiddenLocal ? `<label class="mu" style="font-size:12px"><input type="checkbox" data-cbloc="${esc(n)}"${b.showLocal ? " checked" : ""}> Show ${hiddenLocal} local-only (not in S3)</label>` : ""}
    </div>
    ${pend ? `<ul class="cl">${pend}</ul>` : ""}
    <ul class="cl" style="max-height:320px;overflow:auto">${shown.map(r => batchRow(n, r, b)).join("") || "<li>No ready discs found.</li>"}</ul>
    ${share}
    <div style="margin-top:6px"><label><input type="checkbox" data-cbc="${esc(n)}"${b.cov ? " checked" : ""}> Translator coverage only</label></div>
    <div class="row" style="margin-top:8px"><button class="b pri"${left ? at("cbadd", {n, c: curCon}) : " disabled"}>Add ticked games${left ? " (" + left + ")" : ""}</button>
    <button class="lk"${at("cbclose", {n})}>Close</button></div></div>`;
}

function batchResults(x, q) {
  if (!(q.items || []).some(i => i.state === "done" || i.state === "failed")) return "";
  const n = x.name, b = cbOf(n);
  if (!b.resOpen) return `<div class="row" style="margin-top:8px"><button class="b sm"${at("cbres", {n})}>Batch results</button></div>`;
  const r = b.res;
  if (!r) return `<div class="mu" style="margin-top:8px">Reading the results...</div>`;
  const t = r.totals || {};
  const rows = (r.games || []).map(g => `<tr><td>${esc(g.name)}</td><td>${esc(g.reached)}${g.onboard_failed.length ? " (stopped at " + esc(g.onboard_failed[0].stage) + ")" : ""}</td><td>${g.functions == null ? "-" : g.functions}</td>
    <td>${g.PASS}</td><td>${g.FAIL}</td><td>${g.NOTRANSLATE}</td><td>${g.other}</td><td>${g.cost != null ? usd(g.cost) : ""}</td></tr>`).join("");
  const cs = (r.causes || []).slice(0, 5).map(c => `<li><b>${c.functions}</b> functions in ${c.games} game${c.games === 1 ? "" : "s"}: ${esc(c.cause)}</li>`).join("");
  return `<div style="margin-top:8px"><h3>Batch results</h3><div>${t.games} games (${t.complete || 0} complete), ${t.functions} functions: ${t.PASS} PASS, ${t.FAIL} FAIL, ${t.NOTRANSLATE} no C, ${t.other} other.</div>
    <table class="mu" style="margin:6px 0"><tr><th>Game</th><th>Onboard</th><th>Functions</th><th>PASS</th><th>FAIL</th><th>No C</th><th>Other</th><th>Cost</th></tr>${rows}</table>
    ${cs ? `<div><b>What stopped functions most</b></div><ul class="cl">${cs}</ul>` : ""}
    ${(r.onboarding || []).length ? `<div class="mu">Onboarding stopped: ${r.onboarding.map(o => esc(o.cause) + " (" + o.games.map(esc).join(", ") + ")").join("; ")}</div>` : ""}
    <div class="row"><a href="/api/batch/page?name=${encodeURIComponent(n)}" target="_blank" rel="noopener">Open the full page</a>
    <button class="lk"${at("cbresclose", {n})}>Close</button></div></div>`;
}

const batchBox = (x, q) => batchAdd(x, q) + batchResults(x, q);

document.addEventListener("change", e => { const d = e.target.dataset || {};
  if (d.cbx) { const [n, k] = d.cbx.split("|"); cbOf(n).tick[k] = e.target.checked; draw(); }
  if (d.cbs) { cbOf(d.cbs).share = e.target.checked; draw(); }
  if (d.cbc) { cbOf(d.cbc).cov = e.target.checked; draw(); }
  if (d.cbloc) { cbOf(d.cbloc).showLocal = e.target.checked; draw(); }
  if (d.cbm) { const [n, m] = d.cbm.split("|"), b = cbOf(n); b.pick = (b.pick || b.machines || []).filter(z => z !== m).concat(e.target.checked ? [m] : []); draw(); } });

const cbLoad = async n => { const b = cbOf(n);
  try { const r = await api("/api/srvq/discs?name=" + encodeURIComponent(n)); Object.assign(b, {rows: r.rows, nodisc: r.nodisc, has_bucket: !!r.has_bucket, machines: r.machines, pending: r.pending, unpacks: r.unpacks || {}, consoles: r.consoles}); } catch (e) { say(String(e.message || e), true); }
  draw(); };

Object.assign(A, {
  cbopen: d => { const b = cbOf(d.n); b.open = true; b.rows = null; b.tick = {}; draw(); return cbLoad(d.n); },
  cbclose: d => { cbOf(d.n).open = false; draw(); },
  cbcon: d => { cbOf(d.n).con = d.c; },
  cball: d => { const b = cbOf(d.n), all = b.has_bucket && !b.showLocal ? b.rows.filter(r => r.in_bucket === true) : b.rows;
    (d.c === "ALL" ? all : all.filter(r => (r.con || "") === d.c)).forEach(r => { if (r.can) b.tick[r.key] = !!d.v; }); },
  cbadd: async d => { const b = cbOf(d.n), all = b.has_bucket && !b.showLocal ? b.rows.filter(r => r.in_bucket === true) : b.rows;
    const shown = d.c === "ALL" ? all : all.filter(r => (r.con || "") === d.c);
    const keys = shown.filter(r => r.can && (b.tick[r.key] != null ? b.tick[r.key] : r.tick)).map(r => r.key);
    const ms = b.share ? (b.pick || b.machines || []) : [d.n];
    await cpost("/api/srvq/addmany", {keys, machines: ms, share: b.share, coverage: b.cov}); b.tick = {}; return cbLoad(d.n); },
  cbpend: async d => { await cpost("/api/srvq/pendrm", {key: d.k}); return cbLoad(d.n); },
  cbres: async d => { const b = cbOf(d.n); b.resOpen = true; b.res = null; draw();
    try { b.res = await api("/api/batch?name=" + encodeURIComponent(d.n)); } catch (e) { say(String(e.message || e)); b.resOpen = false; } draw(); },
  cbresclose: d => { cbOf(d.n).resOpen = false; draw(); },
});
