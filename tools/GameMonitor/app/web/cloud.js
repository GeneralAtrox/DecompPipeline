"use strict";
// Game Monitor: under a machine he added, on the Machines page: Start server / Stop server with its price and running cost (a rented AWS
// server with its AWS details filled in), and the machine's queue of games (Add to this server's queue, Start the queue). Data: /api/cloud
// (gm_cloud.py, gm_cloudcost.py, gm_srvqueue.py). A server starts only on his press of Start server or Start the queue.
// Nearest existing: hosts.js idleBox() (a rented machine's own setting under its card) - same place, another setting.

S.cbk = S.cbk || {}; S.cq = S.cq || {}; S.cset = S.cset || {}; S.ccr = S.ccr || {}; S.cqs = S.cqs || {};
const cloudOf = n => ((S.pg.cloud || {}).machines || {})[n];
const usd = x => x == null ? "" : "$" + Number(x).toFixed(2);
const mins = m => m < 60 ? m + " min" : Math.floor(m / 60) + " h " + (m % 60) + " min";
const hhmm = t => new Date(t * 1000).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});

function serverLine(c) {
  const k = c.cost || {};
  if (c.phase === "starting") return `<div class="note"><b>Starting.</b> It can take work in a few minutes. <span class="mu">It carries on if you close this page.</span></div>`;
  if (c.phase === "stopping") return `<div class="note"><b>Stopping.</b> It costs nothing once it is off.</div>`;
  if (c.phase === "on") return `<div class="okbar"><b>On</b> since ${hhmm(k.on_since || Date.now() / 1000)} (${mins(k.on_min || 0)})${k.on_cost != null ? ": about " + usd(k.on_cost) + " so far" : ""}.</div>`;
  if (c.phase === "off") return `<div class="note"><b>Off.</b> It costs nothing while it is off.</div>`;
  return `<div class="mu">Not started from here yet.</div>`;
}

function costLines(n, c) {
  const k = c.cost || {}, v = S.ccr[n] != null ? S.ccr[n] : (k.credit != null ? k.credit : "");
  const today = k.price ? `Today: ${mins(k.today_min || 0)} on, about ${usd(k.today_cost)}.` : "Type the price per hour under Server settings to see what it costs.";
  const left = k.left != null ? ` About ${usd(k.left)} left after the time it has been on since you typed it.` : "";
  return `<div class="mu">${esc(today)}${k.estimated ? " (it was also on outside this app, so this is an estimate)" : ""}</div>
    <div class="row" style="margin-top:4px">Credit left <input type="number" min="0" step="0.01" data-ccr="${esc(n)}" value="${esc(String(v))}" style="width:90px">
    <button class="b sm"${at("ccredit", {n})}>Save</button>${k.credit_at ? `<span class="mu">typed ${esc(fdate(k.credit_at))}.${esc(left)}</span>` : ""}</div>`;
}

function settingsForm(n, c) {
  const f = S.cset[n] || (S.cset[n] = {instance: c.instance || "", region: c.region || "", profile: c.profile || "", price: c.price != null ? String(c.price) : ""});
  const inp = (k, ph, w) => `<input data-cset="${esc(n)}|${k}" value="${esc(f[k])}" placeholder="${esc(ph)}" style="width:${w}px">`;
  return `<div style="margin-top:6px"><div>Server id ${inp("instance", "i-0abc12345def67890", 190)} Region ${inp("region", "eu-west-2", 100)}</div>
    <div style="margin-top:4px">Sign-in profile ${inp("profile", "leave empty for the default", 170)} Price per hour $ ${inp("price", "0.65", 60)}</div>
    <div class="mu">From the AWS console (EC2, Instances). The app keeps these words and numbers only; signing in stays yours (aws login in a terminal).</div>
    <div class="row" style="margin-top:4px"><button class="b sm"${at("csave", {n})}>Save</button></div></div>`;
}

