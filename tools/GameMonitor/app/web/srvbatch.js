"use strict";
// Game Monitor: "Server batch" at the top of a rented server's card on the Machines page: the whole batch as his steps, one next action
// at a time (make the server and put it on the credit guard: his, in the AWS console; add the games; check the server; start; progress;
// finish; the batch summary). Data: /api/srvbatch (gm_srvbatchview.py), presses /api/srvbatch/* (gm_srvbatchrun.py). The step buttons
// reuse the card's own presses (Start server, Start the queue, Set it up, Add several games).
// Nearest existing: cloud.js queueBox (the queue under it) - one part of the batch; this orders the whole batch.

const sbOf = n => ((S.pg.sb || {}).machines || {})[n];

function sbStep(n, s, next) {
  const mark = s.done ? `<span class="mu">Done.</span>` : s.id === next ? `<b>Next:</b>` : s.outside ? `<span class="mu">In the AWS console:</span>` : "";
  const btns = (s.id === next || s.id === "check" && s.warn) ? s.buttons.map((b, i) =>
    `<button class="b sm${i === 0 && s.id === next ? " pri" : ""}"${at(b.a, {n: b.n || n})}>${esc(b.label)}</button>`).join(" ") : "";
  const body = s.done && s.id !== next && s.id !== "progress" && s.id !== "report" ? `<span class="mu">${esc(s.line || "")}</span>`
    : `<div>${esc(s.line || "")}</div>${s.warn ? `<div class="warn">${esc(s.warn)}</div>` : ""}${(s.notes || []).filter(Boolean).map(t => `<div class="mu">${esc(t)}</div>`).join("")}${btns ? `<div class="row" style="margin-top:4px">${btns}</div>` : ""}`;
  return `<li><b>${esc(s.title)}</b> ${mark} ${body}</li>`;
}

function sbBox(x) {
  const v = sbOf(x.name);
  if (!v) return "";
  return `<h3>Server batch</h3><ol class="cl">${v.steps.map(s => sbStep(x.name, s, v.next)).join("")}</ol>`;
}

const sbLoad = async () => { try { S.pg.sb = await api("/api/srvbatch"); } catch (e) { /* the page keeps what it has */ } };
const loadPage3 = loadPage;
loadPage = async function () { if (S.view === "mach") await sbLoad(); return loadPage3(); };
setInterval(async () => {  // while a check, the finish or the queue runs, the steps follow it
  const ms = Object.values((S.pg.sb || {}).machines || {});
  if (S.view !== "mach" || S.dlg || !ms.some(v => v.running.length || v.steps.some(s => s.id === "progress" && !s.done))) return;
  await sbLoad(); draw();
}, 3000);
const sbpost = async (u, d) => { try { const r = await api(u, d); if (r.said) say(r.said); } catch (e) { say(String(e.message || e)); } await sbLoad(); draw(); };

Object.assign(A, {
  sbcheck: d => sbpost("/api/srvbatch/check", {name: d.n}),
  sbguard: d => sbpost("/api/srvbatch/guard", {name: d.n}),
  sbguardok: d => sbpost("/api/srvbatch/guardok", {name: d.n}),
  sbdelkey: d => sbpost("/api/srvbatch/delkey", {name: d.n}),
  sbfinish: d => confirm("Finish the batch on " + d.n + "? The last results are copied home, then the server is stopped.") ? sbpost("/api/srvbatch/finish", {name: d.n}) : null,
  sbreport: d => { window.open("/api/srvbatch/report?name=" + encodeURIComponent(d.n), "_blank", "noopener"); },
});
