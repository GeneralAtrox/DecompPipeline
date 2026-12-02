"use strict";
// Game Monitor, slices 2-4: the run buttons of steps 1-4 and 6 (Onboard, Raw C, Boot, Nativiser, go-live checks). Everything shown comes from the helper's /api/run/<game>?step=N.
// Nearest existing: mockup/steps.js strip() and stageTable() (same layout; these read real files and a real process).

S.run = {}; S.runBusy = {}; S.rn = {m: "", note: ""}; S.stopping = ""; S.conf = "";
const RUNST = {error: "stopped", partial: "stopped (part done)", none: "not reached", ok: "done", "not-applicable": "not needed", stale: "out of date"};
const AGAINL = ["Run onboarding again", "Run translate and judge again", "Run the boot check again", "Run the nativiser again", "", "Run the go-live checks again", "", ""];
const WHATS = ["Onboarding", "Translate and judge", "The boot check", "The nativiser report", "", "The go-live checks", "", "The release"];
const RUNSTEPS = [0, 1, 2, 3, 5, 6, 7], NEXTSTEP = {0: 1, 1: 2, 2: 3, 3: 5, 5: 6, 6: 7};  // the steps with a run button; the step Continue goes to
const when = t => new Date(t * 1000).toLocaleString([], {hour: "2-digit", minute: "2-digit", day: "numeric", month: "short"});
const ago = t => { const m = Math.max(0, Math.round((Date.now() / 1000 - t) / 60)); return m < 1 ? "under a minute" : m < 90 ? m + " min" : Math.round(m / 60) + " h"; };
const rkey = (gid, i) => i ? gid + ":" + i : gid;  // step 1 keeps its old key (the wizard clears S.run[gid])

function ensureRun(gid, i) {
  const k = rkey(gid, i);
  if (S.run[k] || S.runBusy[k]) return;
  S.runBusy[k] = 1;
  api("/api/run/" + gid + "?step=" + i).then(r => { S.run[k] = r; delete S.runBusy[k]; if (S.view === "game" && S.id === gid) draw(); }).catch(() => { delete S.runBusy[k]; });
}
setInterval(async () => {  // while a run is going, keep the page current; when it ends, pick up the state it set
  if (S.view !== "game" || !RUNSTEPS.includes(S.sel) || S.dlg) return;
  const k = rkey(S.id, S.sel);
  try {
    const r = await api("/api/run/" + S.id + "?step=" + S.sel), was = S.run[k];
    S.run[k] = r;
    const gr = x => !!(((x || {}).play || {}).run || {}).running;  // his own game started or ended
    if (r.active || (was && was.active) || gr(r) !== gr(was)) { if (was && was.active && !r.active) S.states = await api("/api/states"); draw(); }
  } catch (e) { /* the helper is gone: the page keeps what it has */ }
}, 4000);

const isDone = (g, i) => { const s = stOf(g.id, i); return !!s && s.state === "done"; };
// A done step shows this first: the next step is the one action; running it again is a small link below.
function contBtn(g, i) {
  const n = NEXTSTEP[i];
  return isDone(g, i) && n ? `<div style="margin:8px 0"><button class="b pri big"${at("step", {i: n})}>Continue to ${n + 1}. ${esc(STEPS[n].n)}</button></div>` : "";
}

function runBody(g, i) {
  ensureRun(g.id, i);
  const r = S.run[rkey(g.id, i)];
  if (!r) return `<div class="mu">Reading this game's files…</div>`;
  if (r.active) return runStrip(g, r.active, i);
  if (i === 6) return timeBody(g, r) + (r.last ? lastResult(g, r.last, i) : "");
  if (i === 7) return relBody(g, r) + (r.last ? lastResult(g, r.last, i) : "");
  const box = r.ok ? startBox(g, r, i) : i === 5 && r.job === "golive-wait" ? `<div class="note">${esc(r.why)}</div>${det(esc(r.det || ""))}` : offBox(g, r, i);
  if (i === 1) return rawcTop(g, r) + box + (r.last ? lastResult(g, r.last, i) : "");
  if (i === 2) return playBox(g, r) + `<h3>Check the build without a window</h3>` + box + factsBox(r) + (r.last ? lastResult(g, r.last, i) : "");
  if (i === 3) return nativTop(g, r) + box + (r.last ? lastResult(g, r.last, i) : "");
  if (i === 5) return playTop(g, r) + `<h3>Go-live checks</h3>` + (r.ok ? candLine(r) + recList(g, r, 5) : fetchBtn(g, r, 5)) + box + goLiveBox(g, r) + (r.last ? lastResult(g, r.last, i) : "");
  return box + (r.last ? lastResult(g, r.last, i) : "");
}

