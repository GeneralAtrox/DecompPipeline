"use strict";
// Game Monitor: bringing a game's working files to the machine a step should run on (gm_move.py, tools/AutoOnboard/onboard_move.py).
// Beside a machine without the files: one sentence and one button, with the real size and time (no button while it is measured).
// Only his progress travels; the rest is rebuilt there by the steps. On no machine at all: set them up here from the disc.
// While it moves: a running line and Stop, nothing else on the card. Stop rolls it back (the tidy run). Done: the green line and what
// to press next. Failed: one plain sentence, Try again, Get an agent to fix it. The old copy is deleted only from More options.
// Nearest existing: run.js busyLine / runStrip / doneBanner.

const whoM = m => m === "Main laptop" ? "this laptop" : m;
const mvOk = p => !!((p.move && p.move.ok) || (p.setup && p.setup.ok));  // a machine without the files that one press can fix
const gbMin = o => `${o.gb < 1 ? "under 1 GB" : "about " + o.gb + " GB"}, about ${o.min} minute${o.min === 1 ? "" : "s"}`;
const MVSTEPS = ["check", "pack", "copy", "unpack", "setaside", "swap", "records", "clean"];
const MVSAYS = {check: "checking both machines", pack: "packing its progress", copy: "copying it", unpack: "unpacking it and checking every file",
  setaside: "setting the old copy aside", swap: "putting the new copy in place", records: "updating the game's records", clean: "tidying up"};

function moveLine(p, g, i, second) {
  if (p.setup) return setupLine(p.setup, g, i, second);
  const o = p.move, nm = esc(g.name), from = esc(whoM(o.from)), to = esc(whoM(o.to));
  if (o.measuring) return `<div class="warn">${nm}'s working files are on ${from}. Measuring how much of its progress to bring to ${to} (under a minute)…</div>`;
  if (!o.ok) return `<div class="warn">${nm}'s working files are on ${from}. ${esc(o.why)}${o.busy ? ` <button class="lk"${at("open", {id: o.busy.gid})}>Open ${esc(o.busy.game)}</button>` : ""}</div>`;
  if (o.finish) return `<div class="warn">${nm}'s working files are on ${from}. <button class="b${second ? "" : " pri"}"${at("mvstart", {g: g.id, to: o.to, i})}>Finish moving them</button>
    <div class="mu">An earlier move stopped part way; this finishes it.</div></div>`;
  return `<div class="warn">${nm}'s working files are on ${from}. <button class="b${second ? "" : " pri"}"${at("mvstart", {g: g.id, to: o.to, i})}>Bring its progress to ${to}</button> (${esc(gbMin(o))}); the rest is rebuilt here as the steps run.
    <div class="mu">The copy on ${from} is set aside afterwards, not deleted.</div></div>`;
}

function setupLine(o, g, i, second) {
  const nm = esc(g.name);
  if (!o.ok) return `<div class="warn">${nm}'s working files are not on any machine yet. ${esc(o.why)}${o.busy ? ` <button class="lk"${at("open", {id: o.busy.gid})}>Open ${esc(o.busy.game)}</button>` : ""}</div>`;
  return `<div class="warn">${nm}'s working files are not on any machine yet. <button class="b${second ? "" : " pri"}"${at("mvsetup", {g: g.id, to: o.to, i})}>Set them up on this laptop from the disc</button> (about ${o.min} minutes).
    <div class="mu">It reads the disc and lists every function; nothing is copied from another machine.</div></div>`;
}

function oldLine(g, o, i) {
  const k = "mvdel:" + o.id, w = esc(whoM(o.machine));
  return `<h3>Old copy of the working files</h3><div>When ${esc(g.name)}'s working files moved to ${esc(whoM(o.to))}, the copy on ${w} was set aside (${o.gb} GB). Nothing uses it.</div>`
    + (S.conf === k ? `<div class="note">This deletes the old copy on ${w} for good (${o.gb} GB). The working files on ${esc(whoM(o.to))} are not touched.
      <div class="row" style="margin-top:6px"><button class="b pri sm"${at("mvdel", {g: g.id, id: o.id, i})}>Delete it</button> <button class="b sm"${at("rconf", {k: ""})}>Keep it</button></div></div>`
      : `<div class="row" style="margin:6px 0"><button class="b"${at("rconf", {k})}>Delete the old copy on ${w} (${o.gb} GB)</button></div>`) + det(`<div>Old copy: <code>${esc(o.path)}</code> on ${esc(o.machine)}</div>`);
}

const stopRow = (g, i, a, what) => `<div class="row" style="margin-top:6px">${S.stopping === g.id ? `<span>${what}</span> <button class="b sm"${at("rstop", {g: g.id, i})}>Stop it</button> <button class="b sm"${at("rno")}>Keep it running</button>`
  : `<button class="b sm"${at("rask", {g: g.id})}>Stop</button>`}</div>`;

