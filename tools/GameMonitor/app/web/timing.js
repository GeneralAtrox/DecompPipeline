"use strict";
// Game Monitor: the build he plays and his recordings, worked out by the helper (gm_recs.py) for "Time it on my laptop" (step 7) and the go-live
// checks (step 6). One plain line for the build; a short pick list of recordings, newest first and picked; paths and hash under Details.
// Nearest existing: run.js startBox (the machine pills and the run button; reused here, this only adds the recording pick before it).

S.rp = {};  // his recording pick per game and step: a path from the helper's own list, never typed
const rpKey = (gid, i) => gid + ":" + i;

function buildLine(r) {
  const rb = r.rb || {}, b = rb.build || {};
  return `<div style="margin:6px 0">Build: <b>${esc(rb.build_say || NOREC)}</b></div>`
    + det(b.exe ? `<div>Exe: <code>${esc(b.exe)}</code>${b.hash ? " (sha256 " + esc(b.hash) + "…)" : ""}</div><div>${esc(b.how || "")}; read from <code>${esc(b.bat || "")}</code></div>
      <div>Map file: <code>${esc(b.map || "none beside the exe")}</code></div>` : "");
}

function fetchBtn(g, r, i) {  // his recordings on laptop2 and MAGNUS (gm_recfetch.py), only when LOCATIONS.md names some there
  return (r.rb || {}).fetch ? `<div class="row" style="margin:6px 0"><button class="b"${at("rfetch", {g: g.id, i})}>Copy my recordings from laptop2 and MAGNUS</button></div>` : "";
}

function recList(g, r, i) {
  const rb = r.rb || {}, recs = rb.recs || [];
  if (!recs.length) return `<h3>Recording</h3><div class="note">${esc(rb.no_rec || "")}</div><div class="mu">${esc(rb.keep_how || "")}</div>${fetchBtn(g, r, i)}
    ${det("Looked in: " + ((rb.rec_folders || []).map(f => `<code>${esc(f)}</code>`).join("; ") || NOREC))}`;
  const k = rpKey(g.id, i), cur = recs.find(x => x.path === S.rp[k]) || recs[0];
  return `<h3>Recording to play back</h3>` + recs.map(x => `<div><label><input type="radio" name="rp-${esc(k)}"${x.path === cur.path ? " checked" : ""}${at("rpick", {k, p: x.path})}> ${esc(x.say)}</label></div>`).join("")
    + fetchBtn(g, r, i) + det(recs.map(x => `<div><code>${esc(x.path)}</code> (${x.blanks} vertical blanks)</div>`).join(""));
}

Object.assign(A, {
  rpick: d => { S.rp[d.k] = d.p; },
  rfetch: async d => { say("Asking laptop2 and MAGNUS for your recordings…"); const x = await api("/api/recs/fetch", {gid: d.g});
    S.run[rkey(d.g, +d.i)] = await api("/api/run/" + d.g + "?step=" + d.i); say(x.say); },
});