// No machine can take the step. When the only thing in the way is his own tick on the Machines page, say so and take him there.
function noMachine(picks) {
  const tick = picks.some(p => !p.ok && /not ticked/.test(p.why || ""));
  return tick ? `<div class="warn">No machine that can run this is ticked for heavy work. Tick one on the Machines page, then come back and start it.</div>
   <div class="row" style="margin:4px 0"><button class="b pri"${at("nav", {v: "mach"})}>Open Machines</button></div>` : `<div class="warn">It cannot start on any machine yet.</div>`;
}

function startBox(g, r, i) {
  const picks = r.picks, cur = picks.find(p => p.m === S.rn.m && p.ok) || picks.find(p => p.ok), done = isDone(g, i);
  const pills = picks.map(p => `<button class="pill${cur && p.m === cur.m ? " on" : ""}"${p.ok ? at("rmach", {m: p.m}) : " disabled"}>${esc(p.m)}${p.ok ? "" : " (cannot run this yet)"}</button>`).join(" ");
  const offer = picks.some(q => q.m === "Main laptop" && q.ok);
  const why = picks.filter(p => !p.ok).map(p => `<div class="mu">${esc(p.why)}${p.m !== "Main laptop" && offer ? " You can run it on the Main laptop instead." : ""}</div>`).join("");
  if (!cur) return `${noMachine(picks)}${why}${promptRow(g, "tool", "Make " + (i === 3 ? "the nativiser's report" : i === 5 ? "the go-live checks" : "the onboarding tool") + " able to run on a build machine for " + g.name + " (the plain reasons are in the user's screen note)", i)}`;
  const label = i === 2 ? r.label : STEPS[i].lab, key = g.id + ":" + i, heavyWhy = i === 1 && r.mode === "hand" ? "--record keeps each function that passes, as an agent's worker does. It is refused while the workspace's own server runs." : "--user-started tells the tool you started it, so its heavy stages run on your laptop with a warning instead of a refusal.";
  const btn = done ? `<button class="lk"${at("rconf", {k: key})}>${AGAINL[i]}</button>` : `<button class="b pri"${at("rstart", {g: g.id, m: cur.m, i})}>${esc(label)}</button>`;
  const ask = S.conf === key ? `<div class="note">${esc(r.again)}<div class="row" style="margin-top:6px"><button class="b pri sm"${at("rstart", {g: g.id, m: cur.m, i})}>Run it again</button>
    <button class="b sm"${at("rconf", {k: ""})}>Keep it as it is</button></div></div>` : "";
  return `<div class="row" style="margin:6px 0">Runs on ${pills}</div>${why}
   ${i === 6 ? `<div class="warn">Leave your laptop alone while it runs: anything else you do makes the timing slower.</div>` : cur.m === "Main laptop" ? `<div class="warn">Heavy: this will slow your laptop while it runs.</div>` : ""}
   <div class="row" style="margin-top:8px">${btn}<span class="mu">Ends by itself at the time limit. No window.</span></div>${ask}
   ${det(`<div>A click runs this exactly:</div><pre class="log">${esc(r.shown)}</pre><div class="mu">Below-normal priority, no window, one run at a time per game.
     ${heavyWhy}</div>`
     + picks.filter(p => !p.ok && p.det).map(p => `<div>${esc(p.m)}: ${esc(p.det)}</div>`).join(""))}`;
}

