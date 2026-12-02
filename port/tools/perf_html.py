"""The late-frames report's verdict line and its frame-time chart (moved out of perf_late.py, unchanged, to keep it under the file-size cap).

Nearest existing: perf_late.py - these two functions lived there and are imported back into it by name.
"""
import html

import perf_report as pr


def verdict(st):
    """Against the bar (60 fps since 2026-11-24: make p99 16.67 ms, 1 missed slot of 60 per 1,000), then the 144 aim."""
    p99, n = st["make_ms"]["p99"], st["frames"]
    ok = p99 <= pr.BAR_60_US / 1000 + 1e-9 and st.get("late60", 0) * 1000 <= n
    aim = p99 <= pr.BAR_US / 1000 + 1e-9 and st["late"] * 1000 <= n
    return (f"{'pass' if ok else 'fail'} at 60 fps: make p99 {p99:.2f} ms (bar 16.67), late {st.get('late60', 0)} of {n} shown in "
            f"slots of 60 (bar 1 per 1000); 144 aim {'met' if aim else 'not met'} (6.67 ms; late {st['late']} in slots of 144, "
            f"{st['late_per_1000']:.2f} per 1000), worst make {st['make_ms']['worst']:.2f} ms")


def render_html(rep):
    a = rep["analysis"]
    fr = rep["frames"]
    n, top = max(1, len(fr)), 40.0
    colours = {}
    pal = ["#d1495b", "#edae49", "#00798c", "#30638e", "#8d5a97", "#6a994e", "#bc6c25", "#495057"]
    for i, g in enumerate(a["groups"][:8]):
        colours[(g["cause"], g["function"])] = pal[i]
    late = {e["t_us"]: e for e in a["events"] if e["kind"] != "long tick"}
    w, h = 1200, 360
    pts = " ".join(f"{i * w / n:.1f},{h - min(f['gap_us'] / 1000, top) * h / top:.1f}" for i, f in enumerate(fr))
    mk = " ".join(f"{i * w / n:.1f},{h - min(f['make_us'] / 1000, top) * h / top:.1f}" for i, f in enumerate(fr))
    dots = "".join(f'<circle cx="{i * w / n:.1f}" cy="{h - min(f["gap_us"] / 1000, top) * h / top:.1f}" r="3.5" fill="'
                   f'{colours.get((late[f["t_us"]]["cause"], late[f["t_us"]]["function"]), "#888")}"><title>vb {f["vblank"]}: '
                   f'{html.escape(late[f["t_us"]]["cause"])} {html.escape(late[f["t_us"]]["function"])}</title></circle>'
                   for i, f in enumerate(fr) if f["t_us"] in late)
    y = lambda ms: h - ms * h / top  # noqa: E731
    legend = "".join(f'<li><span style="background:{colours.get((g["cause"], g["function"]), "#888")}"></span>{html.escape(g["cause"])} '
                     f'{html.escape(g["function"] or "")}: {g["late_frames"]} late, {g["over_bar"]} over the bar, {g["long_ticks"]} long ticks</li>'
                     for g in a["groups"][:8])
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Late frames</title>
<style>:root{{--bg:#fff;--fg:#222;--grid:#ccc}}@media (prefers-color-scheme:dark){{:root{{--bg:#16181c;--fg:#ddd;--grid:#444}}}}
body{{background:var(--bg);color:var(--fg);font:14px system-ui;margin:16px}}svg{{width:100%;height:auto}}
li span{{display:inline-block;width:10px;height:10px;margin-right:6px}}</style></head><body>
<h3>{html.escape(rep['meta']['name'])}: {html.escape(verdict(a['stats']))}</h3>
<svg viewBox="0 0 {w} {h}"><line x1="0" x2="{w}" y1="{y(6.94):.1f}" y2="{y(6.94):.1f}" stroke="var(--grid)"/>
<line x1="0" x2="{w}" y1="{y(6.67):.1f}" y2="{y(6.67):.1f}" stroke="var(--grid)" stroke-dasharray="4"/>
<polyline points="{mk}" fill="none" stroke="#00798c" stroke-width="1" opacity="0.6"/>
<polyline points="{pts}" fill="none" stroke="var(--fg)" stroke-width="1"/>{dots}</svg>
<p>Gap before each shown frame (line, ms, cut at {top:.0f}) and its make time (blue); grid lines 6.94 ms (one 144 slot) and 6.67 ms (the 144 aim; the 60 fps bar is 16.67 ms)
(the make bar, dashed). Dots: late frames, coloured by cause.</p><ul>{legend}</ul></body></html>"""
