"use strict";
// Game Monitor, slice 5: step 7 (60 fps check) and step 8 (Release). Step 7 shows the last verdict read from the game's own log; step 8 shows what would be
// released, the checks to pass first, and the two buttons (Check the release first, Approve the release). Data: /api/run/<game>?step=6 and ?step=7.
// Nearest existing: mockup/play.js timeStep and relStep (same screens; these read the log and the game's files, and Approve runs publish-release.ps1).

const TM_JOBS = {"release-record": (g, r) => r.rel.prompt};

function timeBody(g, r) {
  const f = r.fps, t = r.time, acc = isDone(g, 6);
  let head;
  if (!f) head = `<div class="mu">No 60 fps result is recorded yet. The game's log has no timing line yet.</div>`;
  else if (f.unreadable) head = `<div class="mu">The game's log could not be read, so the result is ${NOREC}.</div>`;
  else head = `<div style="margin:6px 0"><b class="${f.counts ? (f.verdict === "pass" ? "p" : "f") : "w"}">${f.counts ? (f.verdict === "pass" ? "Passes 60 fps" : "Too slow: fails 60 fps") : "Not counted yet"}</b>
    ${f.counts ? "" : `<div>${esc(f.why)} Only a play on your laptop at full size gives a pass or fail.</div>`}
    <div class="mu">${f.counts ? `99 out of 100 frames were made in ${f.p99} ms or less (the bar is 16.67 ms). ${f.late} of ${f.shown} shown frames were late.` : "The log's newest timing line is shown only under Details."} ${f.kept ? `Kept verdict, measured ${esc(f.kept)}: the same build and recording were pressed again, so nothing was played again. Played ${esc(f.when)}` : "Played " + esc(f.when)}${f.build ? "; the game's build is from " + esc(f.build) : ""}.</div></div>`;
  const again = f && f.kept && t.ok ? `<div class="row" style="margin:6px 0"><button class="b"${at("rstart", {g: g.id, m: "Main laptop", i: 6, again: 1})}>Measure again</button><span class="mu">Plays the recording again (about a minute); leave your laptop alone while it runs.</span></div>` : "";
  const accept = f && f.counts && f.verdict === "pass" ? (acc ? `<div><span class="p">60 fps accepted</span></div>`
    : `<div class="row" style="margin:6px 0"><button class="b pos"${at("tmaccept", {g: g.id})}>Accept the 60 fps result</button><span class="mu">Release stays shut until you accept it.</span></div>`) : "";
  const timeIt = t.ok ? recList(g, r, 6) + startBox(g, r, 6)
    : `<div class="row"><button class="b pri" disabled>${esc(STEPS[6].lab)}</button></div><div class="warn">${esc(t.why)}</div>${(r.rb || {}).recs && !r.rb.recs.length ? `<div class="mu">${esc(r.rb.keep_how)}</div>` : ""}${fetchBtn(g, r, 6)}`;
  return `<h3>The last result</h3>${head}${again}${accept}
   <h3>Time it</h3>${buildLine(r)}${timeIt}
   <div class="mu">It plays the recording back on your laptop at 2560x1600 with no window, and the result above is read from it. You can also time it by playing: start the game here, play, and close it.</div>
   ${gameBox(g, r, 6)}
   ${det(`<div>Newest log with a verdict: <code>${esc(f && f.file || NOREC)}</code></div>${f && f.build_file ? `<div>Build: <code>${esc(f.build_file)}</code></div>` : ""}
     ${f && f.machine ? `<div>${f.counts ? "" : "Newest line: p99 " + f.p99 + " ms, " + f.late + " late of " + f.shown + " shown. "}Played on ${esc(f.machine)} at ${esc(f.size)}; your laptop is ${esc(r.target)}${f.old_line ? "; older verdict line" : ""}.</div>` : ""}
     ${(r.records || []).map(x => `<div>Timing note: <code>${esc(x[0])}</code> (${esc(x[1])})</div>`).join("") || "<div>No timing note in the game's files.</div>"}
     <div>${esc(t.det)}</div>`)}`;
}

function relBody(g, r) {
  const l = r.rel, key = "rel:" + g.id, ver = (l.tag || "").replace(/^v/, "");
  const mark = c => c.ok === true ? `<span class="p">&#10004;</span>` : c.ok === false ? `<span class="f">&#10006;</span>` : `<span class="n">?</span>`;
  const checks = l.checks.map(c => `<div class="kv"><span>${mark(c)} ${esc(c.t)}</span><span class="mu">${c.ok === true ? "yes" : c.ok === false ? "no" : NOREC}${c.block ? "" : " (does not block)"}</span></div>`).join("");
  const what = l.tag ? `<div>Release ${esc(g.name)}, version ${esc(ver)}, for Windows.</div><div class="mu">${l.files.length} file${l.files.length === 1 ? "" : "s"}, signed with your key.</div>`
    : `<div class="mu">Which version to release is ${NOREC}.</div>`;
  const a = l.approve, d = l.dry;
  const sure = S.conf === key ? `<div class="note"><b>This puts ${esc(g.name)} version ${esc(ver)} on its public release page (${esc(l.repo)}), with ${l.files.map(esc).join(", ")}, signed with your key.
      It cannot be undone.</b><div class="row" style="margin-top:6px"><button class="b pos sm"${at("relgo", {g: g.id, repo: l.repo, tag: l.tag})}>Yes, release it</button>
      <button class="b sm"${at("rconf", {k: ""})}>Do not release</button></div></div>` : "";
  return `${what}<h3>Checks first</h3>${checks}
   <div class="row" style="margin:8px 0"><button class="b"${d.ok ? at("reldry", {g: g.id}) : " disabled"}>Check the release first</button>
    <button class="b pos"${a.ok ? at("rconf", {k: key}) : " disabled"}>${esc(STEPS[7].lab)}</button></div>
   ${!d.ok ? `<div class="warn">${esc(d.why)}</div>` : ""}${!a.ok && a.why ? `<div class="warn">${esc(a.why)}</div>` : ""}
   ${!d.ok || a.job === "release-record" ? promptRow(g, "tool", r.rel.prompt, 7) : ""}${sure}
   <div class="mu">Check the release first signs the files and lists what would go out; nothing is uploaded and nothing becomes public.</div>
   ${det(`<div>The only release path (approving runs this):</div><pre class="log">${esc(a.shown || "(not available: " + (l.missing.join(", ") || "no repository") + " not recorded)")}</pre>
     ${d.shown ? `<div>Check first adds -DryRun:</div><pre class="log">${esc(d.shown)}</pre>` : ""}<div>Script: <code>${esc(l.script)}</code>. Repository from the catalogue: <code>${esc(l.repo || NOREC)}</code>; tag <code>${esc(l.tag || NOREC)}</code>.</div>
     <div>${esc(a.det || "")}</div>`)}`;
}

Object.assign(A, {
  tmaccept: async d => { await api("/api/timing/accept", {gid: d.g}); S.states = await api("/api/states"); say("You accepted the 60 fps result."); },
  reldry: async d => { await api("/api/release/start", {gid: d.g, dry: true}); S.run[rkey(d.g, 7)] = await api("/api/run/" + d.g + "?step=7"); say("Checking the release; nothing is uploaded."); },
  relgo: async d => { S.conf = ""; await api("/api/release/start", {gid: d.g, confirm: true, repo: d.repo, tag: d.tag}); S.run[rkey(d.g, 7)] = await api("/api/run/" + d.g + "?step=7"); say("Releasing."); },
});
