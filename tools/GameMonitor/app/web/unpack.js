"use strict";
// Game Monitor, wizard step b: packed discs (.zip, .7z). Lists them, unpacks one on his press, shows the progress and the result.
// Nearest existing: wizard.js wizDisc (loose disc files only). Server side: gm_unpack.py (list, start, progress), gm_unpackrun.py (the work).

S.unp = null;     // the unpacking in view: {id, path, line, done, total, running, result}
S.unpKeep = {};   // archive path -> false when he unticked "Delete the packed file afterwards"
const unpDel = p => S.unpKeep[p] !== false;
const unpMsg = (a, c) => "Unpack the packed " + c.name + " disc " + a.name + " (" + a.path + ") so the wizard can use it. " + (a.why || "It did not unpack.");

function unpCards(c) {
  const list = c.archives || [], u = S.unp, r = u && u.result;
  let top = "";
  if (u && u.running) {
    const pc = u.total ? Math.min(100, Math.round(100 * u.done / u.total)) : 0;
    top = `<div class="note"><b id="unpline">${esc(u.line)}</b><div class="bar" style="margin:6px 0"><i id="unpbar" style="width:${pc}%"></i></div>
     <button class="b sm"${at("unpstop", {id: u.id})}>Stop</button></div>`;
  } else if (r && r.state === "ok") {
    const n = r.discs.length, name = p => p.split(/[\\/]/).pop();
    top = `<div class="note">&#10004; <b>Unpacked and checked.</b> ${n === 1 ? esc(name(r.discs[0])) + " is picked." : n + " discs are inside. Pick one in the list above."}
     ${r.deleted === "recycle" ? "The packed file is in the Recycle Bin." : r.deleted === "kept" ? esc(r.note) : "The packed file was kept."}</div>`;
  } else if (r) {
    top = `<div class="warn">&#9888; <b>${esc(r.why)}</b><div class="row" style="margin-top:6px"><button class="b sm pri"${at("unpgo", {p: u.path})}>Try again</button>
     <button class="b sm"${at("unpfix", {p: u.path})}>Get an agent to fix it</button></div></div>`;
  }
  const rows = list.map(a => a.ok
    ? `<div class="item"><b>${esc(a.label)}</b><div class="row" style="margin-top:4px"><button class="b sm pri"${at("unpgo", {p: a.path})}${u && u.running ? " disabled" : ""}>Unpack it</button>
       <label class="chk"><input type="checkbox"${unpDel(a.path) ? " checked" : ""}${at("unpdel", {p: a.path})}> Delete the packed file afterwards (saves ${esc(a.size_h)})</label></div></div>`
    : `<div class="item" style="opacity:.55"><b>${esc(a.label)}</b><div class="mu">${esc(a.why)}</div>
       <button class="b sm"${at("unpfix", {p: a.path})}>Get an agent to fix it</button></div>`).join("");
  if (!rows && !top) return "";
  return `<div class="mu" style="margin-top:10px">Packed files in the ${esc(c.name)} folder (they must be unpacked first):</div>${top}${rows}
   <div class="mu">The packed file goes to the Recycle Bin only after the unpacked disc has been checked, and only if it fits there.</div>`;
}

async function unpPoll(id) {
  if (!S.unp || S.unp.id !== id) return;
  const was = S.unp;
  try { S.unp = Object.assign({}, was, await api("/api/unpack/status?id=" + id)); } catch (e) { S.unp = Object.assign({}, was, {running: false, result: {state: "fail", why: e.message}}); }
  if (S.view !== "wiz") return;
  if (S.unp.running) {
    const l = $("unpline"), b = $("unpbar"); if (l) l.textContent = S.unp.line; if (b) b.style.width = (S.unp.total ? Math.min(100, 100 * S.unp.done / S.unp.total) : 0) + "%";
    setTimeout(() => unpPoll(id), 800); return;
  }
  const r = S.unp.result;
  S.wd = await api("/api/wizard");  // the new folder is a disc folder now; the packed file may be gone
  if (r && r.state === "ok" && r.discs.length === 1) {
    const W = S.wz, p = r.discs[0].toLowerCase(), c = wcon(W.con), d = c && c.discs.find(x => x.images.some(i => i.path.toLowerCase() === p));
    if (d) A.wpick({p: d.images.find(i => i.path.toLowerCase() === p).path, f: d.dir, n: d.name});
  }
  draw();
}

Object.assign(A, {
  unpdel: d => { S.unpKeep[d.p] = !unpDel(d.p); },
  unpgo: async d => { const r = await api("/api/unpack/start", {con: S.wz.con, path: d.p, delete: unpDel(d.p)});
    S.unp = {id: r.id, path: d.p, line: "Starting...", done: 0, total: 0, running: true, result: null}; draw(); unpPoll(r.id); },
  unpstop: async d => { await api("/api/unpack/stop", {id: d.id}); },
  unpfix: async d => { const c = wcon(S.wz.con), a = ((c && c.archives) || []).find(x => x.path === d.p) || {name: d.p.split(/[\\/]/).pop(), path: d.p, why: S.unp && S.unp.result ? S.unp.result.why : ""};
    const r = await api("/api/prompt", {type: "new", text: unpMsg(a, c || {name: S.wz.con}), con: S.wz.con, notes: []}); await copy(r.text, "unpfix"); },
});