const JOBS = {
  console: (g, i) => "Add " + g.console + " support for " + (i === 0 ? "onboarding" : i === 1 ? "the translate step" : i === 3 ? "the nativiser report" : "the boot check") + (i === 3 ? " to the nativiser (port/tools/nativiser.py), so " : " to the onboarding tool (tools/AutoOnboard), so ") + g.name + " can go on",
  disc: g => "Find the disc image for " + g.name + " and record it under the Main laptop section of its LOCATIONS.md",
  find: g => "Find or create the project folder for " + g.name,
  "nativ-map": g => "Make " + g.name + "'s build write its map file beside its exe (linker /MAP, as the Dreamcast builds do), so the nativiser can name the parts of a timing run",
  "nativ-c": g => "Record the folder of " + g.name + "'s translated C in its port/game.json (translator_c.dir), so the nativiser report can read it",
  "nativ-inputs": g => "Make the benchmark and the build record, in " + g.name + "'s own files (port/game.json or .work/nativiser-report/inputs.json), the kept timing run of each scene (perf.py --keep), the build's map file and the translated C folder, so the nativiser report (port/tools/nativiser.py report) can start from the Game Monitor",
  "golive-inputs": g => "When a card makes a new build of " + g.name + " that should go live, record it in the game's .work/golive/record.json (\"candidate\": the new port.exe, and \"game_repo\", \"dp_repo\", \"port_copy\": its clones on laptop2), so the go-live checks and Go live can start from the Game Monitor",
  "boot-order": g => "Make the boot check for " + g.name + " able to run after the translate pass without marking the translate result out of date (tools/AutoOnboard/autoonboard.py drop_from)",
  "rawc-remote": g => "Let the Game Monitor run translate and judge (tools/translate_backlog.py --project WS --record under tools/jobreg.py and tools/bounded.py) for " + g.name + " on the machine its LOCATIONS.md records its workspace on: record that machine's DecompPipeline path and start the run there",
  "nativ-timing": g => "Record new timing runs of " + g.name + " for the nativiser report (port/tools/perf.py segment --keep for the map and battle scenes, as .work/nativiser-report/jobE.py did), keep them on MAGNUS, and record their folders and the build's map file in the game's LOCATIONS.md",
  "boot-dc": g => "Make tools/launcher_check.ps1 able to check Dreamcast games (their Start Game.bat starts port.exe through play/launch.py, not a game.exe), so the Game Monitor's boot check can run for " + g.name,
  "boot-build": g => "Build " + g.name + "'s port for the first time and record the build in its LOCATIONS.md, so the boot check has something to start",
  "rawc-prepare": g => "Prepare " + g.name + "'s functions for judging on the main laptop (tools/prepare_list.py, or tools/wave.py run --game WS --stop-after translate), or record where its translation workspace is, so step 2 can translate and judge it"};
function offBox(g, r, i) {
  const lab = i === 2 ? r.label || "Check that it boots (no window)" : STEPS[i].lab, job = r.job && JOBS[r.job];
  return `<div class="row"><button class="b pri" disabled>${esc(lab)}</button></div><div class="warn">${esc(r.why)}</div>${job ? promptRow(g, ["console", "boot-order", "nativ-inputs", "nativ-map", "nativ-c", "golive-inputs", "rawc-remote", "boot-dc"].includes(r.job) ? "tool" : "new", job(g, i), i) : ""}${det(r.det ? esc(r.det) : "")}`;
}

function promptRow(g, type, text, i) {
  return `<div class="row"><button class="b sm"${at("rprompt", {g: g.id, t: type, x: text, s: i})}>Copy prompt</button><span class="mu">for the agent job that would sort this out</span></div>`;
}

