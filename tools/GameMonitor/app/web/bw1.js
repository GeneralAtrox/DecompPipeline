"use strict";
// Game Monitor: the Black & White 1 page. Pick a unit (from the project's build list), Copy prompt / Add to fix queue, Check it, and the
// progress numbers from the project's own report. Only real data: what no file records reads "not recorded yet".
// Nearest existing: mockup/bw1.js (same words and screens; it drew example data, a unit map and six steps this project's tools do not record).

const BWS = {n: "Not matching yet", f: "Matches in some versions", m: "Matches"};
const BWF = [["n", "Not matching yet"], ["f", "Matches in some versions"], ["m", "Matches"], ["a", "All"]];
const bwv = () => S.bw || (S.bw = {q: "", f: "n", show: 300, note: "", open: {}});
const bwName = (b, id) => (b.versions.find(v => v.id === id) || {}).name || id;
const bwVs = (b, l) => l.length ? l.map(v => bwName(b, v)).join(", ") : "none";
const UPSTREAM = "Make the bw1-decomp project keep a file the Game Monitor can read that lists, per unit, any open pull request by someone else (number and author), refreshed by the project's own tooling, so the Black & White 1 page can show which units are taken upstream.";

function bw1Page() {
  const b = S.pg.bw1;
  if (!b) return `<h1>Black &amp; White 1</h1><div class="mu">Reading...</div>`;
  if (!b.found) return `<h1>Black &amp; White 1</h1><div class="note">Its project folder is ${NOREC}.</div>${det(`<div>Looked in <code>${esc(b.path)}</code></div>`)}`;
  return `<h1>Black &amp; White 1</h1>
  <div class="gloss">Black &amp; White 1 rewritten as C++ that compiles to the same bytes as the original. You pick a unit, an agent works on it, you check it.</div>
  ${b.pick.unit ? bwMine(b) : ""}${bwNumbers(b)}${bwList(b)}
  ${det(`<div>Folder: <code>${esc(b.path)}</code>; branch ${esc(b.branch)}; newest change ${esc(b.last)}</div><div>Units: the build list in configure.py and each version's splits.txt.
   Numbers: build/&lt;version&gt;/report.json (objdiff-cli report), when it exists. Our pull request rules (CLAUDE.local.md): ${b.rules ? "present" : NOREC}. LOCATIONS.md: ${b.locations ? "present" : NOREC}.</div>`)}`;
}

function bwVerSel(b, id) {
  return `<select id="${id}" style="width:auto">${b.versions.map(v => `<option value="${v.id}"${v.id === b.version ? " selected" : ""}>${esc(v.name)}</option>`).join("")}</select>`;
}

