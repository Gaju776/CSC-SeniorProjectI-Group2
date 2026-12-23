"""Writes the demo results as one self-contained HTML page (no internet needed).

Used by:  python demo.py --report
"""
import html
import time

STEP_PART = {1: "enroll", 2: "command", 3: "telemetry", 4: "attack", 5: "restart", 6: "restart", 7: "radio"}

CSS = """
*{box-sizing:border-box}
body{margin:0;font-family:"Segoe UI",system-ui,-apple-system,Arial,sans-serif;background:#F4F6FA;color:#14213D;font-size:16px;line-height:1.45}
header{background:#14213D;color:#F7F8FA;padding:28px 48px}
header h1{margin:0 0 4px;font-size:28px}
header p{margin:0;color:#B9C7E6}
.score{display:inline-block;margin-top:14px;padding:6px 14px;border-radius:999px;font-weight:700;font-size:15px}
.score.ok{background:#1E8A5A;color:#fff}.score.bad{background:#C2581A;color:#fff}
main{max-width:1120px;margin:0 auto;padding:28px 32px 48px}
h2{font-size:20px;margin:28px 0 12px}
.panel{background:#fff;border:1px solid #D5DBE5;border-radius:12px;padding:20px 24px;margin-bottom:16px}
.flow svg{width:100%;height:auto;display:block}
.legend{font-size:13px;color:#4A5568;margin-top:8px}
.step{display:grid;grid-template-columns:64px 1fr;gap:0 18px}
.num{width:48px;height:48px;border-radius:50%;background:#14213D;color:#fff;font-weight:700;font-size:20px;display:flex;align-items:center;justify-content:center}
.step h3{margin:4px 0 10px;font-size:19px}
.rows{display:grid;grid-template-columns:90px 1fr;gap:4px 12px;font-size:15px}
.lbl{font-weight:700;font-size:12px;letter-spacing:.05em;color:#2F6FDE;padding-top:2px}
pre{background:#14213D;color:#E6EEFC;border-radius:8px;padding:10px 14px;font-size:13px;overflow-x:auto;margin:12px 0 0;white-space:pre-wrap}
.check{margin-top:12px;border-radius:8px;padding:10px 14px;display:grid;grid-template-columns:90px 1fr;gap:4px 12px;font-size:15px}
.check.ok{background:#E6F4EC;border:1px solid #1E8A5A}.check.bad{background:#FBEDE4;border:1px solid #C2581A}
.verdict{grid-column:1/3;font-weight:700}
.check.ok .verdict{color:#1E8A5A}.check.bad .verdict{color:#C2581A}
.bars{margin-top:34px}
.bar{display:grid;grid-template-columns:240px 1fr 64px;align-items:center;gap:12px;margin:10px 0;font-size:15px}
.track{position:relative;height:22px;background:#EEF1F6;border-radius:4px}
.fill{height:22px;border-radius:0 4px 4px 0}
.target{position:absolute;top:-6px;bottom:-6px;width:2px;background:#14213D}
.target span{position:absolute;top:-20px;left:-34px;font-size:12px;white-space:nowrap;color:#14213D}
.val{font-weight:700;text-align:right}
footer{color:#4A5568;font-size:14px}
"""


