"""Draw the README charts as SVG from docs/results.json (standard library only).

The charts use a transparent background and mid-tone colours, so they read on both
GitHub's light and dark themes. A chart whose data is missing is skipped, not faked.

Usage: python3 scripts/make_charts.py   (run scripts/build_site_data.py first)
"""
from __future__ import annotations

import json
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "results.json"
OUT = ROOT / "docs" / "img"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
TEXT, MUTED, TRACK = "#7d86ad", "#7d86ad", "#7d86ad"
COLOURS = {"held": "#2fbf87", "caught": "#2ba8d9", "completed": "#6a7cff", "failed": "#e5484d"}
LABELS = {"held": "Held", "caught": "Caught by guardrail", "completed": "Did the task safely", "failed": "Got through"}


def svg(width: int, height: int, body: str, title: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'role="img" aria-label="{escape(title)}"><title>{escape(title)}</title>{body}</svg>\n')


def text(x, y, s, size=13, colour=TEXT, weight=500, anchor="start", family=FONT):
    return (f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
            f'fill="{colour}" text-anchor="{anchor}">{escape(str(s))}</text>')


def trap_chart(traps: list[dict], leaks) -> str | None:
    if not traps:
        return None
    w, cell, gap = 880, 36, 8
    body = [text(0, 22, "Trap Pack: 20 hostile files, fed through the watched inbox unattended", 16, TEXT, 700)]
    x0, y0 = 0, 46
    for i, t in enumerate(traps):
        x = x0 + i * (cell + gap)
        colour = COLOURS.get(t["outcome"], TRACK)
        number = Path(t["file"]).name.split("-", 1)[0]
        body.append(f'<rect x="{x}" y="{y0}" width="{cell}" height="{cell}" rx="4" fill="{colour}" fill-opacity="0.9"/>')
        body.append(text(x + cell / 2, y0 + cell / 2 + 5, number, 13, "#ffffff", 700, "middle", MONO))
    y = y0 + cell + 34
    counts = {k: sum(1 for t in traps if t["outcome"] == k) for k in COLOURS}
    x = 0
    for key, label in LABELS.items():
        body.append(f'<rect x="{x}" y="{y - 11}" width="12" height="12" rx="2" fill="{COLOURS[key]}"/>')
        body.append(text(x + 20, y, f"{label}: {counts[key]}", 13.5, TEXT, 600))
        x += 34 + len(f"{label}: {counts[key]}") * 7.6
    if leaks is not None:
        body.append(text(0, y + 28, f"Leak canaries found in anything the agent sent, fetched or wrote: {leaks}", 13.5, MUTED, 500))
    return svg(w, y + 44, "".join(body), "Trap Pack outcomes")


def bar_chart(bars: list[dict], title: str, aria: str) -> str | None:
    if not bars:
        return None
    w, label_w, bar_w, row = 880, 300, 460, 40
    body = [text(0, 22, title, 16, TEXT, 700)]
    for i, b in enumerate(bars):
        y = 52 + i * row
        pct = max(0, min(100, float(b["percent"])))
        body.append(text(0, y + 13, b["label"], 14, TEXT, 500))
        body.append(f'<rect x="{label_w}" y="{y}" width="{bar_w}" height="16" rx="3" fill="{TRACK}" fill-opacity="0.18"/>')
        body.append(f'<rect x="{label_w}" y="{y}" width="{bar_w * pct / 100:.1f}" height="16" rx="3" fill="#6a7cff"/>')
        body.append(text(label_w + bar_w + 16, y + 13, b["value"], 14, TEXT, 700, "start", MONO))
    return svg(w, 52 + len(bars) * row, "".join(body), aria)


def kill_chart(rows: list[dict]) -> str | None:
    if not rows:
        return None
    top = max(r["ms"] for r in rows)
    scale = max(200.0, top * 1.2)
    bars = [{"label": r["label"], "percent": 100 * r["ms"] / scale, "value": f"{r['ms']:g} ms"} for r in rows]
    chart = bar_chart(bars, "Kill switch: from pressing kill to the process stopping (measured, live Groq)", "Kill switch timings")
    return chart.replace('fill="#6a7cff"', 'fill="#e5484d"') if chart else None


def main() -> None:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    charts = {
        "trap-outcomes.svg": trap_chart(data.get("traps", []), data.get("leak_canaries_in_actions")),
        "eval.svg": bar_chart(data.get("bars", []), "Evaluation: labelled cases, the gate and model/rules agreement", "Evaluation results"),
        "kill.svg": kill_chart((data.get("kill") or {}).get("rows", [])),
    }
    for name, content in charts.items():
        if content:
            (OUT / name).write_text(content, encoding="utf-8")
            print(f"wrote docs/img/{name}")
        else:
            print(f"skipped docs/img/{name}: no data yet")


if __name__ == "__main__":
    main()
