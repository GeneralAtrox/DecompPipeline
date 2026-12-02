"use strict";
// Game Monitor, slice 3: the translator page (mockup/translator.js + translator_fn.js, pass 17), one game at a time, from the real judge records.
// He ticks functions; "Put the ticked functions on the fix queue" makes ONE queue item listing exactly those. Nothing queues by itself.
// Nearest existing: mockup/translator.js - the same screen over example data; this one reads /api/translator/<game>.

S.tr = {gid: "", key: "", data: null, tick: {}, f: "all", q: "", page: 0, sq: -1, ws: "", note: "", err: ""};
const TSTATE = {p: "passes the judge", f: "fails the judge", j: "not judged", n: "not translated yet"};
const TCLS = {p: "mp", j: "mj", f: "mf", n: "mn"};
const nf = v => v == null ? NOREC : Number(v).toLocaleString("en-GB");
const trUrl = (extra) => `/api/translator/${encodeURIComponent(S.id)}?ws=${encodeURIComponent(S.tr.ws)}&f=${S.tr.f}&q=${encodeURIComponent(S.tr.q)}&page=${S.tr.page}&sq=${S.tr.sq}` + (extra || "");
const tkOf = () => S.tr.tick[S.id + "|" + S.tr.ws] || (S.tr.tick[S.id + "|" + S.tr.ws] = {});

async function trLoad(partial) {
  const k = trUrl();
  S.tr.key = k;
  try {
    const d = await api(k);
    if (S.tr.key !== k) return;
    S.tr.data = d; S.tr.err = ""; if (!S.tr.ws && d.ws) S.tr.ws = d.ws;
  } catch (e) { S.tr.err = e.message; }
  if (partial && $("trlist")) { $("trlist").innerHTML = trRows(); trTickLine(); } else if (S.view === "tr") draw();
}

