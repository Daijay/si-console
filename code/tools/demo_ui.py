# Polished static calculator templates for the three demo orchestrators.
# The orchestrator picks the theme; this module turns it into a finished
# UI with a distinct visual focus per pane. No network, no dependencies.
"""Compile an orchestrator theme into a finished calculator UI."""

from __future__ import annotations

import html
import json
from pathlib import Path

PANES = {
    "pane-a": ("A", "SOFT / MINIMAL"),
    "pane-b": ("B", "PHOSPHOR / TERMINAL"),
    "pane-c": ("C", "KIOSK / HIGH CONTRAST"),
}


def _q(value) -> str:
    return json.dumps(str(value))


def compile_app(app_id: str, theme: dict, target: Path) -> None:
    badge, focus = PANES.get(app_id, (app_id.upper(), "DEMO"))
    name = html.escape(str(theme.get("name", "Calculator")))
    bg = _q(theme.get("background", "#f4f4f8"))
    fg = _q(theme.get("color", "#15151c"))
    accent = _q(theme.get("accent", "#5b6cff"))
    font = _q(theme.get("font", "system-ui, sans-serif"))
    radius = int(theme.get("radius", 18))
    scale = max(80, min(160, int(theme.get("scale", 105))))
    target.mkdir(parents=True, exist_ok=True)

    keys = []
    for k in "789/456*123-0.C=+":
        cls = "op" if k in "/*-+" else "eq" if k == "=" else "fn" if k == "C" else ""
        keys.append(f'<button class="{cls}" data-key="{k}">{k}</button>')
    key_html = "".join(keys)

    (target / "index.html").write_text(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{name} — Pane {badge}</title>"
        '<link rel="stylesheet" href="styles.css"></head>'
        f'<body data-pane="{badge}" data-theme="{name}">'
        '<div class="glow"></div><main class="frame">'
        '<header><span class="badge">PANEL ' + badge + '</span>'
        '<span class="focus">' + focus + '</span></header>'
        f'<h1>{name}</h1>'
        '<section class="display"><span id="expr">&nbsp;</span>'
        '<strong id="display">0</strong></section>'
        '<div class="keys">' + key_html + '</div>'
        '<p class="hint">Type or click. + − × ÷, = to solve, C to clear.</p>'
        '<div id="demo-usage"></div></main>'
        '<script src="app.js"></script></body></html>',
        encoding="utf-8", newline="\n",
    )
    (target / "styles.css").write_text(_css(app_id, bg, fg, accent, font, radius, scale), encoding="utf-8", newline="\n")
    (target / "app.js").write_text(_JS, encoding="utf-8", newline="\n")


