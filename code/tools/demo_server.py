# Terminal-style demo server. One page, a live build log, a prompt box,
# and three live app previews. Run: python tools/demo_server.py
"""FastAPI server for the Claude Code style orchestrator demo."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import demo_engine  # noqa: E402
import demo_orchestrators as d  # noqa: E402

app = FastAPI(title="SI Console demo")

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>si-console / orchestrator demo</title>
<style>
:root{--bg:#0d0e10;--panel:#131519;--line:#23262e;--ink:#d6d9e0;--dim:#7c8391;
--green:#7ee0a5;--cyan:#76d7ff;--amber:#ffcf6b;--red:#ff8189;--purple:#b9a2ff}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--ink);
font:13px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
header{height:38px;display:flex;align-items:center;gap:14px;padding:0 14px;
border-bottom:1px solid var(--line);background:#101216}
header .dot{width:8px;height:8px;border-radius:50%;background:var(--dim)}
header .dot.on{background:var(--green);box-shadow:0 0 10px var(--green)}
header b{font-weight:600;color:#fff}
header .sub{color:var(--dim)}
header .right{margin-left:auto;display:flex;align-items:center;gap:14px}
header .cost{color:var(--green)}
button{background:#22262e;color:var(--ink);border:1px solid #343945;border-radius:5px;
padding:5px 10px;font:inherit;cursor:pointer}
button:hover{background:#2d323c}
button.primary{background:#2f7d5b;border-color:#3fa87a;color:#fff}
.main{display:grid;grid-template-columns:minmax(0,1fr) 380px;height:calc(100% - 38px)}
.term{display:flex;flex-direction:column;min-width:0;border-right:1px solid var(--line)}
.termhead{padding:6px 12px;color:var(--dim);border-bottom:1px solid var(--line)}
#log{flex:1;overflow:auto;padding:10px 12px;white-space:pre-wrap;word-break:break-word}
.ln{display:flex;gap:8px;padding:1px 0}
.ln .time{color:#565d6b;flex:none}
.ln .pane{width:38px;flex:none;font-weight:700}
.ln .kind{width:46px;flex:none;color:var(--dim)}
.ln .text{color:var(--ink)}
.P-A{color:var(--cyan)}.P-B{color:var(--green)}.P-C{color:var(--amber)}
.P-SYS{color:var(--purple)}
.k-model{color:var(--cyan)}.k-guard{color:var(--green)}.k-tool{color:var(--amber)}
.k-error,.k-warn{color:var(--red)}.k-result,.k-done{color:var(--green)}
.composer{border-top:1px solid var(--line);padding:10px 12px;display:flex;gap:8px;
background:#101216}
textarea{flex:1;resize:none;height:38px;background:#0a0b0d;color:var(--ink);
border:1px solid #343945;border-radius:5px;padding:8px;font:inherit}
.side{display:flex;flex-direction:column;background:#0f1013}
.preview{flex:1;min-height:0;display:flex;flex-direction:column;border-bottom:1px solid var(--line)}
.preview:last-child{border-bottom:0}
.plabel{display:flex;justify-content:space-between;padding:5px 9px;color:var(--dim);
background:#131519;border-bottom:1px solid var(--line)}
.plabel b{color:inherit}
iframe{flex:1;width:100%;border:0;background:#fff}
.cursor{display:inline-block;width:7px;height:13px;background:var(--green);
vertical-align:-2px;animation:blink 1s steps(1) infinite}
@keyframes blink{50%{opacity:0}}
</style></head><body>
<header>
  <span class="dot" id="dot"></span><b>si-console</b><span class="sub">/ orchestrator demo</span>
  <div class="right"><span class="cost" id="cost">—</span>
  <button id="new">New Demo</button></div>
</header>
<div class="main">
  <div class="term">
    <div class="termhead" id="head">ready · press New Demo or type a prompt</div>
    <div id="log"></div>
    <div class="composer">
      <textarea id="prompt" placeholder="Describe the three calculator styles…"></textarea>
      <button class="primary" id="send">Start ▶</button>
    </div>
  </div>
  <div class="side">
    <div class="preview"><div class="plabel"><b>◈ PANE A</b><span id="la">—</span></div>
      <iframe id="fa" title="Pane A"></iframe></div>
    <div class="preview"><div class="plabel"><b>◈ PANE B</b><span id="lb">—</span></div>
      <iframe id="fb" title="Pane B"></iframe></div>
    <div class="preview"><div class="plabel"><b>◈ PANE C</b><span id="lc">—</span></div>
      <iframe id="fc" title="Pane C"></iframe></div>
  </div>
</div>
<script>
var since=0, versions={}, booted=false;
function line(e){
  var d=document.createElement('div'); d.className='ln';
  d.innerHTML='<span class="time">'+e.t+'</span>'+
    '<span class="pane P-'+e.pane+'">'+e.pane+'</span>'+
    '<span class="kind k-'+e.kind+'">'+e.kind+'</span>'+
    '<span class="text"></span>';
  d.querySelector('.text').textContent=e.text;
  return d;
}
function send(){
  var p=document.getElementById('prompt').value.trim();
  fetch('/api/start',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({prompt:p})}).then(function(r){return r.json()}).then(function(){
    var log=document.getElementById('log'); log.innerHTML=''; since=0;
  });
}
document.getElementById('send').onclick=send;
document.getElementById('new').onclick=function(){
  document.getElementById('prompt').value='';
  document.getElementById('prompt').focus(); send();
};
document.getElementById('prompt').addEventListener('keydown',function(e){
  if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();}
});
function poll(){
  fetch('/api/state?since='+since).then(function(r){return r.json()}).then(function(s){
    var log=document.getElementById('log');
    (s.logs||[]).forEach(function(e){log.appendChild(line(e));since=s.version;});
    log.scrollTop=log.scrollHeight;
    document.getElementById('dot').className='dot'+(s.running?' on':'');
    document.getElementById('head').textContent=(s.running?'● building':'○ idle')+
      ' · started '+s.started+' · '+s.total+' lines';
    var total=0,calls=0;
    ['A','B','C'].forEach(function(p){
      var key='pane-'+p.toLowerCase();
      var a=s.apps[key]||{}; var u=a.usage||{};
      total+=Number(u.cost_usd||0); calls+=Number(u.calls||0);
      var label=document.getElementById('l'+p.toLowerCase());
      label.textContent=(a.theme&&a.theme.name?a.theme.name:'waiting')+
        ' · '+(u.calls||0)+' calls';
      if(a.ready&&versions[key]!==s.version){
        versions[key]=s.version;
        var f=document.getElementById('f'+p.toLowerCase());
        f.src='/apps/'+key+'/index.html?v='+Date.now();
      }
    });
    document.getElementById('cost').textContent=calls+' calls · $'+total.toFixed(4);
    if(!booted){booted=true;
      var field=document.getElementById('prompt');
      if(!field.value) field.value='Three different calculator styles, each with a clear visual focus.';
      if(!s.running&&!Object.keys(s.results||{}).length) send();
    }
  }).catch(function(){});
}
poll(); setInterval(poll,300);
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse(PAGE)


class Start(BaseModel):
    prompt: str = ""


@app.post("/api/start")
def start(body: Start) -> dict:
    return {"started": demo_engine.start(body.prompt)}


@app.get("/api/state")
def state(since: int = 0) -> dict:
    return demo_engine.snapshot(since)


app.mount("/apps", StaticFiles(directory=str(d.DEMO / "apps")), name="apps")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765)
