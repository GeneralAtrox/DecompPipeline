"use strict";
// Game Monitor, slice 5: step 7 (60 fps check) and step 8 (Release), each one guided card. Step 7 shows the last verdict read from the game's own log;
// step 8 shows the check first, then the approval (which asks again before anything is made public). Data: /api/run/<game>?step=6 and ?step=7.
// Nearest existing: mockup/play.js timeStep and relStep (same screens; these read the log and the game's files, and Approve runs publish-release.ps1).

const TM_JOBS = {"release-record": (g, r) => r.rel.prompt};

// Step 7: no result yet: time it; it passes: accept it; it fails: try again or an agent; accepted: continue.
function timeGuide(g, r) {
  const f = r.fps, t = r.time, acc = isDone(g, 6), counts = !!f && !f.unreadable && !!f.counts, pass = counts && f.verdict === "pass";
  let head;
  if (!f) head = `<div class="mu">No 60 fps result is recorded yet. The game's log has no timing line yet.</div>`;
  else if (f.unreadable) head = `<div class="mu">The game's log could not be read, so the result is ${NOREC}.</div>`;
  else head = `<div style="margin:6px 0"><b class="${counts ? (pass ? "p" : "f") : "w"}">${counts ? (pass ? "Passes 60 fps" : "Too slow: fails 60 fps") : "Not counted yet"}</b>
    ${counts ? "" : `<div>${esc(f.why)} Only a play on your laptop at full size gives a pass or fail.</div>`}
    <div class="mu">${counts ? `99 out of 100 frames were made in ${f.p99} ms or less (the bar is 16.67 ms). ${f.late} of ${f.shown} shown frames were late.` : "The log's newest timing line is shown only under For agents."} ${f.kept ? `Kept verdict, measured ${esc(f.kept)}: the same build and recording were pressed again, so nothing was played again. Played ${esc(f.when)}` : "Played " + esc(f.when)}${f.build ? "; the game's build is from " + esc(f.build) : ""}.</div></div>`;
  const time = !counts && !acc, again = f && f.kept && t.ok ? `<div class="row" style="margin:6px 0"><button class="b"${at("rstart", {g: g.id, m: "Main laptop", i: 6, again: 1})}>Measure again</button><span class="mu">Plays the recording again (about a minute); leave your laptop alone while it runs.</span></div>` : t.ok ? startBox(g, r, 6, false, "Time it again") : "";
  addMore(`<h3>The last result</h3>${head}${time ? "" : again}${buildLine(r)}${t.ok ? recList(g, r, 6) : `${(r.rb || {}).recs && !r.rb.recs.length ? `<div class="mu">${esc(r.rb.keep_how)}</div>` : ""}${fetchBtn(g, r, 6)}`}`
    + ((r.play || {}).ok ? `<h3>Or time it by playing</h3><div class="mu">Start the game here, play, and close it.</div>${gameBox(g, r, 6, true)}` : "")
    + det(`<div>Newest log with a verdict: <code>${esc(f && f.file || NOREC)}</code></div>${f && f.build_file ? `<div>Build: <code>${esc(f.build_file)}</code></div>` : ""}
     ${f && f.machine ? `<div>${counts ? "" : "Newest line: p99 " + f.p99 + " ms, " + f.late + " late of " + f.shown + " shown. "}Played on ${esc(f.machine)} at ${esc(f.size)}; your laptop is ${esc(r.target)}${f.old_line ? "; older verdict line" : ""}.</div>` : ""}
     ${(r.records || []).map(x => `<div>Timing note: <code>${esc(x[0])}</code> (${esc(x[1])})</div>`).join("") || "<div>No timing note in the game's files.</div>"}
     <div>${esc(t.det)}</div>`));
  if (acc) { S.see = []; return `<div><span class="p">60 fps accepted.</span>${counts ? ` 99 out of 100 frames were made in ${f.p99} ms or less.` : ""}</div>`; }
  if (pass) {
    S.see = ["60 fps accepted here, and Release open"];
    return `<div><b class="p">It passes 60 fps.</b> 99 out of 100 frames were made in ${f.p99} ms or less (the bar is 16.67 ms).</div>
      <div class="row" style="margin:8px 0"><button class="b pos big"${at("tmaccept", {g: g.id})}>Accept the 60 fps result</button><span class="mu">Release stays shut until you accept it.</span></div>`;
  }
  if (counts) {
    S.see = [];
    return `<div class="fail"><b>Too slow: it fails 60 fps.</b> 99 out of 100 frames needed up to ${f.p99} ms (the bar is 16.67 ms); ${f.late} of ${f.shown} shown frames were late.</div>
      ${failBox(g, "99 out of 100 frames needed up to " + f.p99 + " ms against the 16.67 ms bar.", 6, f.kept && t.ok ? {again: 1} : {})}`;
  }
  S.see = t.ok ? ["a Passes 60 fps line: 99 out of 100 frames made in 16.67 ms or less"] : [];
  return `<div>${f && !f.unreadable ? "The last timing line does not count yet." : "No 60 fps result is recorded yet."} It plays a recording back for about a minute; leave your laptop alone while it runs.</div>
    ${t.ok ? startBox(g, r, 6) : `<div class="warn">${esc(t.why)}</div>${fetchBtn(g, r, 6)}${promptRow(g, "problem", "The 60 fps check cannot run for " + g.name + ": " + t.why, 6)}`}`;
}

