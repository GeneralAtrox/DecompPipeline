"use strict";
// Game Monitor, slices 2-4: the run buttons of steps 1-4 and 6 (Onboard, Raw C, Boot, Nativiser, go-live checks). Everything shown comes from the helper's /api/run/<game>?step=N.
// Nearest existing: mockup/steps.js strip() and stageTable() (same layout; these read real files and a real process).

S.run = {}; S.runBusy = {}; S.rn = {m: "", note: ""}; S.stopping = ""; S.conf = "";
const RUNST = {error: "stopped", partial: "stopped (part done)", none: "not reached", ok: "done", "not-applicable": "not needed", stale: "out of date"};
const AGAINL = ["Run onboarding again", "Run translate and judge again", "Run the boot check again", "Run the nativiser again", "", "Run the go-live checks again", "Time it again", ""];
const WHATS = ["Onboarding", "Translate and judge", "The boot check", "The nativiser report", "", "The go-live checks", "The 60 fps check", "The release"];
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
    if (S.states[S.id]) { const lv = S.states[S.id].live = S.states[S.id].live || {}; if (r.active) lv[S.sel] = lv[S.sel] || "running"; else delete lv[S.sel]; }  // the tile follows the run
    const gr = x => !!(((x || {}).play || {}).run || {}).running;  // his own game started or ended
    const mv = x => !!(x && x.move && x.move.active);  // a move of the working files going or just ended
    const ended = was && was.active && !r.active, turned = !!was && (r.ok !== was.ok || r.why !== was.why);  // turned: a step that could not run now can (or the reverse)
    if (ended) RUNSTEPS.forEach(j => { if (j !== S.sel) delete S.run[rkey(S.id, j)]; });  // a finished step changes what the other steps may do: read them again
    if (r.active || (was && was.active) || gr(r) !== gr(was) || mv(r) || mv(was) || turned) { if (ended) S.states = await api("/api/states"); draw(); }
  } catch (e) { /* the helper is gone: the page keeps what it has */ }
}, 4000);

const isDone = (g, i) => { const s = stOf(g.id, i); return !!s && s.state === "done"; };
// A done step shows this first: the next step is the one action; running it again is a small link below.
function contBtn(g, i) {
  const n = NEXTSTEP[i];
  return isDone(g, i) && n ? `<div style="margin:8px 0"><button class="b pri big"${at("step", {i: n})}>Continue to ${n + 1}. ${esc(STEPS[n].n)}</button></div>` : "";
}

