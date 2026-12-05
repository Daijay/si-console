# Compact static calculator templates for the three demo orchestrators.
# The orchestrator picks the theme name and accent; this module compiles
# it into a polished app sized to fit the 640x380 live preview.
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
    accent = _q(theme.get("accent", "#5b6cff"))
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
        '<link rel="stylesheet" href="styles.css"><style>#demo-usage{font:8px ui-monospace,monospace;opacity:.6;margin-top:3px;line-height:1.2}</style></head>'
        f'<body data-pane="{badge}" data-theme="{name}">'
        '<main class="frame"><header><span class="badge">PANEL ' + badge + '</span>'
        '<span class="focus">' + focus + '</span></header>'
        f'<h1>{name}</h1>'
        '<section class="display"><span id="expr">&nbsp;</span>'
        '<strong id="display">0</strong></section>'
        '<div class="keys">' + key_html + '</div>'
        '<p class="hint">Press digits, choose an operator, then =. C clears.</p>'
        '<div id="demo-usage"></div></main>'
        '<script src="app.js"></script></body></html>',
        encoding="utf-8", newline="\n",
    )
    (target / "styles.css").write_text(_css(app_id, accent), encoding="utf-8", newline="\n")
    (target / "app.js").write_text(_JS, encoding="utf-8", newline="\n")


def _css(app_id: str, accent: str) -> str:
    if app_id == "pane-b":
        return f"""
:root{{--accent:{accent};--green:#46ff8a;--amber:#e6ff6a;--red:#ff6b6b}}
*{{box-sizing:border-box}}
body{{margin:0;height:100vh;display:grid;place-items:center;overflow:hidden;
 background:radial-gradient(circle at 50% 30%,#0b2a16,#020805 70%);color:var(--green);
 font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}}
body::after{{content:"";position:fixed;inset:0;pointer-events:none;
 background:repeating-linear-gradient(to bottom,transparent 0 3px,rgba(0,0,0,.25) 3px 5px)}}
.frame{{width:420px;max-width:96vw;padding:14px 16px;border:1px solid var(--green);
 border-radius:12px;background:rgba(2,20,9,.92);box-shadow:0 0 0 5px #071a0d,0 0 40px rgba(70,255,138,.2)}}
header{{display:flex;justify-content:space-between;font-size:9px;letter-spacing:.2em;opacity:.75}}
.badge,.focus{{border:1px solid currentColor;padding:3px 7px}}
h1{{font-size:15px;text-transform:uppercase;letter-spacing:.14em;margin:6px 0;text-shadow:0 0 10px currentColor}}
.display{{background:#010a04;border:1px solid var(--green);border-radius:6px;padding:10px 14px;
 height:66px;text-align:right;display:flex;flex-direction:column;justify-content:flex-end}}
#expr{{font-size:11px;opacity:.7;min-height:14px}}
#display{{font-size:44px;font-weight:700;line-height:1;text-shadow:0 0 16px currentColor}}
.keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px}}
button{{height:38px;border:1px solid currentColor;border-radius:6px;background:#062012;
 color:var(--green);font:600 19px ui-monospace,monospace;cursor:pointer}}
button:hover{{background:#0d3a1c}}button:active{{background:var(--green);color:#021006}}
button.op{{color:var(--amber);border-color:var(--amber)}}
button.eq{{background:var(--green);color:#021006}}
button.fn{{color:var(--red);border-color:var(--red)}}
.hint{{font-size:10px;opacity:.65;margin:5px 0 0;text-align:center}}
"""
    if app_id == "pane-c":
        return f"""
:root{{--accent:{accent}}}
*{{box-sizing:border-box}}
body{{margin:0;height:100vh;display:grid;place-items:center;overflow:hidden;
 background:radial-gradient(circle at 20% 0%,#1d3557,#070c14 70%);color:#f4f6f8;
 font-family:Inter,system-ui,-apple-system,Segoe UI,sans-serif}}
.frame{{width:440px;max-width:96vw;padding:14px 16px;border-radius:18px;
 background:linear-gradient(160deg,#16243a,#0d1524);box-shadow:0 24px 60px rgba(0,0,0,.55),inset 0 1px 0 #ffffff14}}
header{{display:flex;justify-content:space-between;align-items:center}}
.badge{{background:var(--accent);color:#07101c;font-weight:800;font-size:10px;padding:4px 10px;border-radius:99px}}
.focus{{font-size:9px;letter-spacing:.16em;opacity:.7}}
h1{{font-size:18px;margin:6px 0;letter-spacing:-.01em}}
.display{{background:#050b14;border:1px solid #ffffff12;border-radius:12px;padding:10px 16px;
 height:66px;text-align:right;display:flex;flex-direction:column;justify-content:flex-end}}
#expr{{font-size:11px;opacity:.55;min-height:14px;color:var(--accent)}}
#display{{font-size:42px;font-weight:800;line-height:1}}
.keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px}}
button{{height:38px;border:0;border-radius:11px;background:#f4f6f8;color:#0b1220;
 font:800 19px Inter,system-ui,sans-serif;cursor:pointer;box-shadow:0 4px 0 #0005}}
button:active{{transform:translateY(3px);box-shadow:0 1px 0 #0005}}
button.op{{background:var(--accent);color:#07101c}}
button.eq{{background:var(--accent);color:#07101c}}
button.fn{{background:#ff5a5f;color:#fff}}
.hint{{font-size:10px;opacity:.6;margin:5px 0 0;text-align:center}}
"""
    return f"""
:root{{--accent:{accent}}}
*{{box-sizing:border-box}}
body{{margin:0;height:100vh;display:grid;place-items:center;overflow:hidden;
 background:linear-gradient(135deg,#eef1f8,#dfe5f1);color:#141725;
 font-family:Inter,system-ui,-apple-system,Segoe UI,sans-serif}}
.frame{{width:420px;max-width:96vw;padding:16px;border-radius:20px;
 background:#ffffffdd;box-shadow:0 20px 50px rgba(30,40,80,.18),inset 0 1px 0 #fff}}
header{{display:flex;justify-content:space-between;align-items:center}}
.badge{{background:var(--accent);color:#fff;font-size:10px;font-weight:700;padding:4px 9px;border-radius:99px}}
.focus{{font-size:9px;letter-spacing:.18em;opacity:.55}}
h1{{font-size:17px;margin:6px 0;letter-spacing:-.01em}}
.display{{background:#f6f7fb;border:1px solid #0000000d;border-radius:13px;padding:10px 16px;
 height:66px;text-align:right;display:flex;flex-direction:column;justify-content:flex-end}}
#expr{{font-size:11px;color:var(--accent);min-height:14px}}
#display{{font-size:42px;font-weight:650;line-height:1}}
.keys{{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:10px}}
button{{height:38px;border:0;border-radius:11px;background:#f1f2f7;color:#141725;
 font:600 19px Inter,system-ui,sans-serif;cursor:pointer}}
button:hover{{background:var(--accent);color:#fff}}button:active{{transform:scale(.96)}}
button.op{{background:var(--accent);color:#fff}}
button.eq{{background:var(--accent);color:#fff}}
button.fn{{background:#ffe6e8;color:#b4232b}}
.hint{{font-size:10px;opacity:.55;margin:5px 0 0;text-align:center}}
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