// Step 8: check the release first (nothing is uploaded), then approve it (asks once more, naming the page, before anything is public).
function relGuide(g, r) {
  const l = r.rel, key = "rel:" + g.id, ver = (l.tag || "").replace(/^v/, ""), a = l.approve, d = l.dry, last = r.last;
  const st0 = last && last.stages && last.stages[0], bad = !!last && lastFailed(last, 7), checked = !!st0 && st0.stage === "check" && last.state === "finished" && !bad;
  const mark = c => c.ok === true ? `<span class="p">&#10004;</span>` : c.ok === false ? `<span class="f">&#10006;</span>` : `<span class="n">?</span>`;
  const checks = l.checks.map(c => `<div class="kv"><span>${mark(c)} ${esc(c.t)}</span><span class="mu">${c.ok === true ? "yes" : c.ok === false ? "no" : NOREC}${c.block ? "" : " (does not block)"}</span></div>`).join("");
  const what = l.tag ? `Release ${esc(g.name)} version ${esc(ver)} for Windows: ${l.files.length} file${l.files.length === 1 ? "" : "s"}, signed with your key.` : `Which version to release is ${NOREC}.`;
  const sure = S.conf === key ? `<div class="note"><b>This puts ${esc(g.name)} version ${esc(ver)} on its public release page (${esc(l.repo)}), with ${l.files.map(esc).join(", ")}, signed with your key.
      It cannot be undone.</b><div class="row" style="margin-top:6px"><button class="b pos sm"${at("relgo", {g: g.id, repo: l.repo, tag: l.tag})}>Yes, release it</button>
      <button class="b sm"${at("rconf", {k: ""})}>Do not release</button></div></div>` : "";
  const approve = (cls, lab) => `<button class="b ${cls}"${at("rconf", {k: key})}>${lab}</button>`;
  const checkBtn = (cls, lab) => `<button class="b ${cls}"${at("reldry", {g: g.id})}>${lab}</button>`;
  addMore(`<h3>Checks first</h3>${checks}` + (checked && d.ok ? `<div class="row" style="margin:6px 0">${checkBtn("sm", "Check the release again")}</div>` : "")
    + (!checked && d.ok && a.ok && !isDone(g, 7) ? `<div class="row" style="margin:6px 0">${approve("sm", "Approve the release without checking first")}<span class="mu">You still confirm before anything is made public.</span></div>` : "")
    + (last && !bad ? lastResult(g, last, 7) : "")
    + det(`<div>The only release path (approving runs this):</div><pre class="log">${esc(a.shown || "(not available: " + (l.missing.join(", ") || "no repository") + " not recorded)")}</pre>
     ${d.shown ? `<div>Check first adds -DryRun:</div><pre class="log">${esc(d.shown)}</pre>` : ""}<div>Script: <code>${esc(l.script)}</code>. Repository from the catalogue: <code>${esc(l.repo || NOREC)}</code>; tag <code>${esc(l.tag || NOREC)}</code>.</div>
     <div>${esc(a.det || "")}</div>`));
  if (isDone(g, 7)) { S.see = []; return `<div>${esc(g.name)} ${ver ? "version " + esc(ver) + " " : ""}is released.</div>${sure}`; }
  if (bad) { S.see = []; return sure + lastResult(g, last, 7); }
  if (checked) {
    if (!a.ok) { S.see = []; return `<div>The check passed: the files are signed and listed, and nothing was uploaded.</div><div class="warn">${esc(a.why || "It cannot be approved yet.")}</div>${promptRow(g, "tool", l.prompt, 7)}`; }
    S.see = ["the game on its public release page, signed with your key"];
    return `<div>The check passed: the files are signed and listed, and nothing was uploaded. ${what}</div><div class="row" style="margin:8px 0">${approve("pos big", esc(STEPS[7].lab))}<span class="mu">You confirm once more, naming the page.</span></div>${sure}`;
  }
  if (d.ok) {
    S.see = ["a list of the files that would go out; nothing is uploaded and nothing becomes public"];
    return `<div>${what} Check it first: this signs the files and lists what would go out.</div><div class="row" style="margin:8px 0">${checkBtn("pri big", "Check the release first")}</div>${sure}`;
  }
  if (a.ok) { S.see = ["the game on its public release page, signed with your key"]; return `<div>${what}</div><div class="row" style="margin:8px 0">${approve("pos big", esc(STEPS[7].lab))}<span class="mu">You confirm once more, naming the page.</span></div>${sure}`; }
  S.see = [];
  return `<div class="warn">${esc(d.why || a.why || "The release cannot be made yet.")}</div>${promptRow(g, "tool", l.prompt, 7)}`;
}

