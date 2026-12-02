"use strict";
// Game Monitor, slice 4: step 4 (Nativiser). The slow parts, biggest first, from the nativiser's own report.json (the helper's /api/run/<game>?step=3 "nativ").
// Each part has Copy prompt and "Put it on the fix queue"; nothing queues by itself. The run button is drawn by run.js.
// Nearest existing: mockup/slowparts.js (the same list on the 60 fps step, with example numbers and ticks); this one reads the real report.

S.nt = {all: ""};
const NT_SHOW = 8;
const ntQueued = (g, p) => S.queue.some(q => q.gid === g.id && q.text === p.text && q.s !== "closed");

function nativTop(g, r) {
  const n = r.nativ, tm = r.timed || {};
  const timed = tm.run ? `<div class="mu">The nativiser reads your timing run of ${esc(tm.when)}.</div>`
    : `<div class="row" style="margin:6px 0"><button class="b"${at("step", {i: 6})}>Time it on my laptop first</button><span class="mu">the nativiser reads that timing run</span></div>`;
  return timed + nativSlow(g, r, n);
}

function nativSlow(g, r, n) {
  if (!n) return `<h3>Slow parts, biggest first</h3><div class="mu">The nativiser's report is ${NOREC} for this game.</div>`;
  const all = S.nt.all === g.id, ps = all ? n.parts : n.parts.slice(0, NT_SHOW);
  const rows = ps.map(p => {
    const k = encodeURIComponent(p.key), on = ntQueued(g, p);
    return `<div class="kv" style="align-items:center"><span><b>${esc(p.name)}</b><div class="mu">${esc(p.scene)} scene: ${p.ms} ms of the 16.67 ms allowed</div></span>
     <span class="row">${on ? `<span class="p">On the fix queue</span>` : `<button class="b sm"${at("ntprompt", {g: g.id, k})}>Copy prompt</button>
      <button class="b sm pri"${at("ntqueue", {g: g.id, k})}>Put it on the fix queue</button>`}</span></div>`;
  }).join("");
  return `<h3>Slow parts, biggest first</h3>
   <div class="mu">What the nativiser could not speed up on its own, from its report of ${esc(n.when)}${n.machine ? " (measured on " + esc(n.machine) + ", so the numbers rank work and do not pass or fail it)" : ""}.</div>
   ${n.finished ? "" : `<div class="note">The nativiser is not finished for this game: ${n.todo.length} more automatic step${n.todo.length === 1 ? " is" : "s are"} still to build or switch on.</div>`}
   ${rows || `<div class="mu">The report lists nothing left alone.</div>`}
   ${n.parts.length > NT_SHOW ? `<button class="lk"${at("ntall", {g: all ? "" : g.id})}>${all ? "Show fewer" : "Show all " + n.parts.length}</button>` : ""}
   <div class="mu">Nothing goes on the fix queue by itself.</div>
   ${det(`<div>Report: <code>${esc(n.file)}</code></div>` + ps.map(p => `<div>${esc(p.scene)}: ${esc(p.what)}, ${p.ms} ms a tick; class ${esc(p.cls)}; ${esc(p.why)}</div>`).join("")
     + n.todo.map(t => `<div>Automatic step ${esc(t.name)}: ${esc(t.status)}${t.ms ? ", up to " + t.ms + " ms a tick" : ""}</div>`).join(""))}`;
}

const ntPart = (g, k) => (((S.run[rkey(g, 3)] || {}).nativ || {}).parts || []).find(p => p.key === decodeURIComponent(k));
Object.assign(A, {
  ntall: d => { S.nt.all = d.g; },
  ntprompt: async d => { const p = ntPart(d.g, d.k); if (p) await copy((await api("/api/prompt", {type: "new", text: p.text, gid: d.g, step: 3, notes: []})).text, "nt-" + d.k); },
  ntqueue: async d => { const p = ntPart(d.g, d.k); if (!p) return; await api("/api/queue", {type: "new", text: p.text, gid: d.g, step: 3}); S.queue = await api("/api/queue"); say("Put on the fix queue."); },
});