def flow_svg():
    """GCS -> GCS proxy -> radio link -> drone proxy -> autopilot (Figure 7 of DESIGN.md)."""
    boxes = [("Ground station", "stand-in", False), ("GCS proxy", "encrypts, adds counter", True),
             ("Radio link", "emulated; attacker listens", None), ("Drone proxy", "checks, decrypts", True),
             ("Autopilot", "stand-in", False)]
    w, h, gap, y = 170, 84, 52, 30
    parts = []
    for i, (name, sub, built) in enumerate(boxes):
        x = 10 + i * (w + gap)
        fill, stroke, text = (("#2F6FDE", "#2F6FDE", "#fff") if built else
                              ("#FFF4EC", "#C2581A", "#14213D") if built is None else ("#fff", "#14213D", "#14213D"))
        parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
                     f'<text x="{x + w / 2}" y="{y + 36}" text-anchor="middle" font-size="16" font-weight="700" fill="{text}">{name}</text>'
                     f'<text x="{x + w / 2}" y="{y + 60}" text-anchor="middle" font-size="12.5" fill="{text}">{sub}</text>')
        if i < len(boxes) - 1:
            ax = x + w + 6
            plain = i in (0, 3)
            col = "#14213D" if plain else "#2F6FDE"
            parts.append(f'<line x1="{ax}" y1="{y + h / 2}" x2="{ax + gap - 14}" y2="{y + h / 2}" stroke="{col}" stroke-width="2.5" marker-end="url(#a{"p" if plain else "b"})"/>'
                         f'<text x="{ax + (gap - 12) / 2}" y="{y + h / 2 - 14}" text-anchor="middle" font-size="12" font-weight="700" fill="{col}">{"45 B" if plain else "65 B"}</text>')
    total = 10 + 5 * w + 4 * gap + 10
    return (f'<svg viewBox="0 0 {total} 150" role="img" aria-label="Path of one command from the ground station to the autopilot">'
            '<defs><marker id="ap" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#14213D"/></marker>'
            '<marker id="ab" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#2F6FDE"/></marker></defs>'
            + "".join(parts) +
            '<text x="10" y="140" font-size="12.5" fill="#4A5568">Plain MAVLink only travels between each proxy and its own side. '
            'Only protected frames cross the radio. The acknowledgment and telemetry come back the same way.</text></svg>')


def bars(rows):
    out = ['<div class="bars">']
    for i, (name, pct) in enumerate(rows):
        label = '<span>target 80%</span>' if i == 0 else ''
        col = "#8A94A6" if "baseline" in name else "#C2581A" if pct >= 80 else "#1E8A5A"
        out.append(f'<div class="bar"><div>{html.escape(name)}</div><div class="track">'
                   f'<div class="fill" style="width:{min(pct, 100)}%;background:{col}"></div>'
                   f'<div class="target" style="left:80%">{label}</div></div>'
                   f'<div class="val">{pct:.1f}%</div></div>')
    out.append('</div>')
    return "".join(out)


def write_report(report, cfg, path):
    checks = [ch for st in report for ch in st["checks"]]
    passed = sum(ch["ok"] for ch in checks)
    e = html.escape
    body = [f'<header><h1>Secure drone-to-ground communication: finals demo</h1>'
            f'<p>Run on {time.strftime("%B %d, %Y at %H:%M")} with {e(cfg["command"]["name"])} to drone '
            f'{cfg["command"]["target_drone"]} as the input. Every part runs on one computer.</p>'
            f'<div class="score {"ok" if passed == len(checks) else "bad"}">{passed} of {len(checks)} checks match the design</div></header><main>',
            '<h2>The core workflow</h2><div class="panel flow">', flow_svg(),
            '<div class="legend">Blue: built (the two proxies). White: stand-ins for the GCS software and autopilot. '
            'Orange: the emulated radio, where the attacker records and resends frames.</div></div>',
            '<h2>Steps: input, action, expected and observed</h2>']
    for st in report:
        rows = "".join(f'<div class="lbl">{e(l)}</div><div>{e(t)}</div>' for l, t in st["rows"])
        det = f'<pre>{e(chr(10).join(st["details"]))}</pre>' if st["details"] and "bars" not in st else ""
        chk = "".join(
            f'<div class="check {"ok" if ch["ok"] else "bad"}"><div class="lbl">EXPECTED</div><div>{e(ch["expected"])}</div>'
            f'<div class="lbl">OBSERVED</div><div>{e(str(ch["observed"]))}</div>'
            f'<div class="verdict">{"&#10003; Matches the design" if ch["ok"] else "&#10007; Different from the design"}</div></div>'
            for ch in st["checks"])
        extra = bars(st["bars"]) if "bars" in st else ""
        if "bars" in st:
            extra += f'<p class="legend"><b>Semester II preview (milestone M2):</b> {e(cfg["semester2_plan"]["note"])} Assumed rates, not yet ArduPilot\'s.</p>'
        body.append(f'<div class="panel step"><div class="num">{st["n"]}</div><div><h3>{e(st["title"])}</h3>'
                    f'<div class="rows">{rows}</div>{det}{extra}{chk}</div></div>')
    body.append('<footer><p><b>Limits.</b> One computer; the ground station software and the autopilot are stand-ins; '
                'the radio is emulated (bandwidth only, no interference). This is not a test on a real drone.</p></footer></main>')
    page = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Finals demo results</title><style>{CSS}</style></head><body>{"".join(body)}</body></html>')
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    return path