// The Try again of a failed check or release: the check again, or (a failed release) the confirmation again; the second button copies a note for an agent.
function relFail(g, sent) {
  const rr = S.run[rkey(g.id, 7)] || {}, l = rr.rel || {dry: {}, approve: {}}, st0 = rr.last && rr.last.stages && rr.last.stages[0], chk = !!st0 && st0.stage === "check";
  const on = chk ? l.dry.ok : l.approve.ok;
  return `<div class="row" style="margin-top:6px">${on ? `<button class="b pri"${chk ? at("reldry", {g: g.id}) : at("rconf", {k: "rel:" + g.id})}>Try again</button>` : ""}
   ${fixBtn(g, "problem", WHATS[7] + " failed: " + sent, 7, !on)}</div><div class="mu">Get an agent to fix it copies a note for an agent. Nothing is sent by itself.</div>`;
}

Object.assign(A, {
  tmaccept: async d => { await api("/api/timing/accept", {gid: d.g}); S.states = await api("/api/states"); say("You accepted the 60 fps result."); },
  reldry: async d => { await api("/api/release/start", {gid: d.g, dry: true}); S.run[rkey(d.g, 7)] = await api("/api/run/" + d.g + "?step=7"); say("Checking the release; nothing is uploaded."); },
  relgo: async d => { S.conf = ""; await api("/api/release/start", {gid: d.g, confirm: true, repo: d.repo, tag: d.tag}); S.run[rkey(d.g, 7)] = await api("/api/run/" + d.g + "?step=7"); say("Releasing."); },
});