// Step 2: what the last pass recorded (the tool's own translate.json and gaps.json) and the way to the function map.
function rawcTop(g, r) {
  const rc = r.recorded || {}, c = rc.counts, p = rc.pace, n = v => v == null ? NOREC : Number(v).toLocaleString("en-GB"), w = r.ws;
  const sum = !c && w ? `<div><b>${n(w.p)} of ${n(w.total)}</b> functions pass the judge. ${n(w.f)} fail it, ${n(w.j)} are not judged, ${n(w.n)} are not translated yet.</div>${r.mode === "hand" ? `<div class="mu">This game was set up by hand; these are its own judge records.</div>` : ""}`
    : c ? `<div><b>${n(c.p)} of ${n(c.scope)}</b> functions are translated and pass the judge. ${n(c.j)} were refused or not judged, ${n(c.t)} are not tried yet${c.n ? ", " + n(c.n) + " could not be translated" : ""}.</div>`
    : `<div class="mu">No translate result is recorded for this game yet.</div>`;
  const pace = p ? `<div class="mu">The last pass recorded ${n(p["recorded this run"])} in ${n(p.minutes)} min (${n(p["per minute"])} a minute); about ${n(p["projected minutes left"])} min left at that pace.</div>` : "";
  return `<div style="margin:6px 0">${sum}${pace}<div class="row" style="margin-top:6px"><button class="b"${at("opentr", {id: g.id})}>Open the translator page</button>
   <span class="mu">the function map: pick functions and put them on the fix queue</span></div></div>`;
}

// Steps 3 and 6: "Start the game" starts HIS game from its Start Game.bat in a normal window (no time limit); Stop ends that PID's tree only.
function gameBox(g, r, i) {
  const p = r.play || {}, run = p.run, stopping = S.stopping === "game:" + g.id;
  if (!p.ok) return `<div class="row"><button class="b pri" disabled>${esc(STEPS[2].lab)}</button></div><div class="warn">${esc(p.why)}</div>${det(esc(p.det || ""))}`;
  const top = run && run.running ? `<div class="note"><b>Your game is running</b> since ${when(run.started)} (${ago(run.started)}). Nothing ends it by itself.
     <div class="row" style="margin-top:6px">${stopping ? `<span>It closes now, without saving.</span> <button class="b sm"${at("gstop", {g: g.id, i})}>Stop the game</button> <button class="b sm"${at("rno")}>Keep it running</button>`
       : `<button class="b sm"${at("gask", {g: g.id})}>Stop the game</button>`}</div></div>`
    : `<div class="row"><button class="b pri"${at("gstart", {g: g.id, i})}>${esc(STEPS[2].lab)}</button><span class="mu">It opens in its own window on your laptop, as the launcher does.${run ? " Last started " + when(run.started) + "." : ""}</span></div>`;
  const linked = S.queue.filter(q => q.gid === g.id && q.state && openQ(q)).slice(0, 3);
  const st = i !== 5 || (run && run.running) ? "" : linked.length ? linked.map(q => `<div class="row" style="margin-top:6px"><button class="b"${at("gstart", {g: g.id, i, q: q.id})}>Start the game at the linked save state</button>
      <span class="mu">from your report: ${esc(q.text.slice(0, 70))}</span></div>`).join("")
    : `<div class="row" style="margin-top:6px"><button class="b" disabled>Start the game at the linked save state</button></div><div class="mu">None of your open reports has a save state linked yet.</div>`;
  return top + st + det(`<div>A click runs:</div><pre class="log">${esc(p.shown)}</pre><div>Build: ${esc(p.how)}<br><code>${esc(p.build || NOREC)}</code></div>
   <div>Game log (attached to your answer and to Report a problem): <code>${esc(p.log || NOREC)}</code></div>` + (run ? `<div>Last start: process ${run.pid}, ${when(run.started)}${run.ended ? ", ended " + when(run.ended) : ""}</div>` : "")
   + (i === 5 ? `<div>${esc(p.state_det)}</div><div>At a linked state a click runs:</div><pre class="log">${esc(p.state_shown || "")}</pre>` : ""));
}
function playBox(g, r) {
  return gameBox(g, r, 2) + `<h3>After you have played it</h3><div class="row"><button class="b pos"${at("stans", {g: g.id, st: "done"})}>It reached the main menu</button>
   <button class="b"${at("stans", {g: g.id, st: "failed"})}>It did not reach the main menu</button></div>
   <div class="mu">If it crashed or something was wrong, use Add a task above: the game's log goes with it.</div>`;
}
const factsBox = r => (r.facts || []).length ? `<h3>What the last headless run recorded</h3>` + r.facts.map(f => `<div class="kv"><span>${esc(f[0])}</span><span>${esc(f[1])}</span></div>`).join("") : "";