// ---------------------------------------------------------------- the unit he picked: prompt, queue, Check it
function bwMine(b) {
  const n = b.pick.unit, u = b.units.find(x => x.n === n), c = b.check || {}, R = b.runs, act = R.active, last = R.last["0"];
  const mine = last && last.unit === n ? last : null;
  const not = u.in.filter(v => u.ok.indexOf(v) < 0);
  const st = b.stage || {}, cp = k => `<button class="b sm"${at("bwcopy", {n, k})}>${S.copied === "bwc:" + n + k ? "&#10004; Copied" : "Copy prompt"}</button>`;
  const stage = (num, t, why, k, id) => `<div class="row" style="margin-top:8px"><b>${num}. ${t}</b>${cp(k)}${id
    ? `<span class="mu">On the fix queue (${esc(id)}).</span> <button class="lk"${at("nav", {v: "queue"})}>See it</button>` : `<button class="b sm"${at("bwq", {n, k})}>Add to fix queue</button>`}</div><div class="mu">${why}</div>`;
  let check;
  if (act) check = `<div class="run"><b>&#9684; ${esc(act.label)} is running (${ago(act.started)})&hellip;</b> <button class="b sm dng"${at("bwstop")}>Stop</button></div>`;
  else if (!c.ok) check = `<div class="row"><button class="b pri big" disabled>Check it</button><span class="mu">${esc(c.why)}</span></div>`;
  else check = `<div class="row"><button class="b pri big"${at("bwcheck")}>Check it</button><span class="mu">in</span>${bwVerSel(b, "bwver")}</div>
    <div class="warn">&#9888; ${esc(b.heavy["0"])}</div>`;
  let res = "";
  if (mine && mine.res) {
    const r = mine.res, ok = r.verdict === "matches";
    res = `<h3>Last check (${esc(bwName(b, mine.version))}, ${when(mine.ended || mine.started)})</h3>
     <div class="${ok ? "p chk" : "fail"}">${ok ? "&#10004; " : ""}${esc(r.say)}
      ${ok ? "" : `<div class="row" style="margin-top:4px">${cp("")}${st.q ? "" : `<button class="b sm pri"${at("bwq", {n, k: ""})}>Add to fix queue</button>`}</div>`}</div>`;
  }
  const lg = act || mine;
  return `<div class="card"><h2>Your unit</h2>
   <div class="row" style="justify-content:space-between"><b>${esc(n)}</b><span class="badge ${u.s === "m" ? "ok" : "nt"}">${BWS[u.s]}</span></div>
   <div class="mu">${esc(u.g)} &middot; matches in ${esc(bwVs(b, u.ok))}${not.length ? "; not yet in " + esc(bwVs(b, not)) : ""}</div>
   <div class="row" style="margin-top:6px"><button class="lk"${at("bwpick", {n: ""})}>Pick another</button></div>
   <div class="mu">Two stages, one after the other. Nothing goes on the fix queue unless you add it; you check the result.</div>
   ${stage(1, "Match it", "An agent works on this one unit until it matches, then stops.", "", st.q)}
   ${stage(2, "Make it PR-ready", "For when it matches. A second agent goes through the maintainer's checklist, removes changes outside the unit that it does not need, writes the pull request description, and has a separate reviewer agent pass it.", "ready", st.qr)}
   <input type="text" id="bwnote" style="width:min(100%,420px);margin-top:6px" value="${esc(bwv().note)}" placeholder="a note for the agent (optional)">
   ${bwOutside(st)}
   <h3>Check it</h3><div class="mu">Builds this unit with the project's own tools and compares it with the original game.</div>${check}${res}
   ${det((c.shown ? `<div>Command (time limit ${b.limit["0"] / 60} min, no window, below-normal priority, Main laptop only: the project's LOCATIONS.md says laptop2 and MAGNUS are not set up):</div><pre class="log">${esc(c.shown)}</pre>` : c.det ? `<div>${esc(c.det)}</div>` : "")
     + `<div>objdiff unit ${esc(c.unit || "")}; source ${esc(c.src || "")}; configure.py: ${esc(c.line || "")}</div>`
     + (lg ? `<div>Run ${esc(lg.id)}: ${esc(lg.state)}${lg.rc != null ? ", exit code " + lg.rc : ""}; log <code>${esc(lg.log)}</code></div><pre class="log">${esc((lg.tail || []).join("\n"))}</pre>` : ""))}</div>`;
}

// What the branch changed outside the unit, from git. A changed file with no reason written down is what a reviewer will ask about.
function bwOutside(st) {
  const o = st.outside, H = "<h3>Changed outside this unit</h3>";
  if (!o) return H + `<div class="n">${NOREC}</div>`;
  if (!o.files.length) return H + `<div class="mu">Nothing: the branch you are on changes no other file.</div>` + det(`<div>Branch ${esc(o.branch)}, compared with upstream main at ${esc(o.base)}</div>`);
  const rows = o.files.map(f => `<tr><td>${esc(f.p)}</td><td>${f.n} lines</td><td${f.why ? "" : ' class="c f"'}>${esc(f.why || "no reason given")}</td></tr>`).join("");
  return H + `<div class="${o.bad ? "fail" : "p chk"}">${o.bad ? `${o.bad} of ${o.files.length} changed files outside the unit have no reason given. The PR-ready stage fixes this.`
    : `&#10004; All ${o.files.length} changed files outside the unit have a reason. Read them before you approve the pull request.`}</div>
   <div class="mu">Pull request description: ${o.desc ? "written" : `<span class="n">not written yet</span>`}.</div>
   ${det(`<div>Branch ${esc(o.branch)}, compared with upstream main at ${esc(o.base)}. Reasons: <code>${esc(st.work)}/outside.txt</code> (${o.listed ? "present" : "missing"}); description: <code>${esc(st.work)}/PR_DESCRIPTION.md</code></div><div class="tw"><table>${rows}</table></div>`)}`;
}

// ---------------------------------------------------------------- how far each version is (the project's own report)
function bwNumbers(b) {
  const any = b.versions.some(v => v.report), r = b.report, act = b.runs.active, last = b.runs.last["1"];
  const rows = b.versions.map(v => `<div class="kv"><span>${esc(v.name)}${v.focus ? ' <span class="tag">focus</span>' : ""}</span><span>${v.report
    ? `${v.report.code.toFixed(1)}% of the code matches; ${v.report.linked.toFixed(1)}% linked (${v.report.units[0]} of ${v.report.units[1]} units)`
    : `<span class="n">${NOREC}</span>`}${v.orig ? "" : ' <span class="mu">(original files missing)</span>'}</span></div>`).join("");
  const btn = act ? `<span class="mu">Waiting for the run that is going now.</span>`
    : r.ok ? `<button class="b sm"${at("bwreport")}>Make the progress report</button><span class="mu">for</span>${bwVerSel(b, "bwrver")}` : `<button class="b sm" disabled>Make the progress report</button><span class="mu">${esc(r.why)}</span>`;
  const lr = last && last.res && last.res.verdict !== "done" ? `<div class="fail">The last progress report did not finish: ${esc(last.res.say)}</div>` : "";
  return `<div class="card"><h2>How far it is</h2>${rows}
   ${any ? "" : `<div class="mu">No progress report has been made on this laptop yet.</div>`}${lr}
   <div class="row" style="margin-top:6px">${btn}</div>${r.ok && !act ? `<div class="warn">&#9888; ${esc(b.heavy["1"])}</div>` : ""}
   <div style="margin-top:6px">Units taken upstream (someone else's open pull request): <span class="n">${NOREC}</span>.</div>
   <div class="row">${copyBtn("bwup", UPSTREAM, "bw1-decomp upstream list")}<span class="mu">for the agent job that would record them</span></div>
   ${det((r.shown ? `<div>Command (time limit ${b.limit["1"] / 3600} h):</div><pre class="log">${esc(r.shown)}</pre>` : r.det ? `<div>${esc(r.det)}</div>` : "")
     + (last ? `<div>Last report run ${esc(last.id)}: ${esc(last.state)}; log <code>${esc(last.log)}</code></div><pre class="log">${esc((last.tail || []).join("\n"))}</pre>` : ""))}</div>`;
}

// ---------------------------------------------------------------- pick a unit
function bwList(b) {
  const V = bwv(), q = V.q.trim().toLowerCase(), counts = {n: 0, f: 0, m: 0, a: b.units.length};
  b.units.forEach(u => counts[u.s]++);
  let l = b.units.filter(u => (V.f === "a" || u.s === V.f) && (!q || u.n.toLowerCase().includes(q) || u.g.toLowerCase().includes(q)));
  const rank = {n: 0, f: 1, m: 2};
  l.sort((x, y) => x.lib - y.lib || rank[x.s] - rank[y.s] || x.g.localeCompare(y.g) || x.n.localeCompare(y.n));
  const total = l.length;
  l = l.slice(0, V.show);
  const groups = [];
  l.forEach(u => { const g = groups.find(x => x.g === u.g); if (g) g.l.push(u); else groups.push({g: u.g, l: [u]}); });
  const pills = BWF.map(([k, t]) => `<button class="pill${V.f === k ? " on" : ""}"${at("bwf", {f: k})}>${t} (${counts[k]})</button>`).join("");
  const one = u => { const c = u.close[b.version];
    return `<div class="row" style="justify-content:space-between;padding:3px 0;border-top:1px solid var(--bd)"><span>${esc(u.n)}${u.q ? ` <span class="badge nt">on the fix queue</span>` : ""}</span>
     <span class="row"><span class="mu">${u.s === "f" ? "matches in " + esc(bwVs(b, u.ok)) : BWS[u.s].toLowerCase()}${c != null && u.s !== "m" ? " &middot; " + c + "% close in " + esc(bwName(b, b.version)) : ""}</span>
     ${b.pick.unit === u.n ? `<span class="badge ok">picked</span>` : `<button class="b sm"${at("bwpick", {n: u.n})}>Pick</button>`}</span></div>`; };
  return `<div class="card"><h2>Pick a unit</h2><div class="mu">Every unit on the project's build list. One unit is one piece of work: pick it, then copy its prompt or add it to the fix queue.</div>
   <div class="row" style="margin:6px 0">${pills}</div>
   <input type="text" id="bwsearch" style="width:min(100%,360px)" value="${esc(V.q)}" placeholder="search units, for example Creature or LHAudio">
   ${groups.map(g => `<details class="sub"${q || groups.length <= 3 || V.open[g.g] ? " open" : ""} data-bwg="${esc(g.g)}"><summary><b>${esc(g.g)}</b> <span class="mu">${g.l.length} shown</span></summary>${g.l.map(one).join("")}</details>`).join("")}
   ${total ? "" : `<div class="mu">No unit matches that.</div>`}
   ${total > l.length ? `<div class="row"><span class="mu">Showing ${l.length} of ${total}.</span><button class="b sm"${at("bwmore")}>Show more</button></div>` : ""}</div>`;
}

const bwReload = async () => { S.pg.bw1 = await api("/api/bw1"); };
Object.assign(A, {
  bwf: d => { bwv().f = d.f; bwv().show = 300; },
  bwmore: () => { bwv().show += 300; },
  bwpick: async d => { await api("/api/bw1/pick", {unit: d.n}); await bwReload(); if (d.n) scrollTo(0, 0); },
  bwcopy: async d => { const r = await api("/api/bw1/prompt", {unit: d.n, kind: d.k, note: bwv().note}); await copy(r.text, "bwc:" + d.n + d.k); },
  bwq: async d => { const it = await api("/api/bw1/queue", {unit: d.n, kind: d.k, note: bwv().note}); bwv().note = ""; S.queue = await api("/api/queue"); await bwReload(); say("Put on the fix queue as " + it.id + "."); },
  bwcheck: async () => { await api("/api/bw1/pick", {unit: S.pg.bw1.pick.unit, version: $("bwver").value}); await api("/api/bw1/check", {}); await bwReload(); say("Check started."); },
  bwreport: async () => { await api("/api/bw1/report", {version: $("bwrver").value}); await bwReload(); say("Progress report started."); },
  bwstop: async () => { await api("/api/bw1/stop", {}); await bwReload(); },
});
document.addEventListener("input", e => {
  if (e.target.id === "bwnote") bwv().note = e.target.value;
  if (e.target.id !== "bwsearch") return;
  const V = bwv(), pos = e.target.selectionStart;
  V.q = e.target.value; V.show = 300; draw();
  const el = $("bwsearch"); if (el) { el.focus(); el.setSelectionRange(pos, pos); }
});
document.addEventListener("toggle", e => { const g = e.target.dataset && e.target.dataset.bwg; if (g) bwv().open[g] = e.target.open; }, true);
setInterval(() => { if (S.view === "bw1" && S.pg.bw1 && S.pg.bw1.runs && S.pg.bw1.runs.active && !S.dlg) loadPage(); }, 5000);
