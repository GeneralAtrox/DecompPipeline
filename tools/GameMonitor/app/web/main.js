"use strict";
// Game Monitor, slice 1: the shell (menu, routing, clicks). Clicks are handled once, here, by their data-a name.
// Nearest existing: mockup/app.js draw() and actions.js (same idea; this one has no example states).

function route() {
  const h = decodeURIComponent(location.hash.replace(/^#\/?/, "")).split("/");
  S.view = ["home", "cons", "con", "game", "queue", "wiz", "tr", "mach", "store", "tools", "miss", "bw1"].includes(h[0]) ? h[0] : "home";
  S.id = h[1] || ""; S.sel = 0; S.follow = true; if (typeof S.auto === "object") { S.auto = {}; S.autoAll = null; }
  if (typeof loadPage === "function") loadPage();
}
const go = (v, id) => { location.hash = "#/" + v + (id ? "/" + encodeURIComponent(id) : ""); };

function draw() {
  const nq = S.queue.filter(openQ).length, v = S.view;
  const btn = ([k, t]) => `<button class="${v === k || (k === "home" && (v === "game" || v === "wiz" || v === "tr")) || (k === "cons" && v === "con") ? "on" : ""}"${at("nav", {v: k})}>${t}</button>`;
  const adv = [["cons", "Consoles"], ["mach", "Machines"], ["store", "Storage"], ["tools", "Tools"], ["miss", "Missing automation"], ["bw1", "Black & White 1"]];
  let saved = false; try { saved = localStorage.getItem("gmAdv") === "1"; } catch (e) { /* no storage: starts closed */ }
  $("nav").innerHTML = btn(["home", "Overview"]) + (nq || v === "queue" ? btn(["queue", "Fix queue: " + nq + " open"]) : "")
    + `<details id="adv"${saved || adv.some(a => a[0] === v) ? " open" : ""}><summary id="advsum">Advanced</summary>${adv.map(btn).join("")}</details>`;
  $("side").innerHTML = `${S.world.games.length} games in ${S.world.consoles.length} consoles<br>Fix queue: ${nq} open`;
  const keep = document.activeElement && document.activeElement.id === "qf";
  const html = (S.world.settings ? `<div class="card"><b>${esc(S.world.settings)}</b></div>` : "") + {home, cons: consolesPage, con: consolePage, game: gamePage, queue: queuePage, wiz: wizPage, tr: trPage, mach: machinesPage, store: storagePage, tools: toolsPage, miss: missingPage, bw1: bw1Page}[v]()
    + (S.toast ? `<div class="toast${S.toastErr ? " err" : ""}">${esc(S.toast)}</div>` : "");
  const mainEl = $("main");
  const act = document.activeElement;
  const busyInput = act && mainEl.contains(act) && /^(SELECT|INPUT|TEXTAREA)$/.test(act.tagName) && act.id !== "qf";
  if (html !== S._lastMain && !busyInput) {
    const top = mainEl.scrollTop, openDet = new Set([...mainEl.querySelectorAll("details[open]>summary")].map(s => s.textContent));
    const listEl = mainEl.querySelector("ul.cl[style*='overflow']"); const listTop = listEl ? listEl.scrollTop : 0;
    mainEl.innerHTML = html; S._lastMain = html; S._pendingDraw = false;
    if (openDet.size) mainEl.querySelectorAll("details>summary").forEach(s => { if (openDet.has(s.textContent)) s.parentElement.open = true; });
    const newList = mainEl.querySelector("ul.cl[style*='overflow']"); if (newList && listTop) newList.scrollTop = listTop;
    mainEl.scrollTop = top;
  } else if (html !== S._lastMain && busyInput) {
    S._pendingDraw = true;
  }
  $("ov").className = S.dlg ? "on" : "";
  if (S.dlg) { const was = $("dtxt") && document.activeElement === $("dtxt"); $("dlg").innerHTML = S.dlg.type === "task" ? taskDlg() : S.dlg.type === "pause" ? pauseDlg() : noteDlg(); if (!was && $("dtxt")) $("dtxt").focus(); }
  if (keep && $("qf")) $("qf").focus();
}

async function copy(text, id) {
  try { await navigator.clipboard.writeText(text); } catch (e) {
    const t = document.createElement("textarea"); t.value = text; document.body.appendChild(t); t.select(); document.execCommand("copy"); t.remove(); }
  S.copied = id; draw(); setTimeout(() => { if (S.copied === id) { S.copied = ""; draw(); } }, 2000);
}
const qact = async (q, a, text) => { await api(`/api/queue/${q}/${a}`, {text: text || ""}); S.queue = await api("/api/queue"); };
const newDlg = d => ({type: "task", ty: "problem", txt: "", where: "tl:", tn: "", step: "", free: false, ...d});

const A = {
  nav: d => go(d.v), open: d => go("game", d.id), opencon: d => go("con", d.id),
  step: d => { S.sel = +d.i; S.follow = false; },
  qgame: d => { S.qf = game(d.id).name; S.qv = "Open"; go("queue"); },
  qview: d => { S.qv = d.v; S.qshow = 50; }, qmore: () => { S.qshow += 50; },
  xadd: d => { S.dlg = newDlg(d.gid ? {where: "gid:" + d.gid, step: d.step || ""} : d.con ? {where: "con:" + d.con} : {free: true, where: "tl:"}); },
  xtype: d => { S.dlg.ty = d.t; },
  close: () => { S.dlg = null; },
  xcopy: async () => { const r = await api("/api/prompt", draftOf(S.dlg)); await copy(r.text, "draft"); },
  xok: async () => { const D = S.dlg; if (D.txt.trim().length < 3) return;
    await api("/api/queue", draftOf(D)); S.queue = await api("/api/queue"); S.dlg = null; say("Put on the fix queue."); },
  copy: async d => { const r = await api("/api/prompt/" + d.q); await copy(r.text, d.q); },
  qnote: d => { S.dlg = {type: "note", kind: "note", q: d.q, txt: ""}; },
  qreopen: d => { S.dlg = {type: "note", kind: "reopen", q: d.q, txt: ""}; },
  stset: async d => { await api("/api/state", {gid: d.g, step: +d.i, state: $("stsel").value}); S.states = await api("/api/states"); },
  stclear: async d => { await api("/api/state", {gid: d.g, step: +d.i, state: ""}); S.states = await api("/api/states"); },
  nok: async () => { const D = S.dlg; await qact(D.q, D.kind, D.txt); S.dlg = null; },
  qtop: d => qact(d.q, "top"), qup: d => qact(d.q, "up"), qdn: d => qact(d.q, "down"),
  qoff: d => qact(d.q, "off"), qback: d => qact(d.q, "back"), qclose: d => qact(d.q, "close"),
};

document.addEventListener("click", async e => {
  const el = e.target.closest("[data-a]"); if (!el || el.disabled) return;
  try { const r = A[el.dataset.a](el.dataset); if (r && r.then) await r; } catch (err) { say("Could not do that: " + err.message, true); return; }
  if (S.dlg === null || !S.keep) draw(); S.keep = 0;
});
document.addEventListener("click", e => {  // remember the Advanced group open or closed
  if (!e.target.closest("#advsum")) return;
  setTimeout(() => { try { localStorage.setItem("gmAdv", $("adv").open ? "1" : "0"); } catch (err) { /* ignore */ } }, 0);
});
document.addEventListener("input", e => {
  const k = e.target.dataset.in; if (!k || !S.dlg) return;
  if (k === "txt") { S.dlg.txt = e.target.value; const ok = $("dok"); if (ok) ok.disabled = S.dlg.txt.trim().length < 3; return; }
  S.dlg[k] = e.target.value; draw();
});
document.addEventListener("change", e => { if (e.target.id === "qf") { S.qf = e.target.value; S.qshow = 50; draw(); } });
document.addEventListener("focusout", () => { if (S._pendingDraw) { S._pendingDraw = false; setTimeout(draw, 80); } });
document.addEventListener("toggle", async e => {  // the prompt is only made when Details is opened
  const d = e.target; if (!d.open || !d.dataset || !d.dataset.q) return;
  try { const r = await api("/api/prompt/" + d.dataset.q); const p = $("pr-" + d.dataset.q); if (p) p.textContent = r.text; } catch (err) { say(err.message); }
}, true);
addEventListener("hashchange", () => { route(); S.dlg = null; draw(); });
addEventListener("keydown", e => { if (e.key === "Escape" && S.dlg) { S.dlg = null; draw(); } });

// Started only once every script file has loaded: the pages draw() names are defined in files after this one, and a quick first answer
// from the helper used to reach draw() before them and leave the page empty.
const start = async () => { route(); try { await refresh(); } catch (e) { $("main").innerHTML = `<div class="fail">The helper did not answer: ${esc(e.message)}</div>`; return; } draw(); if (typeof loadPage === "function") loadPage(); };
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