function runStrip(g, a, i) {
  const w = S.stopping === g.id;
  return `<div class="note"><b>Running on ${esc(a.machine)}</b> since ${when(a.started)} (${ago(a.started)}). It ends by itself after ${Math.round(a.limit / 360) / 10} hours.
   <div class="row" style="margin-top:6px">${w ? `<span>It ends now; what it did so far is kept.</span> <button class="b sm"${at("rstop", {g: g.id, i})}>Stop it</button> <button class="b sm"${at("rno")}>Keep it running</button>`
     : `<button class="b sm"${at("rask", {g: g.id})}>Stop</button>`}</div></div>
   ${stageList(a.stages || [], true)}${det(logBlock(a))}`;
}

// The console beside a step: what the running job (else the last one) wrote to its log. The helper sends the last lines every few
// seconds; the page keeps the ones it has already seen, so the console grows while the page stays open.
S.con = {};
function conLines(a) {
  const b = S.con[a.id] || (S.con[a.id] = []), t = a.tail || [];
  let k = Math.min(b.length, t.length);
  for (; k > 0; k--) if (b.slice(-k).join("\n") === t.slice(0, k).join("\n")) break;
  b.push(...t.slice(k));
  if (b.length > 3000) b.splice(0, b.length - 3000);
  return b;
}
function conBox(g, i) {
  const r = RUNSTEPS.includes(i) && S.run[rkey(g.id, i)], a = r && (r.active || r.last);
  if (!a) return "";
  const live = !!r.active, lines = conLines(a);
  return `<div class="card conw"><div class="row" style="justify-content:space-between"><h2 style="margin:0">Console</h2>
    <span class="badge ${live ? "ok" : "nt"}">${live ? "live on " + esc(a.machine) : "last run, " + when(a.started)}</span></div>
   <div class="mu">What the job writes as it works${live ? "; it updates every few seconds" : ""}. Newest at the bottom.</div>
   <pre class="log" id="gmcon">${esc(lines.join("\n") || "(nothing written yet)")}</pre></div>`;
}
const draw0 = draw;  // the console stays at its newest line through a redraw, unless he has scrolled up to read
draw = function () {
  const el = $("gmcon"), stick = !el || el.scrollTop + el.clientHeight >= el.scrollHeight - 30, top = el ? el.scrollTop : 0;
  draw0();
  const n = $("gmcon");
  if (n) n.scrollTop = stick ? n.scrollHeight : top;
};

function stageList(st, live) {
  return `<div class="tw"><table>${st.map(x => `<tr><td>${esc(x.stage)}</td><td class="mu">${esc(x.say)}</td><td class="${x.status === "ok" ? "p" : x.status === "error" ? "f" : x.status === "partial" ? "w" : "n"}">${
    esc(live && x.status === "none" ? "not reached yet" : RUNST[x.status] || x.status)}</td></tr>${(x.status === "error" || x.status === "partial") && x.message ? `<tr><td></td><td colspan="2">${det(esc(x.message))}</td></tr>` : ""}`).join("")}</table></div>`;
}
const logBlock = r => `<div>Machine: ${esc(r.machine)}; time limit ${r.limit} s; process ${r.pid || "?"}</div><div>Command:</div><pre class="log">${esc(r.shown)}</pre>
  <div>Log: <code>${esc(r.log)}</code></div><div>Last lines:</div><pre class="log">${esc((r.tail || []).join("\n") || "(nothing written yet)")}</pre>`;

