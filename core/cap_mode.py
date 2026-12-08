"""Cap mode on the checker's side (SH-4: TcCap.java, runtime/tc_cap.h): a function no vector of which ends is compared
when a fixed number of its calls have been made, instead of at its return. expected.txt marks such a vector
`HALT CAP n`; its harness's oracle_summary.json has "cap_vectors".

The comparison at the cap is exact (the calls so far, the memory written so far, the compared state, as at any halt),
but it is not the whole function: what the code does after the cap is untested. So the verdict of a harness with
capped vectors is PASS_AT_CAP, never "PASS": such a function is not matched, counts nowhere as verified, and a
worker leaves it skipped with that detail rather than send an agent after it.

Nearest existing: core/proof.py (a match that is not verified: matched_low_coverage) - that grades a full PASS by
its coverage; this is another verdict, given before anything is recorded as matched.
"""

PASS_AT_CAP = "PASS at cap"


def verdict(result, summary):
    """The verdict of a check that failed nothing: "PASS", or PASS_AT_CAP when the harness has capped vectors (then
    result["cap"] says how many, and at how many calls)."""
    if not summary.get("cap_vectors"):
        return "PASS"
    result["cap"] = {"vectors": summary["cap_vectors"], "calls": summary.get("cap_calls")}
    return PASS_AT_CAP


def halt_diff(exp, act):
    """compare.compare_halt's answer when either side ended at a cap: none when both did. The runner ends a capped
    run itself (line c), so the C never asks for it; a difference means the C left before making that many calls."""
    if exp == act:
        return []
    if exp == "cap":
        return ["the original is still running here: this vector is compared when its last listed call has been made, "
                "and your code " + ("halted" if act else "returned") + " before making that many calls"]
    return ["the runner ended this vector at a call cap the original's run does not have"]


def skip_detail(att):
    """The ledger detail of a function whose translated C passes at the cap (core/job)."""
    return (f"{PASS_AT_CAP}: translated by {att['translator']} {att['translator_rev']}; its vectors are compared at a "
            f"call count (TcCap), so it is not matched")
