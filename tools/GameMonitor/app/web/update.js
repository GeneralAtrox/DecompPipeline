"use strict";
// Game Monitor: the version line and the app's own updates (gm_update.py, gm_upsup.py). One small line in the side bar; one calm
// sentence while an update waits; when the server restarts for an update the page comes back by itself to the same page and game.
// Nearest existing: main.js's side status (games and queue counts) - it is redrawn from the world data; this follows the server itself.

const UP = {v: null, token: "", down: 0, busy: false};
const upBox = (() => {
  const el = document.createElement("div");
  el.id = "upd";
  el.style.cssText = "font-size:11px;color:var(--mu);margin-top:8px;line-height:1.45";
  const side = $("side");
  side.parentNode.insertBefore(el, side.nextSibling);
  el.addEventListener("click", upClick);
  return el;
})();

const upLink = (a, t) => `<a href="#" data-u="${a}" style="color:var(--selb)">${t}</a>`;

function upWhen(t) {
  const d = new Date(t * 1000), now = new Date();
  const hm = d.toTimeString().slice(0, 5);
  return d.toDateString() === now.toDateString() ? "today " + hm : d.toLocaleDateString(undefined, {day: "numeric", month: "short"}) + " " + hm;
}

function upDraw() {
  const v = UP.v;
  if (!v) { upBox.innerHTML = ""; return; }
  if (UP.down) { upBox.innerHTML = "<b>Updating the app.</b> This page comes back by itself."; return; }
  const lines = [];
  if (v.applying) lines.push("<b>Applying an update.</b> This page comes back by itself.");
  else if (v.last) lines.push(`<b>The update could not be applied; still on the previous version.</b><br>${upLink("copy", "Copy agent prompt")} · ${upLink("seen", "OK")}`);
  else if (v.ready && v.blocked) lines.push(`<b>An update is ready but was not applied:</b> ${esc(v.blocked)}<br>${upLink("copy", "Copy agent prompt")}`);
  else if (v.ready && v.own && v.busy && (v.auto || UP.pressed)) lines.push("<b>Update ready, applying when this step finishes.</b>");
  else if (v.ready && v.own && (!v.auto || v.skip)) lines.push(`<b>An update is ready.</b> ${upLink("now", "Update now")}`);
  const when = v.applied ? `, updated ${upWhen(v.applied)}` : "";
  lines.push(`Version ${esc(v.short)} (${esc(v.date)})${when}`);
  if (v.own) lines.push(upLink("auto", v.auto ? "Turn off automatic updates" : "Turn on automatic updates"));
  upBox.innerHTML = lines.join("<br>");
}

async function upClick(e) {
  const a = e.target.dataset && e.target.dataset.u;
  if (!a) return;
  e.preventDefault();
  if (a === "copy") return copy(UP.v.prompt, "upd");
  if (a === "now") UP.pressed = true;
  UP.v = await api({auto: "/api/update/auto", now: "/api/update/now", seen: "/api/update/seen"}[a], a === "auto" ? {on: !UP.v.auto} : {});
  upDraw();
}

async function upPoll() {
  if (UP.busy) return;
  UP.busy = true;
  try {
    const v = await api("/api/update");
    if (UP.token && v.token !== UP.token) { location.reload(); return; }  // a new server: the same page and game (the address keeps them)
    UP.token = v.token; UP.v = v; UP.down = 0;
  } catch (e) {
    if (UP.token) UP.down++;  // the server is restarting
  } finally { UP.busy = false; }
  upDraw();
}
setInterval(upPoll, 3000);
upPoll();