// [html, only]: only = true while a move runs (the card shows nothing else, so nothing else can be pressed).
function moveBox(g, r, i) {
  const mv = r && r.move;
  if (!mv) return ["", false];
  (mv.old || []).forEach(o => addMore(oldLine(g, o, i)));
  const a = mv.active, l = mv.last, nm = esc(g.name);
  if (a) {
    if (a.move.delete) return [`<div class="note"><b>Deleting the old copy of ${nm}'s working files on ${esc(whoM(a.machine))}.</b> Started ${hm(a.started)}.</div>` + det(logBlock(a)), true];
    if (a.move.tidy) return [`<div class="note"><b>Stopping: putting ${nm}'s working files back as they were on ${esc(whoM(a.jfrom))}.</b> Started ${hm(a.started)}. This takes a minute or two.</div>` + det(logBlock(a)), true];
    if (a.move.setup) return [`<div class="note"><b>Setting up ${nm}'s working files on this laptop from the disc.</b> Started ${hm(a.started)} (${ago(a.started)} ago).
      It ends by itself at ${hm(a.started + a.limit)} if it is still going.${stopRow(g, i, a, "It ends now. Pressing Set them up again carries on from where it stopped.")}</div>` + det(logBlock(a)), true];
    const k = MVSTEPS.indexOf(a.now) + 2;  // the stage after the last one done
    return [`<div class="note"><b>Bringing ${nm}'s progress from ${esc(whoM(a.jfrom))} to ${esc(whoM(a.jto))}.</b> Started ${hm(a.started)} (${ago(a.started)} ago).
      It ends by itself at ${hm(a.started + a.limit)} if it is still going. No other game can start on ${esc(whoM(a.jto))} until it finishes.
      ${k >= 2 && k <= 8 ? `<div class="mu">Now: ${esc(MVSAYS[MVSTEPS[k - 1]])} (part ${k} of 8).</div>` : ""}
      ${stopRow(g, i, a, `It ends now and everything is put back: the files stay on ${esc(whoM(a.jfrom))}.`)}</div>` + det(logBlock(a)), true];
  }
  if (!l || dismissed(g.id, l.id)) return ["", false];
  const ok2 = `<button class="lk"${at("bok", {k: dkey(g.id, l.id)})}>OK</button>`, info = det(`<div>${esc(l.msg || "")}</div><div>${esc((l.rollback || []).join("; "))}</div>` + logBlock(l));
  const from = esc(whoM(l.jfrom)), what = "Moving the working files of " + g.name + " from " + l.jfrom + " to " + l.jto;
  const fixRow = (btn, note, pri) => `<div class="row" style="margin-top:6px">${btn}${fixBtn(g, "problem", note, i, pri)} ${ok2}</div><div class="mu">Get an agent to fix it copies a note for an agent. Nothing is sent by itself.</div>`;
  const again = `<button class="b pri"${at("mvstart", {g: g.id, to: l.jto, i})}>Try again</button> `;
  if (l.move.delete) return [(l.ok ? `<div class="okbar">The old copy on ${esc(whoM(l.machine))} is deleted. ${ok2}</div>`
    : `<div class="fail">The old copy on ${esc(whoM(l.machine))} was not deleted. Nothing else was changed. ${ok2}</div>`) + info, false];
  if (l.move.setup) return l.ok ? [`<div class="okbar"><b>${nm}'s working files are set up on this laptop.</b> Now press ${esc(i === 2 ? r.label : STEPS[i].lab)}. ${ok2}</div>`, false]
    : [`<div class="fail">Setting up ${nm}'s working files on this laptop did not finish.</div>` + fixRow(`<button class="b pri"${at("mvsetup", {g: g.id, to: l.machine, i})}>Try again</button> `,
      "Setting up the working files of " + g.name + " on this laptop from the disc (autoonboard.py --until census --fresh-here) did not finish: " + l.state) + info, true];
  if (l.move.tidy || l.state_j === "stopped") return (l.move.tidy ? l.ok : true) ? [`<div class="note">Moving stopped. Nothing was changed: ${nm}'s working files are still on ${from}. ${ok2}</div>` + info, false]
    : [`<div class="fail">Moving stopped, but putting everything back did not finish. Run nothing for ${nm} until an agent has looked.</div>` + fixRow("", what + " was stopped and its rollback did not finish: " + (l.msg || l.state), true) + info, true];
  if (l.ok) return [`<div class="okbar"><b>${nm}'s progress is now on ${esc(whoM(l.jto))}.</b> The rest is rebuilt there as the steps run. Now press ${esc(i === 2 ? r.label : STEPS[i].lab)}. ${ok2}</div>`, false];
  const stuck = l.state_j === "stuck";
  if (l.cut) return [`<div class="fail">Moving ${nm}'s working files stopped part way. Nothing is lost. Press Finish moving them to complete it.</div>
    <div class="row" style="margin-top:6px"><button class="b pri"${at("mvstart", {g: g.id, to: l.jto, i})}>Finish moving them</button> ${fixBtn(g, "problem", what + " was cut off after the old copy was set aside", i)}</div>` + info, true];
  const sent = stuck ? `Moving ${nm}'s working files stopped part way and could not be put back by itself. Run nothing for ${nm} until an agent has looked.`
    : `Moving ${nm}'s working files did not finish. Nothing was lost: they are still on ${from}, as before.`;
  return [`<div class="fail">${sent}</div>` + fixRow(stuck ? "" : again, what + " " + (stuck ? "stopped part way and was not rolled back" : "failed and was rolled back") + ": " + (l.msg || l.state), stuck) + info, true];
}

Object.assign(A, {
  mvstart: async d => { S.run[rkey(d.g, +d.i)] = await api("/api/move/start", {gid: d.g, to: d.to, step: +d.i}); },
  mvsetup: async d => { S.run[rkey(d.g, +d.i)] = await api("/api/move/start", {gid: d.g, to: d.to, step: +d.i, setup: 1}); },
  mvdel: async d => { S.conf = ""; S.run[rkey(d.g, +d.i)] = await api("/api/move/delete", {gid: d.g, id: d.id, step: +d.i}); },
});