def _css(app_id, bg, fg, accent, font, radius, scale):
    f = f"calc(1rem * {scale / 100})"
    if app_id == "pane-b":
        return f"""
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;background:#041208;color:{accent};
 font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
 display:grid;place-items:center;overflow:hidden}}
body::after{{content:"";position:fixed;inset:0;pointer-events:none;
 background:repeating-linear-gradient(to bottom,rgba(0,0,0,0) 0 3px,rgba(0,0,0,.22) 3px 5px);
 mix-blend-mode:multiply}}
.glow{{position:fixed;width:70vw;height:70vw;border-radius:50%;
 background:radial-gradient(circle,rgba(40,255,120,.12),transparent 65%);pointer-events:none}}
.frame{{width:min(94vw,{420*scale//100}px);padding:26px;border:2px solid {accent};
 border-radius:{radius}px;background:rgba(2,18,8,.92);
 box-shadow:0 0 0 8px #0a2412,0 0 60px rgba(40,255,120,.25),inset 0 0 40px rgba(40,255,120,.06)}}
header{{display:flex;justify-content:space-between;font-size:.7rem;letter-spacing:.22em;opacity:.75}}
.badge,.focus{{border:1px solid currentColor;padding:4px 8px}}
h1{{font-size:{f};text-transform:uppercase;letter-spacing:.12em;margin:18px 0;text-shadow:0 0 12px currentColor}}
.display{{background:#010a04;border:1px solid {accent};padding:18px;text-align:right;
 margin-bottom:16px;min-height:116px;display:flex;flex-direction:column;justify-content:flex-end}}
#expr{{font-size:.85rem;opacity:.7;min-height:1.2em}}
#display{{font-size:calc(2.9rem * {scale/100});font-weight:700;line-height:1;
 text-shadow:0 0 18px currentColor;overflow:hidden}}
.keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}}
button{{font:600 calc(1.25rem * {scale/100}) ui-monospace,monospace;
 height:calc(62px * {scale/100});color:{accent};background:#061a0c;
 border:1px solid {accent};border-radius:8px;cursor:pointer}}
button:hover{{background:#0d3318}}button:active{{background:{accent};color:#041208}}
button.op{{color:#c6ff4a;border-color:#c6ff4a}}button.eq{{background:{accent};color:#041208}}
button.fn{{color:#ff7676;border-color:#ff7676}}
.hint{{font-size:.72rem;opacity:.65;margin-top:14px;text-align:center}}
"""
    if app_id == "pane-c":
        return f"""
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;background:{bg};color:{fg};font-family:{font};
 display:grid;place-items:center;overflow:hidden}}
.glow{{position:fixed;inset:0;background:radial-gradient(circle at 20% 0%,{accent}22,transparent 55%);pointer-events:none}}
.frame{{width:min(96vw,{560*scale//100}px);padding:24px;background:{fg};color:{bg};
 border-radius:calc({radius}px + 6px);box-shadow:0 30px 80px #0008}}
header{{display:flex;justify-content:space-between;align-items:center;color:{bg}}}
.badge{{background:{accent};color:{fg};font-weight:800;padding:6px 12px;border-radius:99px}}
.focus{{font-size:.72rem;letter-spacing:.16em;opacity:.75}}
h1{{margin:14px 0;color:{bg};font-size:calc(1.6rem * {scale/100})}}
.display{{background:{bg};color:{fg};border-radius:{radius}px;padding:20px 24px;
 min-height:120px;text-align:right;display:flex;flex-direction:column;justify-content:flex-end}}
#expr{{opacity:.55;font-size:.95rem;min-height:1.2em}}
#display{{font-size:calc(3.4rem * {scale/100});font-weight:800;line-height:1;overflow:hidden}}
.keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-top:16px}}
button{{height:calc(78px * {scale/100});border:0;border-radius:{radius}px;
 background:{bg};color:{fg};font:800 calc(1.6rem * {scale/100}) {font};cursor:pointer;
 box-shadow:0 6px 0 #0004}}
button:active{{transform:translateY(4px);box-shadow:0 2px 0 #0004}}
button.op{{background:{accent};color:{fg}}}button.eq{{background:{accent};color:{fg};grid-column:span 2}}
button.fn{{background:#ff5a5f;color:#fff}}
.hint{{color:{bg};opacity:.7;font-size:.8rem;text-align:center;margin-top:14px}}
"""
    return f"""
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;background:{bg};color:{fg};font-family:{font};
 display:grid;place-items:center;overflow:hidden}}
.glow{{position:fixed;width:60vw;height:60vw;border-radius:50%;
 background:radial-gradient(circle,{accent}1a,transparent 65%);pointer-events:none}}
.frame{{width:min(92vw,{420*scale//100}px);padding:26px;background:#ffffffcc;
 backdrop-filter:blur(10px);border:1px solid #ffffff;border-radius:calc({radius}px + 10px);
 box-shadow:0 24px 70px #1b1b3a1f,inset 0 1px 0 #fff}}
header{{display:flex;justify-content:space-between;align-items:center;font-size:.72rem;
 letter-spacing:.14em;opacity:.65}}
.badge{{background:{accent};color:#fff;padding:5px 10px;border-radius:99px;letter-spacing:.1em}}
h1{{margin:16px 0;font-size:calc(1.35rem * {scale/100});font-weight:650}}
.display{{background:#ffffff;border:1px solid #0000000d;border-radius:{radius}px;
 padding:20px;text-align:right;min-height:112px;display:flex;flex-direction:column;
 justify-content:flex-end;box-shadow:inset 0 2px 12px #00000008}}
#expr{{color:{accent};font-size:.9rem;min-height:1.2em;opacity:.8}}
#display{{font-size:calc(2.8rem * {scale/100});font-weight:650;line-height:1;overflow:hidden}}
.keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:9px;margin-top:16px}}
button{{height:calc(60px * {scale/100});border:0;border-radius:{radius}px;
 background:#f1f1f6;color:{fg};font:600 calc(1.2rem * {scale/100}) {font};
 cursor:pointer;transition:transform .08s,background .15s}}
button:hover{{background:{accent};color:#fff}}button:active{{transform:scale(.95)}}
button.op{{background:{accent};color:#fff}}button.eq{{background:{accent};color:#fff}}
button.fn{{background:#ffe8e8;color:#c03636}}
.hint{{font-size:.76rem;opacity:.6;text-align:center;margin-top:14px}}
"""

_JS = """
const display = document.getElementById('display');
const expr = document.getElementById('expr');
let value = '', acc = null, op = null, fresh = true;
function show() { display.textContent = value || '0'; }
function calculate(a, b, operator) {
  if (operator === '+') return a + b;
  if (operator === '-') return a - b;
  if (operator === '*') return a * b;
  if (b === 0) return NaN;
  return a / b;
}
function press(k) {
  if (k >= '0' && k <= '9' || k === '.') {
    value = fresh ? k : value + k;
    if ((value.match(/\\./g) || []).length > 1) value = value.slice(0, -1);
    fresh = false;
  } else if (k === 'C') {
    value = ''; acc = null; op = null; fresh = true; expr.textContent = ' ';
  } else if (k === '=') {
    if (op !== null && acc !== null && value !== '') {
      const result = calculate(Number(acc), Number(value), op);
      expr.textContent = acc + ' ' + op + ' ' + value + ' =';
      value = Number.isFinite(result) ? String(result) : 'ERR';
      acc = null; op = null; fresh = true;
    }
  } else {
    if (op !== null && value !== '' && acc !== null) {
      const result = calculate(Number(acc), Number(value), op);
      value = Number.isFinite(result) ? String(result) : 'ERR';
    }
    acc = value; op = k; fresh = true;
    expr.textContent = acc + ' ' + op;
  }
  show();
}
document.querySelectorAll('[data-key]').forEach(function (b) {
  b.addEventListener('click', function () { press(b.dataset.key); });
});
window.addEventListener('keydown', function (e) {
  const map = {'Enter':'=', 'Escape':'C', 'x':'*', 'X':'*'};
  const k = map[e.key] || e.key;
  if (/^[0-9.+\\-*/=C]$/.test(k)) { e.preventDefault(); press(k); }
});
"""
