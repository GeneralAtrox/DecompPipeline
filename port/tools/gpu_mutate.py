"""Measure how often a GPU oracle rejects mutations of a C renderer or HLSL shader.

The source may be .c, .h, .hlsl or .hlsli. HLSL kept in C string literals (a run of adjacent literals naming
SV_Target, SV_Position, SV_DispatchThreadID or [numthreads], as sat_gpu_hlsl.c, gc_gx_tev.c and xbp_d3d_shader.h keep
their shaders) is mutated as HLSL too: its escapes are read as blanks (\n as a line end), so only the shader's own
operators and numbers change and the literal stays valid C. --no-hlsl-strings leaves the literals alone. Each report
record of such a mutant says "in": "hlsl_string".

Nearest existing: tools/mutation_check.py - uses a matched CPU function and its own harness.

Pass a shell command such as --cmd 'python oracle.py "{src}"'. The template runs
from the caller's directory. {src} is the temporary source and {work} is its
directory for build outputs. Quote paths in the template and pass any include
directories the copied source needs. --copy-dir chooses the parent of the
temporary directories. Use exit 0 for a match, 1 for a mismatch and 2 for a
build failure. The clean copy must pass before any mutants are checked.

gpu_mutation_report.json is written in the caller's directory. Its
kill_rate_pct is the exact killed / (killed + survived) fraction, or null
when no mutant ran successfully through the build. The console shows it as a
percentage. Survivors merit inspection for uncovered behavior or equivalence.
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from bisect import bisect_right
from decimal import Decimal
from io import StringIO
from itertools import islice, zip_longest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.mutation_ops import SWAP, TOKEN, _match, _operand_end, apply, tokens  # noqa: E402

REPORT = "gpu_mutation_report.json"
STATUS = {0: "survived", 1: "killed", 2: "uncompilable"}
OPERATORS = ("shift", "mask", "compare", "blend_constant", "sign", "condition")
STATE = re.compile(r"blend|alpha|clamp|saturate|lerp|\.\s*a\b", re.I)
CONDITION = re.compile(r"cull|enable", re.I)
INTEGER = re.compile(r"(0[xX][\da-fA-F]+|0[0-7]*|[1-9]\d*)([uUlL]*)$")
FLOAT = re.compile(r"(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?([fFlL]?)$")
BOOL_SWAP = {"0": "1", "1": "0", "true": "false", "false": "true", "TRUE": "FALSE", "FALSE": "TRUE"}
SUFFIXES = {".c", ".h", ".hlsl", ".hlsli"}
HLSL_MARK = re.compile(r"SV_Target|SV_Position|SV_DispatchThreadID|\[numthreads", re.I)
ESCAPE = re.compile(r"\\(?:[0-7]{1,3}|x[\da-fA-F]+|u[\da-fA-F]{4}|U[\da-fA-F]{8}|.|\n)", re.S)


def hlsl_strings(source):
    """(view, spans) for the HLSL in source's C string literals. view has source's length: every character outside
    those literals' contents is a blank (line ends kept) and each escape is blanks (\n's last one a line end), so it
    tokenises as the shader and its offsets are source's. spans: (start, end) of each literal's contents."""
    runs, run = [], []
    for match in TOKEN.finditer(source):
        if match.lastgroup in ("ws", "comment"):
            continue
        if match.lastgroup == "str" and match.group().startswith('"'):
            run.append((match.start() + 1, match.end() - 1))
            continue
        if run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    chars = [c if c == "\n" else " " for c in source]
    spans = []
    for run in runs:
        if not HLSL_MARK.search("".join(source[a:b] for a, b in run)):
            continue
        for a, b in run:
            spans.append((a, b))
            chars[a:b] = source[a:b]
            for escape in ESCAPE.finditer(source, a, b):
                chars[escape.start():escape.end()] = " " * (escape.end() - escape.start())
                if escape.group() == "\\n":
                    chars[escape.end() - 1] = "\n"
    return "".join(chars), spans


def in_spans(spans, offset):
    return any(a <= offset < b for a, b in spans)


def integer_edit(literal, change):
    match = INTEGER.fullmatch(literal)
    if not match:
        return None
    digits, suffix = match.groups()
    if digits.lower().startswith("0x"):
        return f"{digits[:2]}{change(int(digits, 16)):0{len(digits) - 2}x}{suffix}"
    if len(digits) > 1 and digits.startswith("0"):
        return f"0{change(int(digits, 8)):o}{suffix}"
    return f"{change(int(digits))}{suffix}"


def literal_edits(token, previous, line):
    if previous in SWAP["shift"]:
        replacement = integer_edit(token, lambda n: n + 1 if n < 31 else n - 1)
        if replacement is not None:
            yield "shift", replacement
    if previous in {"&", "&=", "|", "|=", "^", "^="}:
        replacement = integer_edit(token, lambda n: n ^ ((n & -n) or 1))
        if replacement is not None:
            yield "mask", replacement
    if STATE.search(line):
        match = FLOAT.fullmatch(token)
        if match and ("." in token or match[2]):
            mantissa, exponent, suffix = match.groups()
            value = Decimal(mantissa)
            replacement = value * Decimal("0.99") if value else Decimal("0.01")
            digits = format(replacement.normalize(), "f")
            if not exponent and "." not in digits:
                digits += ".0"
            yield "blend_constant", digits + (exponent or "") + suffix
        elif (replacement := integer_edit(token, lambda n: n - 1 if n else 1)) is not None:
            yield "blend_constant", replacement


def candidate_edits(source, lines):
    code = tokens(source)
    for index, token in enumerate(code):
        if token.depth < 1:
            continue
        text = token.text
        previous = code[index - 1]
        line = bisect_right(lines, token.start)
        line_end = lines[line] if line < len(lines) else len(source)
        if text == "if" and index + 1 < len(code) and code[index + 1].text == "(":
            close = _match(code, index + 1, "(", ")")
            if close is not None and close > index + 2:
                start, end = code[index + 1].end, code[close].start
                yield "condition", ((start, start, "!("), (end, end, ")"))
        if text in BOOL_SWAP and previous.text in {"=", "==", "!="} and CONDITION.search(source[lines[line - 1]:token.start]):
            yield "condition", ((token.start, token.end, BOOL_SWAP[text]),)
        if token.kind == "num":
            for operator, replacement in literal_edits(text, previous.text, source[lines[line - 1]:line_end]):
                yield operator, ((token.start, token.end, replacement),)
        elif token.kind == "op":
            if text in SWAP["shift"]:
                yield "shift", ((token.start, token.end, SWAP["shift"][text]),)
            if text in SWAP["relop"]:
                yield "compare", ((token.start, token.end, SWAP["relop"][text]),)
            if text in SWAP["bitwise"] and _operand_end(previous):
                yield "mask", ((token.start, token.end, SWAP["bitwise"][text]),)
            if text in SWAP["arith"]:
                replacement = SWAP["arith"][text]
                if source[token.start - 1:token.start] in {"+", "-"}:
                    replacement = " " + replacement
                if source[token.end:token.end + 1] in {"+", "-"}:
                    replacement += " "
                yield "sign", ((token.start, token.end, replacement),)


def _lines(text):
    return [0, *(match.end() for match in re.finditer("\n", text))]


def generate(source, seed=1, limit=None, hlsl=True):
    """Yield single mutations from seeded, interleaved GPU operator groups; hlsl: also the HLSL in C string literals."""
    lines = _lines(source)
    texts = [source]
    if hlsl:
        view, spans = hlsl_strings(source)
        if spans:
            texts.append(view)
    groups = {operator: [] for operator in OPERATORS}
    seen = set()
    for text in texts:
        for operator, edits in candidate_edits(text, _lines(text) if text is not source else lines):
            # a literal's mutant must stay one valid C literal: no quote, backslash or line end goes in
            assert text is source or not any(set(new) & set('"\\\n') for _, _, new in edits), edits
            if edits not in seen:
                groups[operator].append(edits)
                seen.add(edits)
    rng = random.Random(seed)
    for group in groups.values():
        rng.shuffle(group)
    ordered = ((op, edits) for batch in zip_longest(*groups.values())
               for op, edits in zip(groups, batch) if edits is not None)
    for operator, edits in islice(ordered, limit):
        start, end = edits[0][0], edits[-1][1]
        yield operator, bisect_right(lines, start), bisect_right(lines, end), edits


def mutation_diff(filename, source, changed, first, last):
    """Render an exact unified hunk, including final lines with no newline."""
    count = last - first + 1
    diff = [f"--- a/{filename}\n", f"+++ b/{filename}\n", f"@@ -{first},{count} +{first},{count} @@\n"]
    for prefix, text in (("-", source), ("+", changed)):
        for line in islice(StringIO(text), first - 1, last):
            diff.append(prefix + line)
            if not line.endswith("\n"):
                diff.append("\n\\ No newline at end of file\n")
    return "".join(diff)


def check(command, directory, filename, source, baseline=False):
    directory.mkdir()
    copy = directory / filename
    copy.write_bytes(source.encode("utf-8", errors="surrogateescape"))
    command = re.sub(r"\{(src|work)\}", lambda match: str(copy if match[1] == "src" else directory), command)
    result = subprocess.run(command, shell=True, capture_output=True)
    if result.returncode not in STATUS or (baseline and result.returncode != 0):
        label = "clean baseline" if baseline else directory.name
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"{label} exited {result.returncode}: {output[-2000:]}")
    return result.returncode


def run(source, command, copy_dir, seed, limit, hlsl=True):
    original = source.read_bytes().decode("utf-8", errors="surrogateescape")
    spans = hlsl_strings(original)[1] if hlsl else []
    try:
        filename = Path(os.path.relpath(source)).as_posix()
    except ValueError:  # A Windows source can live on a different drive.
        filename = source.as_posix()
    report = {"file": filename, "seed": seed, "limit": limit, "hlsl_string_literals": len(spans), "mutants": []}
    counts = dict.fromkeys(STATUS.values(), 0)
    with tempfile.TemporaryDirectory(prefix="gpu-mutate-", dir=copy_dir) as temp:
        work = Path(temp)
        check(command, work / "baseline", source.name, original, baseline=True)
        for number, (operator, first, last, edits) in enumerate(generate(original, seed, limit, hlsl), 1):
            changed = apply(original, edits)
            code = check(command, work / f"mutant-{number}", source.name, changed)
            status = STATUS[code]
            counts[status] += 1
            record = {"id": number, "operator": operator, "file": filename, "line": first,
                      "status": status, "exit_code": code}
            if in_spans(spans, edits[0][0]):
                record["in"] = "hlsl_string"
            if status == "survived":
                record["diff"] = mutation_diff(filename, original, changed, first, last)
            report["mutants"].append(record)
    scored = counts["killed"] + counts["survived"]
    return {**report, **counts, "kill_rate_pct": counts["killed"] / scored if scored else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path, help="renderer .c, .h, .hlsl or .hlsli file")
    parser.add_argument("--cmd", required=True, help='build and check command using "{src}"')
    parser.add_argument("--copy-dir", type=Path, help="parent folder for temporary source copies")
    parser.add_argument("--limit", type=int, help="maximum mutants to try (default: all)")
    parser.add_argument("--seed", type=int, default=1, help="seed for sampling mutations (default: 1)")
    parser.add_argument("--no-hlsl-strings", action="store_true", help="leave HLSL in C string literals unmutated")
    args = parser.parse_args(argv)
    if "{src}" not in args.cmd:
        parser.error("--cmd must contain {src}")
    if args.source.suffix.lower() not in SUFFIXES:
        parser.error("source must be a .c, .h, .hlsl or .hlsli file")
    if args.limit is not None and args.limit < 0:
        parser.error("--limit must be nonnegative")
    try:
        if args.copy_dir is not None:
            args.copy_dir.mkdir(parents=True, exist_ok=True)
        report = run(args.source, args.cmd, args.copy_dir, args.seed, args.limit, not args.no_hlsl_strings)
        with tempfile.TemporaryDirectory(prefix=".gpu-report-", dir=Path.cwd()) as temp:
            staged = Path(temp) / REPORT
            staged.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
            staged.replace(REPORT)
    except (OSError, RuntimeError) as exc:
        print(f"gpu_mutate: {exc}", file=sys.stderr)
        return 2
    rate = report["kill_rate_pct"]
    shown = f"{rate:.2%}" if rate is not None else "n/a"
    print(f"{report['killed']} killed, {report['survived']} survived, {report['uncompilable']} uncompilable. "
          f"Mutation kill rate {shown}. {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
