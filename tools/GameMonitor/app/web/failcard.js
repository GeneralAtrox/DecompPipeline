"use strict";
// Game Monitor: what a failed Onboard shows. One plain sentence from the tool's own verdict (which stage, what was done before it, whether a retry can help),
// then Try again and Get an agent to fix it, the one that can help first. Everything comes from the verdict fields (status, message, missing, supply), not from a game.
// Nearest existing: run.js lastResult / failBox (the pattern for every other step).

const FAIL_DONE = {disc: "the disc was read", extract: "the game's files were pulled out", census: "every function was listed", symbols: "the game's names were found",
  window: "the empty game window was made"};
const FAIL_DOING = {project: "setting up the game folder", machine: "checking this machine's build settings", disc: "reading the disc", extract: "pulling out the game's files",
  census: "checking the game's code", symbols: "finding the game's names", window: "making the empty game window"};
const FAIL_TIME = /time ?out|timed out|time limit|out of memory|memory error|killed|terminated|unreachable|connection|no space left|in use by|being used/i;
const vlist = x => [].concat(x || []).filter(Boolean).join("; ");

// bad: the first stage with a verdict of error or partial; sts: the six verdicts, then the window's when it has one; r: the run. Returns {sent, retry, note}: retry is true when trying again can help.
function onboardFail(r, sts, bad, g) {
  if (!bad) return null;
  const before = sts.slice(0, sts.indexOf(bad)).filter(x => x.status === "ok" && FAIL_DONE[x.stage]).map(x => FAIL_DONE[x.stage]);
  const lead = before.length ? before.join(" and ").replace(/^./, c => c.toUpperCase()) + ", but it " : "It ";
  const retry = bad.status === "partial" || r.state === "timeout" || FAIL_TIME.test(bad.message || "");
  const doing = FAIL_DOING[bad.stage] || "its " + bad.stage + " stage";
  const sent = lead + "stopped while " + doing + ". " + (retry ? "It ran out of time or the machine stopped it, so trying again usually works."
    : "The check did not pass. This needs a fix in the tools, and trying again will give the same result.");
  const note = "Onboarding of " + g.name + " failed at the " + bad.stage + " stage (" + doing + "). The tool said: " + (bad.message || "(no message)")
    + (vlist(bad.missing) ? " | Missing: " + vlist(bad.missing) : "") + (bad.supply ? " | Supply: " + bad.supply : "") + " | The verdict: <game folder>\\.work\\onboard\\" + bad.stage + ".json | The run's log: " + r.log;
  return {sent, retry, note};
}