function bucketForm(n, c) {
  const f = S.cbk[n] || (S.cbk[n] = {bucket: c.disc_bucket || "", prefix: c.disc_prefix || ""});
  const inp = (k, ph, w) => `<input data-cbk="${esc(n)}|${k}" value="${esc(f[k])}" placeholder="${esc(ph)}" style="width:${w}px">`;
  return `<div style="margin-top:8px"><b>Disc bucket</b> (optional)<div style="margin-top:4px">Bucket ${inp("bucket", "phangrade-discs-123456789012", 250)} Folder in it ${inp("prefix", "dreamcast", 110)}</div>
    <div class="mu">When it holds a game's disc, the server downloads it itself (much faster than sending it from this laptop); when it does not, the disc is sent from this laptop as before. No keys: the server uses its own AWS role. Leave the bucket empty to turn it off.</div>
    <div class="row" style="margin-top:4px"><button class="b sm"${at("cbsave", {n})}>Save</button></div></div>`;
}

function serverBox(x, h, c) {
  if (!c.has) return h.cloud ? `<h3>Start and stop it from here</h3><div class="mu">Fill in its AWS details and the app can start it when you press Start server, and stop it when its work is done.</div>${settingsForm(x.name, c)}` : "";
  const on = c.phase === "on" || c.phase === "starting";
  const btn = c.phase === "stopping" ? "" : on ? `<button class="b"${at("cstop", {n: x.name})}>Stop server</button>` : `<button class="b pri"${at("cstart", {n: x.name})}>${esc(c.start_label)}</button>`;
  return `<h3>Server</h3>${serverLine(c)}${c.error ? `<div class="warn">${esc(c.error)}</div>` : ""}
    ${c.key_changed ? `<div class="warn">The server answered with a different identity than before, so the app did not trust it. Only if you rebuilt the server:
      <button class="lk"${at("cforget", {n: x.name})}>Forget the server's old key</button></div>` : ""}
    ${c.dry ? `<div class="mu">Dry run: the buttons print the AWS command and send nothing.</div>` : ""}
    <div class="row" style="margin-top:6px">${btn}</div>${costLines(x.name, c)}
    ${det(`<div>Start server runs: <code>aws ec2 start-instances --instance-ids ${esc(c.instance)}${c.region ? " --region " + esc(c.region) : ""}${c.profile ? " --profile " + esc(c.profile) : ""}</code>,
      then reads its new address (describe-instances) and reaches it over ssh with that address and its own known-hosts file; your ssh settings are not changed.</div>
      <div>Stop server runs: <code>aws ec2 stop-instances --instance-ids ${esc(c.instance)}</code>.</div>${c.ip ? `<div>Address now: <code>${esc(c.ip)}</code></div>` : ""}
      <details><summary>Server settings</summary>${settingsForm(x.name, c)}${bucketForm(x.name, c)}</details>`)}
    ${c.disc_bucket ? `<div class="mu">Discs: fetched by the server from bucket ${esc(c.disc_bucket)}${c.disc_prefix ? "/" + esc(c.disc_prefix) : ""} when it has them, else sent from this laptop.</div>` : ""}`;
}

const QBADGE = {onboard: "ok", rawc: "ok", bring: "ok", done: "ok", failed: "bad", waiting: "nt"};

function shortEst(est) {
  if (!est) return "";
  const m = est.match(/In all about [^.]+\./);
  const label = m ? "Estimate: " + m[0] : /Time estimate:\s*none yet/i.test(est) ? "Estimate: measuring first pass..." : (est.length > 100 ? est.slice(0, 96) + "…" : est);
  return est.length > 100
    ? `<details style="margin:4px 0"><summary class="mu">${esc(label)}</summary><div class="mu" style="margin-top:4px;font-size:12px">${esc(est)}</div></details>`
    : `<div class="mu" style="font-size:12px">${esc(label)}</div>`;
}

function shortLine(line, items) {
  if (!line) return "";
  if (/^Working on /i.test(line) && line.length > 90) {
    const active = (items || []).filter(i => ["onboard", "rawc", "bring"].includes(i.state)).length;
    return active ? `Working on ${active} game${active === 1 ? "" : "s"}.` : line.slice(0, 86) + "…";
  }
  return line;
}

function queueBox(x, h, c) {
  const q = c.queue || {items: []}, inq = new Set(q.items.filter(i => i.state !== "done" && i.state !== "failed").map(i => i.gid));
  const games = ((S.pg.cloud || {}).games || []).filter(g => !inq.has(g.gid)), pick = S.cq[x.name] || (games[0] || {}).gid || "";
  const cov = i => i.state === "waiting"
    ? `<label class="mu" style="font-size:12px"><input type="checkbox" data-cqcov="${esc(x.name)}|${esc(i.gid)}"${i.coverage ? " checked" : ""}> Coverage only</label>`
    : i.coverage ? `<span class="tag">coverage</span>` : "";
  const row = i => `<div class="qrow"><div class="qrow-l"><b>${esc(i.name)}</b>
    <span class="badge ${QBADGE[i.state] || "nt"}">${esc(i.state)}</span>
    <span class="mu">${esc(i.line || i.say)}</span>${i.cost != null ? `<span class="mu">(${usd(i.cost)})</span>` : ""}</div>
    <div class="qrow-r">${cov(i)}${["waiting", "done", "failed"].includes(i.state) && !i.keep ? `<button class="lk"${at("cqrm", {n: x.name, g: i.gid})}>Remove</button>` : ""}</div></div>`;
  const todo = q.items.filter(i => i.state !== "done"), done = q.items.filter(i => i.state === "done");
  const hideStale = !q.on && q.left > 0 && /^Every game in the queue is finished/i.test(q.line || "");
  const statusBits = [hideStale ? "" : shortLine(q.line, q.items), q.scale].filter(Boolean);
  return `${statusBits.length ? `<div class="${q.on ? "note" : "mu"}" style="margin:4px 0">${statusBits.map(t => `<div>${esc(t)}</div>`).join("")}</div>` : ""}
    ${shortEst(q.estimate)}
    <div class="row" style="justify-content:space-between;margin:8px 0 4px">
      <div class="row"><b>Queue (${todo.length} left)</b>${done.length ? `<span class="mu" style="font-size:12px">· ${done.length} done</span>` : ""}${q.safety ? `<span class="mu" style="font-size:12px">· ${esc(q.safety)}</span>` : ""}</div>
      <div class="row">
        <select data-cq="${esc(x.name)}" style="max-width:220px;padding:3px 8px">${games.map(g => `<option value="${esc(g.gid)}"${g.gid === pick ? " selected" : ""}>${esc(g.name)} (${esc(g.console)})</option>`).join("")}</select>
        <button class="b sm"${games.length ? at("cqadd", {n: x.name}) : " disabled"}>+ Add game</button>
        ${typeof batchBox === "function" ? batchBox(x, q) : ""}
      </div>
    </div>
    ${todo.length ? `<div class="qlist">${todo.map(row).join("")}</div>` : `<div class="mu" style="margin:6px 0">${done.length ? "All queued games finished." : "Queue is empty. Add games above."}</div>`}
    ${done.length ? `<details style="margin-top:4px"><summary class="mu" style="cursor:pointer;font-size:12px">Completed (${done.length})</summary><div class="qlist">${done.map(row).join("")}</div></details>` : ""}`;
}

function queueSettings(n, q) {  // Games at the same time; results to the bucket (gm_srvresults.py)
  const f = S.cqs[n] || (S.cqs[n] = {at_once: q.typed ? String(q.typed) : "", results: !!q.results, tests: !!q.tests});
  return `<details style="margin-top:6px"><summary>Queue settings</summary><div class="row" style="margin-top:4px">Most games at the same time <input type="number" min="1" max="${q.at_once_max || 16}" data-cqs="${esc(n)}|at_once" value="${esc(f.at_once)}" placeholder="auto" style="width:60px"></div>
    <div class="mu">Leave it empty and the machine decides: it starts one more game at a time while it has spare cores and memory, and keeps a buffer free. A number is the most it may run at once; 1 runs one game after another.</div>
    ${q.bucket ? `<div style="margin-top:6px"><label><input type="checkbox" data-cqs="${esc(n)}|results"${f.results ? " checked" : ""}> Also put each game's results in the bucket</label>
      <label style="margin-left:12px"><input type="checkbox" data-cqs="${esc(n)}|tests"${f.tests ? " checked" : ""}${f.results ? "" : " disabled"}> with its prepared tests</label></div>
      <div class="mu">The server copies them to ${esc(q.bucket)}/results/ when a game finishes, so they are safe even if this laptop is off then. The server needs permission to write there; if it has none, the results come back to this laptop as usual and the game's line says so.</div>` : ""}
    <div class="row" style="margin-top:4px"><button class="b sm"${at("cqsave", {n})}>Save</button></div></details>`;
}

function cloudBox(x) {
  const h = typeof hostOf === "function" ? hostOf(x.name) : null, c = cloudOf(x.name);
  if (!x.added || !h || !c) return "";
  const s = h.status || {}, k = c.cost || {}, q = c.queue || {items: []};
  const on = c.phase === "on" || c.phase === "starting";
  const pill = c.phase === "on" ? `<span class="badge ok">ON · ${mins(k.on_min || 0)}${k.on_cost != null ? " · " + usd(k.on_cost) : ""}</span>`
    : c.phase === "starting" ? `<span class="badge warn">STARTING</span>`
    : c.phase === "stopping" ? `<span class="badge warn">STOPPING</span>`
    : `<span class="badge nt">OFF</span>`;
  const hw = [s.cores && s.cores + " cores", s.ram_gb && s.ram_gb + " GB RAM", s.free_gb != null && s.free_gb + " GB free"].filter(Boolean).join(" · ");
  const srvBtn = !c.has || c.phase === "stopping" ? ""
    : on ? `<button class="b"${at("cstop", {n: x.name})}>Stop server</button>`
    : `<button class="b"${at("cstart", {n: x.name})}>${esc(c.start_label || "Start server")}</button>`;
  const qBtn = q.on ? `<button class="b"${at("cqpause", {n: x.name})}>Pause queue</button>`
    : q.left ? `<button class="b pri"${at("cqstart", {n: x.name})}>Start queue</button>` : "";
  const chkWarn = h.checking ? `<div class="note">Checking ${esc(h.name)}...</div>`
    : s.state && s.state !== "ready" && s.state !== "off" ? `<div class="warn">${esc(s.plain || "")} <button class="b sm pri"${at(s.state === "setup" ? "hsetup" : "hcheck", {n: h.name})}>${s.state === "setup" ? "Set it up" : "Check machine"}</button></div>` : "";
  const sb = typeof sbBox === "function" ? sbBox(x) : "";
  return `<div class="srv-head">
      <div class="srv-title"><h2>${esc(x.name)}</h2>${pill}${hw ? `<span class="mu">${esc(hw)}</span>` : ""}</div>
      <div class="row">${srvBtn}${qBtn}</div>
    </div>
    ${c.error ? `<div class="warn">${esc(c.error)}</div>` : ""}${chkWarn}
    ${c.key_changed ? `<div class="warn">Host key changed. <button class="lk"${at("cforget", {n: x.name})}>Forget old key</button></div>` : ""}
    ${queueBox(x, h, c)}
    <div class="sec-bar">
      ${sb ? `<details><summary>Batch checklist</summary>${sb}</details>` : ""}
      <details><summary>Settings, cost &amp; disk</summary>
        ${costLines(x.name, c)}${queueSettings(x.name, q)}${hostBox(x)}${spaceBox(x)}
        <details><summary>AWS &amp; S3 bucket</summary>${settingsForm(x.name, c)}${bucketForm(x.name, c)}</details>
      </details>
    </div>`;
}

const cloudLoad = async () => { try { S.pg.cloud = await api("/api/cloud"); } catch (e) { /* the page keeps what it has */ } };
const loadPage2 = loadPage;
loadPage = async function () { if (S.view === "mach") await cloudLoad(); return loadPage2(); };
setInterval(async () => {  // while a server starts or stops, or a queue runs, the card follows it
  const ms = Object.values((S.pg.cloud || {}).machines || {});
  if (S.view !== "mach" || S.dlg || !ms.some(c => c.phase === "starting" || c.phase === "stopping" || (c.queue && c.queue.on))) return;
  await cloudLoad(); draw();
}, 3000);
document.addEventListener("input", e => { const d = e.target.dataset || {};
  if (d.cset) { const [n, k] = d.cset.split("|"); (S.cset[n] = S.cset[n] || {})[k] = e.target.value; }
  if (d.cbk) { const [n, k] = d.cbk.split("|"); (S.cbk[n] = S.cbk[n] || {})[k] = e.target.value; }
  if (d.ccr) S.ccr[d.ccr] = e.target.value; });
document.addEventListener("change", e => { const d = e.target.dataset || {};
  if (d.cq) S.cq[d.cq] = e.target.value;
  if (d.cqs) { const [n, k] = d.cqs.split("|"), f = S.cqs[n] || (S.cqs[n] = {}); f[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value; if (k === "results") draw(); }
  if (d.cqcov) { const [n, g] = d.cqcov.split("|"); cpost("/api/srvq/coverage", {name: n, gid: g, on: e.target.checked}).then(draw); } });
const cpost = async (u, d) => { try { const r = await api(u, d); S.pg.cloud = r; if (r.said) say(r.said); } catch (e) { say(String(e.message || e)); } };

Object.assign(A, {
  cstart: d => cpost("/api/cloud/start", {name: d.n, pressed: 1}),
  cstop: d => cpost("/api/cloud/stop", {name: d.n}),
  cforget: d => cpost("/api/cloud/forgetkey", {name: d.n}),
  csave: async d => { const f = S.cset[d.n] || {}; await cpost("/api/cloud/settings", {name: d.n, instance: f.instance, region: f.region, profile: f.profile, price: f.price}); delete S.cset[d.n]; },
  cbsave: async d => { const f = S.cbk[d.n] || {}; await cpost("/api/cloud/bucket", {name: d.n, bucket: f.bucket, prefix: f.prefix}); delete S.cbk[d.n]; },
  ccredit: async d => { await cpost("/api/cloud/credit", {name: d.n, credit: S.ccr[d.n]}); delete S.ccr[d.n]; },
  cqadd: d => { const g = S.cq[d.n] || ((S.pg.cloud.games || []).find(x => !(cloudOf(d.n).queue.items || []).some(i => i.gid === x.gid && !["done", "failed"].includes(i.state))) || {}).gid;
    return cpost("/api/srvq/add", {name: d.n, gid: g}); },
  cqrm: d => cpost("/api/srvq/remove", {name: d.n, gid: d.g}),
  cqstart: async d => { await cpost("/api/srvq/start", {name: d.n, pressed: 1}); if (typeof sbLoad === "function") { await sbLoad(); draw(); } },
  cqpause: d => cpost("/api/srvq/pause", {name: d.n}),
  cqsave: async d => { const f = S.cqs[d.n] || {}; await cpost("/api/srvq/settings", {name: d.n, at_once: f.at_once, results: !!f.results, tests: !!f.tests}); delete S.cqs[d.n]; },
});