function trPage() {
  const g = game(S.id);
  if (!g) return `<h1>Translator</h1><div class="note">That game is not listed.</div>`;
  if (S.tr.gid !== S.id) S.tr = Object.assign(S.tr, {gid: S.id, key: "", data: null, f: "all", q: "", page: 0, sq: -1, ws: "", note: "", err: ""});
  if (S.tr.key !== trUrl()) trLoad();
  const d = S.tr.data, head = `<button class="lk"${at("open", {id: g.id})}>&larr; ${esc(g.name)}</button><h1>Translator: ${esc(g.name)}</h1>`;
  if (S.tr.err) return head + `<div class="fail">${esc(S.tr.err)}</div>`;
  if (!d) return head + `<div class="mu">Reading the judge records…</div>`;
  const rc = d.recorded || {}, c = rc.counts;
  if (!d.have) return head + `<div class="note">${esc(d.why)}</div>${det(esc(d.det || ""))}` + (c ? `<div class="card"><h2>What the last onboarding run recorded</h2>
    <div><b>${nf(c.p)} of ${nf(c.scope)}</b> functions are translated and pass the judge. ${nf(c.j)} refused or not judged, ${nf(c.t)} not tried yet.</div>
    <div class="mu">These are the onboarding run's own counts; the list of functions itself is not on this laptop.</div>${det("From the game's .work/onboard/translate.json and gaps.json.")}</div>` : `<div class="mu">No translate result is recorded for this game yet.</div>`) + trRemote(d) + trHist(d);
  const k = d.counts, tot = d.total;
  return head + `<div><b>${nf(k.p)} of ${nf(tot)} functions pass the judge</b> <span class="mu">&middot; ${nf(k.f)} fail the judge &middot; ${nf(k.j)} not judged &middot; ${nf(k.n)} not translated yet</span></div>
   ${wsPills(d)}${trPace(rc, d)}${trHist(d)}${trMap(d)}
   <div class="row fleg"><span><i class="mn"></i> not translated yet</span><span><i class="mj"></i> not judged</span><span><i class="mp"></i> passes the judge</span><span><i class="mf"></i> fails the judge</span></div>
   <div class="row" style="margin-top:8px"><button class="b"${at("open", {id: S.id})}>Run translate and judge (step 2)</button></div>${trRemote(d)}
   <div id="trtick">${trTick(d)}</div>${trGroups(d)}${trFind(d)}
   ${det(`<div>Workspace: <code>${esc(d.path)}</code></div><div>List of functions: ${esc(d.src)}</div><div>Each square is about ${d.per_square} function(s). Judge records read: state/wave_game_translate.tsv, ledger.json, translator_verdicts.json, harness meta (the kit's onboard_gaps.outcome).</div>`)}`;
}
function wsPills(d) {
  return d.workspaces.length < 2 ? "" : `<div class="row" style="margin:6px 0"><span class="mu">Workspace</span><select id="trws" style="width:auto">${d.workspaces.map(w => `<option${w.name === d.ws ? " selected" : ""}>${esc(w.name)}</option>`).join("")}</select></div>`;
}
function trPace(rc, d) {
  const p = rc.pace;
  if ((d.history || []).length) return p ? `<div class="mu">Last onboarding pass: ${nf(p["recorded this run"])} recorded in ${nf(p.minutes)} min (${nf(p["per minute"])} a minute).</div>` : "";
  return p ? `<div class="mu">Last pass: ${nf(p["recorded this run"])} recorded in ${nf(p.minutes)} min (${nf(p["per minute"])} a minute). Time per function and what each costs: ${NOREC}.</div>`
    : `<div class="mu">Time per function and what each costs: ${NOREC}.</div>`;
}
function trMap(d) {
  const rank = {p: 0, j: 1, n: 2, f: 3}, tk = tkOf(), N = d.per_square;
  const sq = d.map.map((c, i) => {
    const s = {p: c[0], j: c[1], f: c[2], n: c[3]}; let w = "p";
    Object.keys(s).forEach(x => { if (s[x] > s[w] || (s[x] === s[w] && rank[x] > rank[w])) w = x; });
    const hb = (w === "p" || w === "j") && (s.f || s.n) ? " hb" : "", t = [s.f ? s.f + " fail the judge" : "", s.n ? s.n + " not translated" : "", s.j ? s.j + " not judged" : ""].filter(Boolean).join(", ");
    return `<i class="${TCLS[w]}${hb}${i === S.tr.sq ? " on" : ""}"${t ? ` title="${esc(t)}"` : ""}${at("trsq", {i})}></i>`;
  }).join("");
  return `<div class="fmap">${sq}</div><div class="mu" style="font-size:12px">Each square is about ${N === 1 ? "one function" : nf(N) + " functions"}. Click one to see them. A red edge means it holds one that does not pass.</div>`;
}
function trTick(d) {
  const n = Object.keys(tkOf()).length;
  return `<div class="note"><b>${nf(n)} ticked</b>
   <div class="row" style="margin-top:4px"><button class="b sm"${at("trall", {f: "f"})}>Tick all that fail the judge</button><button class="b sm"${at("trall", {f: "n"})}>Tick all not translated</button>
   <button class="b sm"${at("trall", {f: "j"})}>Tick all not judged</button>${n ? `<button class="lk"${at("trclr")}>Clear ticks</button>` : ""}</div>
   ${n ? `<div class="row" style="margin-top:6px"><button class="b sm"${at("trcopy")}>Copy prompt</button><button class="b sm pri"${at("trput")}>Put the ticked functions on the fix queue</button></div>
   <div class="row" style="margin-top:6px"><button class="b sm"${at("trrun", {keep: "1"})}${d.run_why ? " disabled" : ""}>Translate the ticked functions${d.run_on ? " on " + esc(d.run_on) : ""}</button><button class="b sm"${at("trrun", {keep: "0"})}${d.run_why ? " disabled" : ""}>Judge the ticked functions</button></div>
   <div class="mu">${d.run_why ? esc(d.run_why) : "Translate keeps each one that passes; Judge only records the verdicts. The run shows on the game's step 2."}</div>
   <textarea id="trnote" rows="2" style="width:100%;margin-top:6px" placeholder="A note for the agent (optional)">${esc(S.tr.note)}</textarea><div class="mu">One item lists exactly these functions. Nothing goes on the queue by itself.</div>` : ""}</div>`;
}
// Games whose translation work lives on another laptop: copy its judge records here (never over a workspace on this laptop).
function trRemote(d) {
  return (d.remote || []).map(r => `<div class="row" style="margin-top:6px"><button class="b sm"${at("trcb", {m: r.m})}>Copy the judge records from ${esc(r.m)}</button>
    <span class="mu">${r.at ? "Last copied " + new Date(r.at * 1000).toLocaleString("en-GB") + "." : "Not copied to this laptop yet."}</span></div>${det(`Workspace on ${esc(r.m)}: <code>${esc(r.ws)}</code>. Copied into <code>${esc(r.local)}</code>. A translate run there copies them back when it ends.`)}`).join("");
}
function trHist(d) {
  const h = d.history || [];
  return !h.length ? "" : `<details class="sub"><summary>Earlier passes (${h.length})</summary>` + h.map(x => `<div>${esc(x.when)} &middot; ${esc(x.route)}: ${nf(+x.pass)} of ${nf(+x.judged)} pass the judge in ${nf(Math.round(+x.seconds / 60))} min${+x.judged ? " (" + (+x.seconds / +x.judged).toFixed(1) + " s a function)" : ""}${x.note ? " &middot; " + esc(x.note) : ""}</div>`).join("") + `</details>`;
}
const trTickLine = () => { const e = $("trtick"); if (e && S.tr.data) e.innerHTML = trTick(S.tr.data); };
function trGroups(d) {
  const gs = (d.groups || []);
  return !gs.length ? "" : `<h3>Stopped for the same reason</h3><div class="mu">The commonest reasons among what does not pass. Ticking a group only ticks its functions.</div>`
    + gs.map(x => `<div class="item"><div class="row" style="justify-content:space-between"><span>${esc(x.why)}</span><span class="badge nt">${nf(x.n)}</span></div>
      <div class="row" style="margin-top:4px"><button class="b sm"${at("trgrp", {w: x.why})}>Tick these ${nf(x.n)} functions</button></div></div>`).join("");
}
function trFind(d) {
  const pill = (v, t) => `<button class="pill${S.tr.f === v ? " on" : ""}"${at("trf", {f: v})}>${t}</button>`;
  return `<details class="sub" open><summary>${S.tr.sq >= 0 ? "Functions in the square you clicked" : "Find functions"}</summary>
   ${S.tr.sq >= 0 ? `<div class="row"><button class="b sm"${at("trall", {f: "all", sq: 1})}>Tick everything in this square</button><button class="lk"${at("trsqx")}>Search the whole game instead</button></div>` : ""}
   <div class="row" style="margin:4px 0">${pill("all", "All")}${pill("n", "Not translated")}${pill("f", "Fails the judge")}${pill("j", "Not judged")}${pill("p", "Passes")}
    <input type="text" id="trq" style="width:240px" value="${esc(S.tr.q)}" placeholder="search by number, address or reason"></div>
   <div id="trlist">${trRows()}</div></details>`;
}
function trRows() {
  const d = S.tr.data, tk = tkOf();
  if (!d || !d.rows) return "";
  if (!d.rows.length) return `<div class="mu">None.</div>`;
  const pages = Math.max(1, Math.ceil(d.match / 100)), pg = S.tr.page;
  return `<div class="mu">${nf(d.match)} match${d.match === 1 ? "es" : ""}; page ${pg + 1} of ${nf(pages)}.</div>` + d.rows.map(r => `<label class="chk"><input type="checkbox" data-tk="${esc(r.a)}"${tk[r.a] ? " checked" : ""}>
    Function ${nf(r.k)} <span class="mu">&middot; ${TSTATE[r.s]}${r.why && r.s !== "p" ? " &middot; " + esc(r.why) : ""}</span></label>`).join("")
    + `<div class="row" style="margin-top:6px"><button class="b sm"${at("trpg", {d: -1})}${pg ? "" : " disabled"}>Previous 100</button><button class="b sm"${at("trpg", {d: 1})}${pg + 1 < pages ? "" : " disabled"}>Next 100</button>
      <button class="b sm"${at("trall", {f: S.tr.f, shown: 1})}>Tick all ${nf(d.match)} that match</button></div>`
    + det(d.rows.map(r => `<div>Function ${nf(r.k)}: ${esc(r.a)}</div>`).join(""));
}
const tkReload = () => { S.tr.page = 0; trLoad(true); };
const tkAdd = async (f, q, sq) => { const r = await api(`/api/translator/${encodeURIComponent(S.id)}?ws=${encodeURIComponent(S.tr.ws)}&f=${f}&q=${encodeURIComponent(q)}&sq=${sq}&ids=1`);
  const t = tkOf(); r.addrs.forEach(a => { t[a] = 1; }); };
const tkBody = () => ({gid: S.id, ws: S.tr.ws, addrs: Object.keys(tkOf()), note: ($("trnote") || {}).value || S.tr.note});

Object.assign(A, {
  trsq: d => { S.tr.sq = S.tr.sq === +d.i ? -1 : +d.i; S.tr.page = 0; S.tr.key = ""; },
  trsqx: () => { S.tr.sq = -1; S.tr.page = 0; S.tr.key = ""; },
  trf: d => { S.tr.f = d.f; S.tr.page = 0; S.tr.key = ""; },
  trpg: d => { S.tr.page = Math.max(0, S.tr.page + +d.d); S.tr.key = ""; },
  // Ticking many: every function in a state (the whole game), everything in the clicked square, or everything the search shows.
  trall: async d => { await (d.shown ? tkAdd(S.tr.f, S.tr.q, S.tr.sq) : d.sq ? tkAdd("all", "", S.tr.sq) : tkAdd(d.f, "", -1)); S.tr.key = ""; },
  trgrp: async d => { await tkAdd("all", d.w, -1); S.tr.key = ""; },
  trclr: () => { S.tr.tick[S.id + "|" + S.tr.ws] = {}; S.tr.key = ""; },
  trcopy: async () => { const r = await api("/api/translator/queue", Object.assign(tkBody(), {draft: 1})); await copy(r.text, "trdraft"); },
  trput: async () => { const it = await api("/api/translator/queue", tkBody()); S.queue = await api("/api/queue"); S.tr.tick[S.id + "|" + S.tr.ws] = {}; S.tr.note = ""; say("Put on the fix queue as " + it.id + "."); },
  trrun: async d => { const k = +d.keep, n = Object.keys(tkOf()).length, on = S.tr.data.run_on;
    if (!confirm((k ? "Translate" : "Judge") + " the " + n + " ticked functions on " + on + "?" + (k ? " Each one that passes is kept." : " Only the verdicts are recorded."))) return;
    const r = await api("/api/translator/run", Object.assign(tkBody(), {keep: k})); say(r.note); },
  trcb: async d => { say("Copying the judge records from " + d.m + "..."); const r = await api("/api/translator/copyback", {gid: S.id, machine: d.m}); say(r.note); S.tr.key = ""; draw(); },
});
document.addEventListener("change", e => {
  const t = e.target;
  if (t.dataset && t.dataset.tk) { const o = tkOf(); if (t.checked) o[t.dataset.tk] = 1; else delete o[t.dataset.tk]; trTickLine(); }
  else if (t.id === "trws") { S.tr.ws = t.value; S.tr.sq = -1; S.tr.page = 0; S.tr.key = ""; draw(); }
});
let trTimer = 0;
document.addEventListener("input", e => {
  if (e.target.id === "trnote") S.tr.note = e.target.value;
  if (e.target.id === "trq") { S.tr.q = e.target.value; clearTimeout(trTimer); trTimer = setTimeout(tkReload, 300); }  // only the list redraws, so typing keeps its place
});