// A step that ended well (and the next step not started since) opens the card with a green line, because a run of a second or two
// left him unsure whether it had worked. Steps 3, 6 and 7 have their own guided cards (his answer is what finishes them), so they get none.
S.dis = {};
const dkey = (gid, id) => "gmok:" + gid + ":" + id;
const dismissed = (gid, id) => { if (S.dis[dkey(gid, id)]) return true; try { return localStorage.getItem(dkey(gid, id)) === "1"; } catch (e) { return false; } };
const hm = t => new Date(t * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
function doneBanner(g, i) {
  const prev = Object.keys(NEXTSTEP).map(Number).find(k => NEXTSTEP[k] === i);
  for (const f of [i, prev]) {
    const nx = NEXTSTEP[f];
    if (f == null || nx == null || ![0, 1, 3].includes(f)) continue;
    ensureRun(g.id, f); ensureRun(g.id, nx);
    const r = S.run[rkey(g.id, f)], l = r && r.last;
    if (!l || r.active || dismissed(g.id, l.id)) continue;
    if ((r.times || []).some(t => t.step === nx && t.started > l.started) || (S.run[rkey(g.id, nx)] || {}).active) continue;  // the next step was started since
    const sts = l.stages || [], ok = l.state === "finished" && !lastFailed(l, f);
    const limit = f === 1 && !ok && !NOWS.test(sts.map(x => x.message || "").join("\n") + (l.tail || []).join("\n")) && (l.state === "timeout" || (l.state === "finished" && sts.some(x => x.stage === "translate" && x.status === "partial")));
    if (!ok && !limit) continue;  // failed or stopped: the card keeps Try again / Get an agent to fix it
    const nxt = `step ${nx + 1}: ${STEPS[nx].n}`, ok2 = `<button class="lk"${at("bok", {k: dkey(g.id, l.id)})}>OK</button>`;
    if (limit) {
      const c = r.chain;
      if (f === 1 && c && (c.on || REAL.includes(c.why))) continue;  // it carries on by itself, or the card says why it stopped
      return `<div class="note"><b>It paused at its time limit.</b> ${partsTxt(c)} Press Carry on; from then on it carries on by itself. ${ok2}</div>`;
    }
    const fresh = sts.some(x => x.at && new Date(x.at.replace(" ", "T")).getTime() / 1000 >= l.started - 5);
    const what = sts.length && !fresh ? "Every stage was already done by an earlier run, so nothing was run again." : "It finished at " + hm(l.ended || l.started) + " and took " + dur(Math.round((l.ended || l.started) - l.started)) + ".";
    return `<div class="okbar"><b>${esc(STEPS[f].n)} is done.</b> ${esc(what)} <b>Now do ${esc(nxt)}.</b> ${ok2}</div>`
      + (f === i ? `<div class="row" style="margin:6px 0"><button class="b pri big"${at("step", {i: nx})}>Go to ${esc(nxt)}</button></div>` : "");
  }
  return "";
}

S.bs = {};  // step 3: the stage he skipped ahead to, per game
const BSTAGE = {check: 0, fail: 0, play: 1, ask: 2};
const answerBtns = g => `<div class="row" style="margin:6px 0"><button class="b pos big"${at("stans", {g: g.id, st: "done"})}>It reached the main menu</button>
  <button class="b"${at("stans", {g: g.id, st: "failed"})}>It did not reach the main menu</button></div>`;

// Step 3 is a short guided sequence in one card and only the stage he is at shows: (a) the no-window check, (b) playing it, (c) his answer.
function bootGuide(g, r) {
  const p = r.play || {}, run = p.run, s = stOf(g.id, 2), by = !!s && s.by === "you", ts = s && s.when ? (Date.parse(String(s.when).replace(" ", "T")) || 0) / 1000 : 0;
  const later = !!run && by && run.started > ts;  // he started the game again after his answer
  const bad = !!r.last && lastFailed(r.last, 2), booted = (!!r.last && !bad) || (!!s && s.state === "part"), canCheck = r.ok && r.picks.some(x => x.ok);
  const skip = (to, text) => `<div style="margin-top:8px"><button class="lk"${at("bskip", {g: g.id, s: to})}>${text}</button></div>`;
  const rest = () => addMore(factsBox(r) + (r.last && !bad ? lastResult(g, r.last, 2) : "") + (r.ok ? `<h3>The no-window check</h3>` + startBox(g, r, 2) : ""));
  if (s && s.state === "done" && !later) {
    S.see = []; rest(); addMore(p.ok ? `<h3>Play it again</h3>${gameBox(g, r, 2, true)}` : "");
    return `<div>${by ? "You said the game reached its main menu." : "The game is recorded as having reached its main menu."}</div>`;
  }
  if (by && s.state === "failed" && !later) {
    S.see = []; rest();
    return `<div class="fail">You said it did not reach the main menu.</div><div class="row" style="margin-top:6px">${p.ok ? `<button class="b pri"${at("gstart", {g: g.id, i: 2})}>Try again</button>` : ""}
      ${fixBtn(g, "problem", "The game did not reach the main menu when the user played it", 2, !p.ok)}</div><div class="mu">Get an agent to fix it copies a note for an agent. Nothing is sent by itself.</div>${run && run.running ? gameBox(g, r, 2, true) : ""}`;
  }
  let st = run ? "ask" : bad || (s && s.state === "failed") ? "fail" : booted || (!canCheck && p.ok) ? "play" : "check";
  if (BSTAGE[S.bs[g.id]] > BSTAGE[st]) st = S.bs[g.id];
  if (st === "fail") {
    S.see = []; addMore(factsBox(r));
    const pf = r.plain_fail, say = s && s.by === "run" && s.say ? s.say : pf ? pf.say : "";  // the plain reason; the technical line goes to the agent note only
    if (pf && pf.edge) return `<div class="note">${esc(pf.say)}</div>` + (p.ok ? skip("play", "Play it anyway") : "");  // the kit's limit: no Fix prompt
    return (r.last && bad ? lastResult(g, r.last, 2) : `<div class="fail">${esc(say || "The no-window check is recorded as having gone wrong.")}</div>${failBox(g, say ? say + (pf ? " Technical: " + pf.tech : "") : "It is recorded as having gone wrong.", 2)}`) + (p.ok ? skip("play", "Skip the check and play it to the main menu") : "");
  }
  if (st === "check") {
    S.see = canCheck ? ["a line saying the build booted, with no errors"] : []; addMore(factsBox(r));
    return `<h3>First, check that it boots</h3><div>The app builds the game and runs it for a few seconds with no window, to catch a broken build before you play.</div>${r.ok ? startBox(g, r, 2) : offBox(g, r, 2)}${p.ok ? skip("play", "Skip to playing it") : ""}`;
  }
  rest();
  if (st === "play") {
    S.see = p.ok ? ["the game's window, and then its main menu"] : [];
    const why = r.ok ? "No machine that can run it is ticked on the Machines page." : r.why;
    return `<h3>Now play it to the main menu</h3>${booted ? `<div class="mu">The no-window check passed.</div>` : `<div class="mu">The no-window check cannot run yet: ${esc(why)}</div>`}
      <div>The game opens in its own window on your laptop, as the launcher does. Play until you reach the main menu, then come back here and say what happened.</div>${gameBox(g, r, 2)}${p.ok ? skip("ask", "Skip to: did it reach the main menu?") : ""}`;
  }
  S.see = ["this step marked done once you say it reached the main menu"];
  return `<h3>Did it reach the main menu?</h3><div>Play until you see the game's main menu, then say what happened.</div>${answerBtns(g)}${gameBox(g, r, 2, true)}`;
}

// No machine can take the step. When the only thing in the way is his own tick on the Machines page, say so and take him there.
const busyLine = (p, g, i, cur) => (p.move || p.setup) && g ? moveLine(p, g, i, !!cur) : `<div class="warn">${esc(p.why)}${p.busy ? ` <button class="lk"${at("open", {id: p.busy.gid})}>Open ${esc(p.busy.game)}</button>` : ""}${p.space && p.space.gid ? ` <button class="lk"${at("spnav", {n: p.space.machine, g: p.space.gid})}>Bring back and clear ${esc(p.space.game)}</button>` : ""}</div>`;
const blocked = p => p.busy || p.nows || p.off || p.space;  // not offered for a plain reason that is the news itself: shown on the card, not under Details
function noMachine(picks, g, i) {
  const bz = picks.filter(blocked);
  if (bz.length) return bz.map(p => busyLine(p, g, i)).join("") + (bz.some(mvOk) ? "" : `<div class="warn">${picks.some(p => p.busy) ? "No other machine can run this, so it waits until the machine above is free." : "No machine can run this right now."}</div>`);
  const tick = picks.some(p => !p.ok && /not ticked/.test(p.why || ""));
  return tick ? `<div class="warn">No machine that can run this is ticked for heavy work. Tick one on the Machines page, then come back and start it.</div>
   <div class="row" style="margin:4px 0"><button class="b pri"${at("nav", {v: "mach"})}>Open Machines</button></div>` : `<div class="warn">It cannot start on any machine yet.</div>`;
}

// Pressed while its machine was busy with another game (gm_wait.py): the wait line and Don't wait, instead of the start button.
const whoW = m => m === "Main laptop" ? "this laptop" : m;
const waitBox = (g, r, i) => `<div class="note">${esc(r.wait.line)}<div class="row" style="margin-top:6px"><button class="b sm"${at("rwait", {g: g.id, i, cancel: 1})}>Don't wait</button>
  <span class="mu">It keeps waiting if you close this page or restart the Game Monitor.</span></div></div>`;
function startBox(g, r, i, quiet, lab) {
  const top = (r.files_on ? `<div class="mu">${esc(r.files_on)}</div>` : "") + (r.wait && r.wait.ended ? `<div class="mu">${esc(r.wait.ended)}</div>` : "");
  if (r.wait && r.wait.line) return top + waitBox(g, r, i);
  return top + startBox0(g, r, i, quiet, lab);
}
function startBox0(g, r, i, quiet, lab) {
  const picks = r.picks, cur = picks.find(p => p.m === S.rn.m && (p.ok || p.busy)) || picks.find(p => p.ok) || picks.find(p => p.busy), done = isDone(g, i);
  const pills = picks.map(p => `<button class="pill${cur && p.m === cur.m ? " on" : ""}"${p.ok || p.busy ? at("rmach", {m: p.m}) : p.needs_setup ? at("nav", {v: "mach"}) : " disabled"}>${esc(p.m)}${p.ok ? "" : p.busy ? " (busy)" : p.off ? " (switched off)" : p.far ? " (its files are elsewhere)" : p.nows ? " (no working files)" : p.needs_setup ? " (needs setup)" : " (cannot run this yet)"}</button>`).join(" ");
  const offer = picks.some(q => q.m === "Main laptop" && q.ok);
  const busyBox = picks.filter(blocked).map(p => busyLine(p, g, i, cur)).join("");  // cur: a machine can run it, so a move is the second choice
  const why = picks.filter(p => !p.ok && !blocked(p)).map(p => `<div class="mu">${esc(p.why)}${setupLink(p)}${p.m !== "Main laptop" && offer ? " You can run it on the Main laptop instead." : ""}</div>`).join("");
  if (cur && !cur.ok && !quiet) return busyBox + `<div class="row mu" style="margin:6px 0;font-size:12px">Runs on ${pills}</div>${keepTick(g.id, cur)}
    <div class="row" style="margin-top:8px"><button class="b pri"${at("rwait", {g: g.id, m: cur.m, i})}>Start when ${esc(whoW(cur.m))} is free</button>
    <span class="mu">It starts by itself when ${esc(whoW(cur.m))} is free, in the order pressed. You can pick another machine above instead.</span></div>${det(why)}`;
  if (cur && !cur.ok) return busyBox + `<div class="row mu" style="margin:6px 0;font-size:12px">Runs on ${pills}</div>`;
  if (!cur && busyBox) return noMachine(picks, g, i) + det(why);
  if (!cur) { const tick = picks.some(p => !p.ok && /not ticked/.test(p.why || ""));
    return noMachine(picks, g, i) + (tick ? det(why) : why + promptRow(g, "tool", "Make " + (i === 3 ? "the nativiser's report" : i === 5 ? "the go-live checks" : "the onboarding tool") + " able to run on a build machine for " + g.name + " (the plain reasons are in the user's screen note)", i)); }
  const label = lab || (i === 2 ? r.label : STEPS[i].lab), key = g.id + ":" + i, heavyWhy = i === 1 && r.mode === "hand" ? "--record keeps each function that passes, as an agent's worker does. It is refused while the workspace's own server runs." : "--user-started tells the tool you started it, so its heavy stages run on your laptop with a warning instead of a refusal.";
  const btn = done ? `<button class="lk"${at("rconf", {k: key})}>${AGAINL[i]}</button>` : `<button class="b pri"${at("rstart", {g: g.id, m: cur.m, i})}>${esc(label)}</button>`;
  const ask = S.conf === key ? `<div class="note">${esc(r.again)}<div class="row" style="margin-top:6px"><button class="b pri sm"${at("rstart", {g: g.id, m: cur.m, i})}>Run it again</button>
    <button class="b sm"${at("rconf", {k: ""})}>Keep it as it is</button></div></div>` : "";
  if (quiet) return busyBox + `<div class="row mu" style="margin:6px 0;font-size:12px">Runs on ${pills}</div>` + (i === 1 ? shareTicks(g, r, cur) : "");
  return busyBox + `<div class="row mu" style="margin:6px 0;font-size:12px">Runs on ${pills}</div>${keepTick(g.id, cur)}${i === 1 ? shareTicks(g, r, cur) : ""}
   ${i === 6 ? `<div class="warn">Leave your laptop alone while it runs: anything else you do makes the timing slower.</div>` : cur.m === "Main laptop" ? `<div class="warn">Heavy: this will slow your laptop while it runs.</div>` : ""}
   <div class="row" style="margin-top:8px">${btn}<span class="mu">${i === 1 && r.mode !== "hand" ? "Once started it carries on by itself until it is finished; Stop ends it. No window." : "Ends by itself at the time limit. No window."}</span></div>${ask}
   ${det(`<div>A click runs this exactly:</div><pre class="log">${esc(r.shown)}</pre><div class="mu">Below-normal priority, no window, one run at a time per game.
     ${heavyWhy}</div>` + why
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
  if (r.job === "edge") return `<div class="note">${esc(r.why)}</div>${det(r.det ? esc(r.det) : "")}`;  // the kit's limit on this console: no Fix prompt
  const job = r.job && JOBS[r.job];
  return `<div class="warn">${esc(r.why)}</div>${job ? promptRow(g, ["console", "boot-order", "nativ-inputs", "nativ-map", "nativ-c", "golive-inputs", "rawc-remote", "boot-dc"].includes(r.job) ? "tool" : "new", job(g, i), i)
    : promptRow(g, "problem", WHATS[i] + " cannot run: " + r.why, i)}${det(r.det ? esc(r.det) : "")}`;
}

// Nothing can be pressed: the plain reason above, and this one button, which copies a note for an agent (nothing is sent by itself).
const fixBtn = (g, type, text, i, pri) => `<button class="b${pri ? " pri" : ""}"${at("rprompt", {g: g.id, t: type, x: text, s: i})}>${S.copied === "run-" + type ? "Copied: paste it to an agent" : "Get an agent to fix it"}</button>`;
function promptRow(g, type, text, i) {
  return `<div class="row" style="margin-top:6px">${fixBtn(g, type, text, i, true)}<span class="mu">copies a note for an agent; nothing is sent by itself</span></div>`;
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
// small: a link instead of the big button (the game is already started, or this is under More options).
function gameBox(g, r, i, small) {
  const p = r.play || {}, run = p.run, stopping = S.stopping === "game:" + g.id;
  if (!p.ok) return `<div class="warn">${esc(p.why)}</div>${promptRow(g, "problem", "The game cannot be started from the Game Monitor: " + p.why, i)}${det(esc(p.det || ""))}`;
  const last = run ? `<span class="mu">Last started ${when(run.started)}.</span>` : "";
  const top = run && run.running ? `<div class="note"><b>Your game is running</b> since ${when(run.started)} (${ago(run.started)}). Nothing ends it by itself.
     <div class="row" style="margin-top:6px">${stopping ? `<span>It closes now, without saving.</span> <button class="b sm"${at("gstop", {g: g.id, i})}>Stop the game</button> <button class="b sm"${at("rno")}>Keep it running</button>`
       : `<button class="b sm"${at("gask", {g: g.id})}>Stop the game</button>`}</div></div>`
    : small ? `<div class="row"><button class="lk"${at("gstart", {g: g.id, i})}>${run ? "Start the game again" : "Start the game"}</button>${last}</div>`
    : `<div class="row"><button class="b pri"${at("gstart", {g: g.id, i})}>${esc(STEPS[2].lab)}</button>${last}</div>`;
  return top + det(`<div>A click runs:</div><pre class="log">${esc(p.shown)}</pre><div>Build: ${esc(p.how)}<br><code>${esc(p.build || NOREC)}</code></div>
   <div>Game log (attached to your answer and to Report a problem): <code>${esc(p.log || NOREC)}</code></div>` + (run ? `<div>Last start: process ${run.pid}, ${when(run.started)}${run.ended ? ", ended " + when(run.ended) : ""}</div>` : "")
   + (i === 5 ? `<div>${esc(p.state_det)}</div><div>At a linked state a click runs:</div><pre class="log">${esc(p.state_shown || "")}</pre>` : ""));
}
const factsBox = r => (r.facts || []).length ? `<h3>What the last headless run recorded</h3>` + r.facts.map(f => `<div class="kv"><span>${esc(f[0])}</span><span>${esc(f[1])}</span></div>`).join("") : "";

// Raw C carries on by itself (gm_chain.py): what the card says while it does, and when a pass ended only at its time bound.
const numFmt = v => Number(v).toLocaleString("en-GB");
const partsTxt = c => c && c.rows != null && c.scope ? numFmt(c.rows) + " of " + numFmt(c.scope) + " parts done." : "";
const leftTxt = m => m == null ? "" : " " + (m < 90 ? "About " + Math.max(1, m) + " minutes" : m < 6000 ? "About " + Math.round(m / 60) + " hours" : "About " + Math.round(m / 1440) + " days") + " left at the current speed.";
const slowTxt = c => (c && c.timeouts >= 3 && c.rows && c.timeouts * 10 >= c.rows ? " " + c.timeouts + " parts ran out of time and will be looked at at the end." : "")
  + (c && c.aside ? " " + numFmt(c.aside) + (c.aside === 1 ? " part got stuck and was" : " parts got stuck and were") + " set aside; they get one last try at the end." : "");
const REAL = ["noprogress", "error", "blocked"];  // why a chain stopped for a real reason
function timeBound(r) { const s = r.stages || []; return (r.state === "timeout" || r.state === "finished") && s.some(x => x.stage === "translate" && x.status === "partial") && !s.some(x => x.status === "error"); }
function chainBox(g, r) {
  const c = r.chain, a = r.active, w = S.stopping === g.id;
  const head = a ? "Running on " + esc(c.machine) + " since " + hm(c.since || a.started) + "." : c.waiting ? esc(c.waiting) : "Carrying on by itself: the next part is starting on " + esc(c.machine) + ".";
  return `<div class="note"><b>${head}</b> ${partsTxt(c)}${leftTxt(c.left_min)}${slowTxt(c)} It carries on by itself; you do not need to press anything.${shareLines(c)}
   <div class="row" style="margin-top:6px">${w ? `<span>It ends now and will not carry on; what it did so far is kept.</span> <button class="b sm"${at("rstop", {g: g.id, i: 1})}>Stop it</button> <button class="b sm"${at("rno")}>Keep it running</button>`
     : `<button class="b sm"${at("rask", {g: g.id})}>Stop</button>`}</div></div>${a ? det(stageList(a.stages || [], true) + logBlock(a)) : ""}`;
}

function runStrip(g, a, i) {
  const w = S.stopping === g.id;
  return `<div class="note"><b>Running on ${esc(a.machine)}</b> since ${when(a.started)} (${ago(a.started)}). It ends by itself at ${hm(a.started + a.limit)} if it is still going (limit ${dur(a.limit)}).
   <div class="row" style="margin-top:6px">${w ? `<span>It ends now; what it did so far is kept.</span> <button class="b sm"${at("rstop", {g: g.id, i})}>Stop it</button> <button class="b sm"${at("rno")}>Keep it running</button>`
     : `<button class="b sm"${at("rask", {g: g.id})}>Stop</button>`}</div></div>
   ${det(stageList(a.stages || [], true) + logBlock(a))}`;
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
   <div class="mu">What the job writes as it works${live ? "; it updates every few seconds" : ""}. Newest at the bottom. These lines are the tool's own notes, written for agents: you do not need to act on anything here.${live ? "" : " The result in plain words is under Last result."}</div>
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

const lastFailed = (r, i) => { const sts = (r.stages || []).filter(x => !x.extra);  // an extra (the window) never fails a step
  return r.state !== "finished" || sts.some(x => x.status === "error" || x.status === "partial") || sts.some(x => x.status !== "ok" && x.status !== "not-applicable" && x.status !== "later" && (i !== 1 || x.stage === "translate" || x.stage === "gaps")); };
const NOWS = /no project\.json|set the workspace up first|no project: pass --project|RuntimeError: no project/i;
function wsFailed(g, r, i, raw) {
  const rr = S.run[rkey(g.id, i)] || {}, ps = rr.picks || [], cur = ps.find(p => p.ok), home = rr.ws_home;
  const m = r.machine === "Main laptop" ? "this laptop" : r.machine, there = home ? home : "the machine that has them";
  const act = cur ? `<div class="row" style="margin-top:6px"><button class="b pri"${at("rstart", {g: g.id, m: cur.m, i})}>Try again on ${esc(cur.m === "Main laptop" ? "this laptop" : cur.m)}</button></div>`
    : ps.some(mvOk) ? "" : `<div class="mu">Nothing to press: wait until ${esc(there)} is free.</div>`;
  return `<h3>Last result</h3><div class="fail">This step was started on ${esc(m)}, but ${esc(g.name)}'s working files are not on that machine. Nothing was changed. ${ps.some(mvOk) ? "Move the files here with the button below, or start" : "Start"} it on ${esc(there)} when it is free.</div>${act}
   ${det(`<div>The tool said:</div><pre class="log">${esc(raw)}</pre>` + stageList(r.stages || [], false) + logBlock(r))}`;
}
function lastResult(g, r, i) {
  if (r.state === "interrupted") return spotResult(g, r, i);  // AWS took the server back: one sentence and Continue (spot.js)
  const ch = i === 1 ? (S.run[rkey(g.id, 1)] || {}).chain : null, real = !!ch && !ch.on && REAL.includes(ch.why) && !!ch.say;
  const calm = !!ch && !ch.on && !real && (timeBound(r) || (ch.why === "you" && r.state === "stopped"));  // a pause or his own Stop: not a failure
  const raw = ((r.stages || []).map(x => x.message || "").join("\n") + "\n" + (r.tail || []).join("\n")).trim();
  if (lastFailed(r, i) && NOWS.test(raw)) return wsFailed(g, r, i, raw);
  const sts = (r.stages || []).filter(x => !x.extra), bad = sts.find(x => x.status === "error" || x.status === "partial"), ok = x => x.status === "ok" || x.status === "not-applicable";
  const ended = {stopped: "You stopped it; what it did so far is kept.", timeout: "It reached its time limit and was ended; what it did so far is kept.",
    lost: "The run vanished without an end record (the helper or the machine stopped)."}[r.state];
  const all = i === 0 ? "All six stages finished." : i === 1 && (S.run[rkey(g.id, 1)] || {}).result ? S.run[rkey(g.id, 1)].result : i === 1 ? (S.run[rkey(g.id, 1)] || {}).mode === "hand" ? "The translate and judge pass finished." : "The translate pass and the list of gaps finished."
    : i === 3 ? "The nativiser report was written." : i === 5 && r.label === "Go live" ? "The new build is live." : i === 7 ? (sts[0] && sts[0].stage === "check" ? "The check finished; nothing was uploaded or made public." : "The release was made.") : i === 5 ? "The new build matches the live build and the launcher check passed." : "The build booted.";
  const sent = real ? ch.say : calm ? (ch.why === "you" ? "You stopped it. " : "It paused at its time limit. ") + partsTxt(ch) + slowTxt(ch) + " Press Carry on; from then on it carries on by itself."
    : ended || (bad ? "It stopped at the " + bad.stage + " stage." : sts.filter(x => i !== 1 || x.stage === "translate" || x.stage === "gaps").every(ok) ? all
    : "The run ended before every stage ran.");
  const why = real || calm ? "" : (bad && bad.message ? bad.stage + ": " + bad.message : "") + (r.rc ? " (exit code " + r.rc + ")" : "");
  const failed = lastFailed(r, i) && !calm, of = failed && i === 0 ? onboardFail(r, sts, bad, g) : null;
  // Onboard that went well: say whether anything ran at all (a stage done earlier keeps its old time), and that nothing waits on him.
  const fresh = sts.some(x => x.at && new Date(x.at.replace(" ", "T")).getTime() / 1000 >= r.started - 5);
  const plain = i !== 0 || failed ? "" : (fresh ? " " : " Every stage was already done by an earlier run, so nothing was run again and nothing changed. ")
    + "Nothing is missing and nothing here needs doing by you. The next step is " + STEPS[1].n + ".";
  return `<h3>Last result</h3><div class="${failed ? "fail" : "note"}">${esc((of ? of.sent : sent) + plain)} <span class="mu">(${esc(r.machine)}, ${when(r.started)}${r.ended ? ", took " + dur(Math.round(r.ended - r.started)) : ""})</span></div>
   ${calm && (((S.run[rkey(g.id, i)] || {}).picks || []).find(p => p.ok)) ? `<div class="row" style="margin-top:6px"><button class="b pri"${at("rstart", {g: g.id, m: ((S.run[rkey(g.id, i)] || {}).picks || []).find(p => p.ok).m, i})}>Carry on</button></div>` : ""}
   ${failed && !(i === 2 && ((S.run[rkey(g.id, 2)] || {}).plain_fail || {}).edge) ? (i === 7 ? relFail(g, sent + (why ? " " + why : "")) : failBox(g, sent + (why ? " " + why : ""), i, null, of)) : ""}${det(stageList(sts, false) + (why ? `<div>${esc(why)}</div>` : "") + (bad && vlist(bad.missing) ? `<div>Missing: ${esc(vlist(bad.missing))}</div>` : "") + logBlock(r))}`;
}

// Time taken: the newest ended run of each step (wall clock, start to end), and their sum. Read from whichever step's answer is loaded.
function timesBox(g) {
  const r = RUNSTEPS.map(k => S.run[rkey(g.id, k)]).find(x => x && x.times);
  if (!r || !r.times.length) return "";
  const last = {};
  r.times.forEach(t => { if (!last[t.step] || t.started > last[t.step].started) last[t.step] = t; });
  const rows = Object.values(last).sort((a, b) => a.step - b.step), sum = rows.reduce((s, t) => s + t.secs, 0);
  return `<div class="card"><h2>Time taken</h2><div class="tw"><table>${rows.map(t => `<tr><td>${t.step + 1}. ${esc(STEPS[t.step].n)}</td><td class="mu">${esc(t.machine)}, ${when(t.started)}${t.state === "finished" ? "" : ", " + esc(t.state)}</td><td>${dur(t.secs)}</td></tr>`).join("")}
   <tr><td><b>All steps</b></td><td class="mu">the newest run of each step, added up (${r.times.length} runs in all)</td><td><b>${dur(sum)}</b></td></tr></table></div></div>`;
}

// A step that went wrong: two buttons, nothing else needed. Try again starts it on the machine in use; the other copies a note for an agent.
function failBox(g, sent, i, more, of) {
  const x = of ? of.note : WHATS[i] + " failed: " + sent, r = S.run[rkey(g.id, i)], ps = (r && r.picks) || [], cur = ps.find(p => p.m === S.rn.m && p.ok) || ps.find(p => p.ok);
  const fixFirst = (!!of && !of.retry) || !cur;  // a check that failed gives the same result again: the agent button leads, Try again stays as the second choice
  const again = cur ? `<button class="b${fixFirst ? "" : " pri"}"${at("rstart", {g: g.id, m: cur.m, i, ...more})}>Try again</button>` : "";
  const fix = `<button class="b${fixFirst ? " pri" : ""}"${at("rprompt", {g: g.id, t: "problem", x, s: i})}>${S.copied === "run-problem" ? "Copied: paste it to an agent" : "Get an agent to fix it"}</button>`;
  return `<div class="row" style="margin-top:6px">${fixFirst ? fix + again : again + fix}</div>
   <div class="mu">Get an agent to fix it copies a note for an agent. Nothing is sent by itself.</div>
   ${det(`<div class="row"><button class="b sm"${at("rqueue", {g: g.id, x, s: i})}>Put it on the fix queue</button></div>
   <textarea id="rnote" rows="2" style="width:100%;margin-top:6px" placeholder="A note for the agent (optional)">${esc(S.rn.note)}</textarea><div class="mu">Nothing goes on the queue by itself.</div>`)}`;
}

Object.assign(A, {
  rmach: d => { S.rn.m = d.m; },
  rwait: async d => { S.run[rkey(d.g, +d.i)] = await api("/api/run/wait", {gid: d.g, machine: d.m || "", step: +d.i, cancel: d.cancel ? 1 : 0,
    helpers: +d.i === 1 && d.m ? alsoFor(d.g, d.m) : [], keep_on: S.keepOn[d.g] ? 1 : 0}); },
  rstart: async d => { S.conf = ""; S.run[rkey(d.g, +d.i)] = await api("/api/run/start", {gid: d.g, machine: d.m, step: +d.i, rec: S.rp[rpKey(d.g, +d.i)] || "", again: d.again ? 1 : 0, helpers: +d.i === 1 ? alsoFor(d.g, d.m) : [], keep_on: S.keepOn[d.g] ? 1 : 0}); S.keepOn[d.g] = false; },
  rconf: d => { S.conf = d.k; },
  bskip: d => { S.bs[d.g] = d.s; },
  bok: d => { S.dis[d.k] = 1; try { localStorage.setItem(d.k, "1"); } catch (e) { /* no storage: it stays closed for this visit */ } },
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