function lastResult(g, r, i) {
  const sts = r.stages || [], bad = sts.find(x => x.status === "error" || x.status === "partial"), ok = x => x.status === "ok" || x.status === "not-applicable";
  const ended = {stopped: "You stopped it; what it did so far is kept.", timeout: "It reached its time limit and was ended; what it did so far is kept.",
    lost: "The run vanished without an end record (the helper or the machine stopped)."}[r.state];
  const all = i === 0 ? "All six stages finished." : i === 1 ? (S.run[rkey(g.id, 1)] || {}).mode === "hand" ? "The translate and judge pass finished." : "The translate pass and the list of gaps finished."
    : i === 3 ? "The nativiser report was written." : i === 5 && r.label === "Go live" ? "The new build is live." : i === 7 ? (sts[0] && sts[0].stage === "check" ? "The check finished; nothing was uploaded or made public." : "The release was made.") : i === 5 ? "The new build matches the live build and the launcher check passed." : "The build booted.";
  const sent = ended || (bad ? "It stopped at the " + bad.stage + " stage." : sts.filter(x => i !== 1 || x.stage === "translate" || x.stage === "gaps").every(ok) ? all
    : "The run ended before every stage ran.");
  const why = (bad && bad.message ? bad.stage + ": " + bad.message : "") + (r.rc ? " (exit code " + r.rc + ")" : "");
  const failed = r.state !== "finished" || !!bad || sts.some(x => !ok(x) && (i !== 1 || x.stage === "translate" || x.stage === "gaps"));
  return `<h3>Last result</h3><div class="${failed ? "fail" : "note"}">${esc(sent)} <span class="mu">(${esc(r.machine)}, ${when(r.started)})</span></div>
   ${stageList(sts, false)}${failed ? failBox(g, sent + (why ? " " + why : ""), i) : ""}${det((why ? `<div>${esc(why)}</div>` : "") + logBlock(r))}`;
}

function failBox(g, sent, i) {
  const x = WHATS[i] + " failed: " + sent;
  return `<div class="row"><button class="b sm"${at("rprompt", {g: g.id, t: "problem", x, s: i})}>Copy prompt</button>
   <button class="b sm"${at("rqueue", {g: g.id, x, s: i})}>Put it on the fix queue</button></div>
   <textarea id="rnote" rows="2" style="width:100%;margin-top:6px" placeholder="A note for the agent (optional)">${esc(S.rn.note)}</textarea>
   <div class="mu">Nothing goes on the queue by itself.</div>`;
}

Object.assign(A, {
  rmach: d => { S.rn.m = d.m; },
  rstart: async d => { S.conf = ""; S.run[rkey(d.g, +d.i)] = await api("/api/run/start", {gid: d.g, machine: d.m, step: +d.i, rec: S.rp[rpKey(d.g, +d.i)] || "", again: d.again ? 1 : 0}); },
  rconf: d => { S.conf = d.k; },
  rask: d => { S.stopping = d.g; }, rno: () => { S.stopping = ""; },
  rstop: async d => { S.run[rkey(d.g, +d.i)] = await api("/api/run/stop", {gid: d.g, step: +d.i}); S.stopping = ""; S.states = await api("/api/states"); },
  rprompt: async d => { const n = ($("rnote") || {}).value; const r = await api("/api/prompt", {type: d.t, text: d.x, gid: d.g, step: +d.s, notes: n ? [n] : []}); await copy(r.text, "run-" + d.t); },
  rqueue: async d => { const n = ($("rnote") || {}).value || "", it = await api("/api/queue", {type: "problem", text: d.x, gid: d.g, step: +d.s});
    if (n.trim()) await qact(it.id, "note", n);
    S.queue = await api("/api/queue"); S.rn.note = ""; say("Put on the fix queue."); },
  gstart: async d => { await api("/api/game/start", {gid: d.g, q: d.q || ""}); S.run[rkey(d.g, +d.i)] = await api("/api/run/" + d.g + "?step=" + d.i); say("Your game is starting in its own window."); },
  gask: d => { S.stopping = "game:" + d.g; },
  gstop: async d => { await api("/api/game/stop", {gid: d.g}); S.stopping = ""; S.run[rkey(d.g, +d.i)] = await api("/api/run/" + d.g + "?step=" + d.i); },
  stans: async d => { await api("/api/state", {gid: d.g, step: 2, state: d.st}); S.states = await api("/api/states"); },
  opentr: d => go("tr", d.id),
});
document.addEventListener("input", e => { if (e.target.id === "rnote") S.rn.note = e.target.value; });
