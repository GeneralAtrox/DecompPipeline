// Raw C on more than one machine (gm_share.py, onboard_share.py): tick boxes beside the machine picked, one line a machine.
// Ticking starts nothing; the ticks are remembered per game in this browser and go with the next Start, Try again or Carry on.
S.also = S.also || {};
function alsoOf(gid) {
  if (!S.also[gid]) { let v = []; try { v = JSON.parse(localStorage.getItem("gmAlso:" + gid) || "[]"); } catch (e) { v = []; } S.also[gid] = Array.isArray(v) ? v : []; }
  return S.also[gid];
}
const alsoFor = (gid, m) => alsoOf(gid).filter(x => x !== m && ((S.run[rkey(gid, 1)] || {}).helpers || []).some(p => p.ok && p.m === x));
function shareTicks(g, r, cur) {
  const others = (r.helpers || []).filter(p => !cur || p.m !== cur.m), on = alsoOf(g.id);
  if (!others.length || r.mode === "hand") return "";
  const box = others.map(p => p.ok ? `<label style="margin-right:14px"><input type="checkbox"${on.includes(p.m) ? " checked" : ""}${at("rshare", {g: g.id, m: p.m})}> ${esc(p.m)}</label>`
    : `<label class="mu" style="margin-right:14px;opacity:.6"><input type="checkbox" disabled> ${esc(p.m)} <span style="font-size:11px">(${esc(p.why.replace(/\.$/, ""))})</span></label>`).join("");
  return `<div class="mu" style="margin:8px 0 2px;font-size:12px">Also use these machines to finish sooner</div><div class="row" style="font-size:12px;flex-wrap:wrap">${box}</div>`;
}
function shareLines(c) {
  const s = (c && c.share) || {};
  if (Object.keys(s).length < 2) return "";
  return Object.entries(s).map(([m, x]) => `<div class="mu" style="font-size:12px">${x.error
    ? `<b>${esc(x.error)}</b> Its functions go to the other machines next time.`
    : `${esc(m)}: ${numFmt(x.recorded)} of ${numFmt(x.share)} done`}</div>`).join("");
}
Object.assign(A, {
  rshare: d => { const l = alsoOf(d.g), k = l.indexOf(d.m); if (k < 0) l.push(d.m); else l.splice(k, 1);
    try { localStorage.setItem("gmAlso:" + d.g, JSON.stringify(l)); } catch (e) { /* no storage: kept until the page reloads */ } },
});
