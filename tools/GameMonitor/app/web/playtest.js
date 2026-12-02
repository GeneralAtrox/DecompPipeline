"use strict";
// Game Monitor, slice 4: step 6 (Playtest loop). The user's checklist from the game's own pass list, his Right / Wrong / Not judged yet marks (saved per game by
// the helper), Report a problem, and the go-live checks and Go live buttons (the run button itself is drawn by run.js).
// Nearest existing: mockup/play.js playStep (the same parts with example lines and ticks); this one reads the game's real pass list.

const PT_JOBS = {
  list: g => "Make a playtest checklist for " + g.name + " in its docs folder (a markdown table headed 'Pass list' with the columns Point, Result, Evidence): front end first (logos and movies, music and effects, menus, back and options, the picture, no crash from the launcher), then the gameplay lines for this game",
  "golive-candidate": g => "Record, for Go live of " + g.name + ", the new build's clones on laptop2 in the game's .work/golive/record.json (\"game_repo\", \"dp_repo\", \"port_copy\"), so live_push.py can run from the Game Monitor after the go-live checks pass",
  "golive-remote": g => "Make Go live able to start from the Game Monitor for " + g.name + ": record where laptop2's DecompPipeline copy and the game's clones live, then let the Game Monitor run live_push.py there (docs/launcher_backup/live/live_push.py)",
  "golive-line": g => "Add " + g.name + " to the live line (live_push.py's GAMES list and the launcher's live folder), so a new build can go live from the Game Monitor"};

function playTop(g, r) {
  const c = r.checks || {lines: []}, m = c.marks || {}, ls = c.lines, n = k => ls.filter(l => (m[l.k] || {}).v === k).length;
  const head = `<h3>Play the game</h3>${gameBox(g, r, 5)}<h3>Your checklist for the live build</h3><div class="row" style="margin-bottom:6px"><button class="b"${at("preport", {g: g.id, x: ""})}>Report a problem</button>
    <span class="mu">anything wrong that is not on the list${(r.play || {}).run ? "; the game's log goes with it" : ""}</span></div>`;
  if (!c.file) return head + `<div class="note">No checklist is recorded for this game yet.</div>
    <div class="row"><button class="b sm"${at("ptprompt", {g: g.id, j: "list"})}>Copy prompt</button><span class="mu">for the agent job that would make one</span></div>`;
  const rows = ls.map(l => {
    const v = (m[l.k] || {}).v || "", b = (x, t) => `<button class="pill${v === x ? " on" : ""}"${at("pmark", {g: g.id, k: l.k, v: x, t: l.t})}>${t}</button>`;
    return `<div class="kv" style="align-items:center"><span>${esc(l.t)}<div class="mu">The agents recorded: ${esc(l.rec)}</div></span>
      <span class="row">${b("right", "Right")}${b("wrong", "Wrong")}${b("", "Not judged yet")}</span></div>`;
  }).join("");
  return head + `<div class="mu">${n("right")} right, ${n("wrong")} wrong, ${ls.length - n("right") - n("wrong")} not judged yet. Saved for this game on this computer.</div>${rows || `<div class="mu">The game's checklist has no points in it yet.</div>`}
    <div class="row" style="margin-top:6px"><button class="lk"${at("pclear", {g: g.id})}>Start the list again (for a new live build)</button></div>
    ${det(`<div>From <code>${esc(c.file)}</code> (${esc(c.when)}). The agents' results are theirs; your marks are separate.</div>` + ls.map(l => `<div><b>${esc(l.t)}</b>: ${esc(l.ev)}</div>`).join(""))}`;
}

// Go live: live_push.py on laptop2 (gm_remote), only after his confirm naming the game and the build; off with one plain reason otherwise.
function goLiveBox(g, r) {
  const l = r.live;
  if (!l) return "";
  const ask = S.conf === "live:" + g.id;
  const top = !l.ok ? `<div class="row"><button class="b pos" disabled>Go live</button></div><div class="warn">${esc(l.why)}</div>${PT_JOBS[l.job] ? promptRow(g, "new", PT_JOBS[l.job](g), 5) : ""}`
    : ask ? `<div class="note">Put <b>${esc(l.build)}</b> of <b>${esc(l.name)}</b> on the live line? Everyone who starts the game from the launcher gets it.
        <div class="row" style="margin-top:6px"><button class="b pos sm"${at("golive", {g: g.id, n: l.name, b: l.build})}>Yes, put ${esc(l.build)} live</button><button class="b sm"${at("rconf", {k: ""})}>Not now</button></div></div>`
    : `<div class="row"><button class="b pos"${at("rconf", {k: "live:" + g.id})}>Go live</button><span class="mu">It runs on laptop2; you confirm first.</span></div>`;
  return `<h3>Go live</h3>${top}${det((l.det ? `<div>${esc(l.det)}</div>` : "") + `<div>A confirmed click runs (on laptop2):</div><pre class="log">${esc(l.shown)}</pre>`)}`;
}

// The new build waiting for the go-live checks: from the fix an agent reported (its path under Details).
const candLine = r => r.cand && r.cand.exe ? `<div style="margin:6px 0">New build: <b>the fix's build, from ${esc(r.cand.when)}</b></div>${det(`<div><code>${esc(r.cand.exe)}</code>${r.cand.item ? " (fix queue item " + esc(r.cand.item) + ")" : ""}</div>`)}${buildLine(r)}` : "";

Object.assign(A, {
  pmark: async d => { await api("/api/play/mark", {gid: d.g, k: d.k, v: d.v}); S.run[rkey(d.g, 5)] = await api("/api/run/" + d.g + "?step=5");
    if (d.v === "wrong") S.dlg = newDlg({where: "gid:" + d.g, step: 5, ty: "problem", txt: "\"" + d.t + "\" is wrong when I play: "}); },
  golive: async d => { S.conf = ""; await api("/api/golive/push", {gid: d.g, confirm: 1, game: d.n, build: d.b}); S.run[rkey(d.g, 5)] = await api("/api/run/" + d.g + "?step=5"); say("Going live has started on laptop2."); },
  pclear: async d => { await api("/api/play/clear", {gid: d.g}); S.run[rkey(d.g, 5)] = await api("/api/run/" + d.g + "?step=5"); },
  preport: d => { S.dlg = newDlg({where: "gid:" + d.g, step: 5, ty: "problem", txt: d.x}); },
  ptprompt: async d => { await copy((await api("/api/prompt", {type: "new", text: PT_JOBS[d.j](game(d.g)), gid: d.g, step: 5, notes: []})).text, "pt-" + d.j); },
});
