"""
Remote console for agentgraph: watch and steer runs from any device.

Reads are read-only queries against the shared SQLite file; steering actions
(start a run, send an instruction, answer an agent, pause / resume / cancel)
are writes through agentgraph.Control, which workers pick up on their next poll.

Usually started by serve.py (workers + console + notifications in one
process). Standalone, next to workers running elsewhere on the same machine:

  python console.py --db demo.db     -> prints http://127.0.0.1:8765/?token=...

On a phone, open the URL once (or paste the token on the sign-in screen), then
use "Add to Home Screen". Every /api call needs the token.
"""

import argparse
import hmac
import json
import os
import secrets
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from agentgraph.core import HUMAN, Control, Store
from agentgraph.core.redaction import MIN_TOKEN, TOKEN_FILE, register_secret

STATIC = Path(__file__).parent / "static"


class Console:
    def __init__(self, db_path: str, token: str):
        self.db_path, self.token = db_path, token
        self.control = Control(Store(db_path))
        self.write_lock = threading.Lock()  # one sqlite connection shared by request threads

    def q(self, sql, *args):
        db = sqlite3.connect(f"file:{Path(self.db_path).as_posix()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in db.execute(sql, args)]
        finally:
            db.close()

    def get(self, path):
        parts = path.strip("/").split("/")
        if parts == ["api", "nodes"]:
            return self.q("SELECT name, can_message, can_finish FROM nodes ORDER BY name")
        if parts == ["api", "runs"]:
            return self.q(f"""SELECT r.id, r.goal, r.status, r.hops, r.calls, r.updated,
                   SUM(m.status='queued' AND m.recipient!='{HUMAN}') queued, SUM(m.status='leased') leased,
                   SUM(m.status='dead') dead, SUM(m.status='queued' AND m.recipient='{HUMAN}') asks
                   FROM runs r LEFT JOIN messages m ON m.run_id=r.id
                   GROUP BY r.id ORDER BY asks DESC, r.updated DESC LIMIT 100""")
        if len(parts) == 3 and parts[:2] == ["api", "runs"]:
            rid = parts[2]
            return {
                "run": (self.q("SELECT * FROM runs WHERE id=?", rid) or [None])[0],
                "asks": self.q(
                    "SELECT id, sender, content FROM messages WHERE run_id=? AND recipient=? AND status='queued'",
                    rid,
                    HUMAN,
                ),
                "events": self.q(
                    "SELECT ts, agent, kind, detail FROM events WHERE run_id=? ORDER BY id DESC LIMIT 300", rid
                ),
                "messages": self.q(
                    "SELECT id, sender, recipient, status, attempts, error,"
                    " substr(content,1,300) content FROM messages WHERE run_id=?"
                    " ORDER BY id DESC LIMIT 300",
                    rid,
                ),
                "artifacts": self.q(
                    "SELECT key, author, updated, length(content) size,"
                    " substr(content,1,2000) content FROM artifacts WHERE run_id=?"
                    " ORDER BY updated DESC",
                    rid,
                ),
            }
        return None

    def post(self, path, body):
        parts = path.strip("/").split("/")
        with self.write_lock:
            if parts == ["api", "runs"]:
                return {"id": self.control.start_run(body["goal"], body["entry"])}
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "ping":
                self.control.ping(parts[2], body["to"], body["content"])
                return {"ok": True}
            if len(parts) == 4 and parts[:2] == ["api", "runs"] and parts[3] == "status":
                self.control.set_status(parts[2], body["status"])
                return {"ok": True}
        return None

    def handler(self):
        console = self

        class Handler(BaseHTTPRequestHandler):
            def _authed(self):
                auth = self.headers.get("Authorization", "")
                return hmac.compare_digest(auth.encode(), f"Bearer {console.token}".encode())

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/":
                    return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
                if path == "/healthz":
                    return self._send(200, b"ok", "text/plain")
                if path == "/manifest.webmanifest":
                    return self._send(200, json.dumps(MANIFEST).encode(), "application/manifest+json")
                if path in ("/icon-192.png", "/icon-512.png", "/apple-touch-icon.png"):
                    f = STATIC / path.lstrip("/")
                    if f.exists():
                        return self._send(200, f.read_bytes(), "image/png", cache=True)
                if not path.startswith("/api/"):
                    return self._json(404, {"error": "not found"})
                if not self._authed():
                    return self._json(401, {"error": 401})
                data = console.get(path)
                self._json(404 if data is None else 200, data if data is not None else {"error": "not found"})

            def do_POST(self):
                # Bearer header + JSON body: a cross-site form can't forge either.
                if not self._authed() or self.headers.get("Content-Type") != "application/json":
                    return self._json(401, {"error": 401})
                try:
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                    data = console.post(urlparse(self.path).path, body)
                except (ValueError, KeyError) as e:
                    return self._json(400, {"error": str(e)})
                self._json(404 if data is None else 200, data if data is not None else {"error": "not found"})

            def _json(self, code, obj):
                self._send(code, json.dumps(obj, default=str).encode(), "application/json")

            def _send(self, code, body, ctype, cache=False):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_):
                pass

        return Handler

    def serve(self, host: str, port: int, background: bool = False):
        server = ThreadingHTTPServer((host, port), self.handler())
        if background:
            threading.Thread(target=server.serve_forever, daemon=True, name="console").start()
        else:
            server.serve_forever()
        return server


MANIFEST = {
    "name": "agentgraph",
    "short_name": "agentgraph",
    "start_url": "/",
    "display": "standalone",
    "background_color": "#111827",
    "theme_color": "#111827",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
    ],
}

PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#111827">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="agentgraph">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<title>agentgraph</title><style>
:root{color-scheme:light dark;--b:#8884;--mut:#888;--acc:#3b82f6}
body{font:15px/1.45 system-ui,sans-serif;margin:0 auto;max-width:1100px;
 padding:max(12px,env(safe-area-inset-top)) max(12px,env(safe-area-inset-right)) max(12px,env(safe-area-inset-bottom)) max(12px,env(safe-area-inset-left))}
h1{font-size:18px;margin:4px 0 12px} h2{font-size:15px;margin:18px 0 6px}
.card{border:1px solid var(--b);border-radius:10px;padding:10px;margin:8px 0}
.run{cursor:pointer}.run.sel{outline:2px solid var(--acc)}
.st{font-weight:600;padding:1px 6px;border-radius:4px;font-size:12px}
.running{background:#3b82f633}.paused{background:#ca8a0433}.done{background:#16a34a33}.inconclusive,.ungated,.accepted{background:#a3a3a333}
.failed,.stalled,.cancelled,.timed_out,.dead_lettered,.goal_failed{background:#dc262633}.ask{background:#f59e0b33;border-color:#f59e0b}
.mut{color:var(--mut);font-size:12px} table{border-collapse:collapse;width:100%;font-size:13px}
td,th{border-bottom:1px solid var(--b);padding:4px 6px;text-align:left;vertical-align:top}
pre{white-space:pre-wrap;word-break:break-word;margin:0;font-size:12px}
input,select,textarea,button{font:inherit;font-size:16px;padding:8px 10px;border-radius:8px;border:1px solid var(--b);box-sizing:border-box}
textarea{width:100%;min-height:70px} button{cursor:pointer;background:var(--acc);color:#fff;border:0;min-height:40px}
button.sec{background:transparent;color:inherit;border:1px solid var(--b)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
#back{display:none}
@media(min-width:800px){#wrap{display:grid;grid-template-columns:330px 1fr;gap:16px}}
@media(max-width:799px){body.detail #list{display:none} body.detail #back{display:inline-block} body:not(.detail) #right{display:none}}
</style></head><body>
<div id="login" style="display:none" class="card"><h2>Sign in</h2>
 <p class="mut">Paste the MONITOR_TOKEN you set, or the token in the <code>console_token</code> file next to the database (the server log says where).</p>
 <input id="tokIn" type="password" autocomplete="current-password" style="width:100%">
 <div class="row"><button onclick="saveTok()">Continue</button></div></div>
<div id="app"><h1><button id="back" class="sec" onclick="pick('')">‹ Runs</button> agentgraph <span class="mut" id="ts"></span></h1>
<div id="wrap"><div id="list">
 <details class="card"><summary><b>New run</b></summary>
  <textarea id="goal" placeholder="Goal"></textarea>
  <div class="row">entry <select id="entry"></select><button onclick="newRun()">Start</button></div></details>
 <div id="runs"></div></div>
 <div id="right"><div id="controls"></div><div id="detail"><p class="mut">Select a run.</p></div></div></div></div>
<script>
const qs=new URLSearchParams(location.search);
if(qs.get('token')){localStorage.agTok=qs.get('token');history.replaceState(null,'',location.pathname+location.hash)}
let tok=localStorage.agTok||'';
let sel=location.hash.slice(1), nodes=[], lastCtl='';
document.body.classList.toggle('detail',!!sel);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const t=x=>x?new Date(x*1000).toLocaleTimeString():'';
function showLogin(on){login.style.display=on?'block':'none';app.style.display=on?'none':'block'}
function saveTok(){tok=tokIn.value.trim();localStorage.agTok=tok;showLogin(false);nodes=[];tick(true)}
async function api(u,body){const r=await fetch(u,{method:body?'POST':'GET',
  headers:{'Authorization':'Bearer '+tok,'Content-Type':'application/json'},body:body&&JSON.stringify(body)});
  if(r.status==401){showLogin(true);throw 'unauthorized'}
  const d=await r.json();if(!r.ok)throw d.error||r.status;return d}
async function act(fn){try{await fn();await tick(true)}catch(e){alert(e)}}
const newRun=()=>act(async()=>{const g=goal.value.trim();if(!g)return;const r=await api('api/runs',{goal:g,entry:entry.value});goal.value='';pick(r.id)});
const steer=()=>act(async()=>{const c=steerText.value.trim();if(!c)return;await api(`api/runs/${sel}/ping`,{to:steerTo.value,content:c});steerText.value=''});
const setSt=s=>act(()=>{if(s=='cancelled'&&!confirm('Cancel this run?'))return;return api(`api/runs/${sel}/status`,{status:s})});
function controls(run,asks){
  const active=['running','paused','stalled','dead_lettered'].includes(run.status);
  const key=run.id+run.status+asks.map(a=>a.id).join();
  if(key==lastCtl)return; lastCtl=key;   // don't clobber text being typed
  const opts=nodes.map(n=>`<option>${esc(n.name)}</option>`).join('');
  document.getElementById('controls').innerHTML=!active?'':`
   ${asks.map(a=>`<div class="card ask"><b>${esc(a.sender)} asks:</b><pre>${esc(a.content)}</pre></div>`).join('')}
   <div class="card"><div class="row"><b>Steer</b>
     ${run.status=='running'?`<button class="sec" onclick="setSt('paused')">Pause</button>`:`<button class="sec" onclick="setSt('running')">Resume</button>`}
     <button class="sec" onclick="setSt('cancelled')">Cancel</button></div>
    <div class="row">to <select id="steerTo">${opts}</select></div>
    <textarea id="steerText" placeholder="Instruction or answer for the agent"></textarea>
    <div class="row"><button onclick="steer()">Send</button><span class="mut">Answering also clears open questions.</span></div></div>`;
  if(asks.length)steerTo.value=asks[asks.length-1].sender;
}
async function tick(force){
 if(!tok){showLogin(true);return}
 try{
  if(!nodes.length){nodes=await api('api/nodes');entry.innerHTML=nodes.map(n=>`<option>${esc(n.name)}</option>`).join('')}
  const runs=await api('api/runs');
  document.getElementById('runs').innerHTML=runs.map(r=>`<div class="card run ${r.id==sel?'sel':''} ${r.asks?'ask':''}" onclick="pick('${esc(r.id)}')">
   <span class="st ${r.status}">${r.status}</span> <b>${esc(r.id)}</b> ${r.asks?'<b>· needs you</b>':''}
   <div>${esc(r.goal).slice(0,120)}</div>
   <div class="mut">hops ${r.hops} · calls ${r.calls} · queued ${r.queued||0} · in-flight ${r.leased||0} · dead ${r.dead||0} · ${t(r.updated)}</div></div>`).join('')||'<p class="mut">No runs yet.</p>';
  if(sel){const d=await api('api/runs/'+sel);if(d.run){if(force)lastCtl='';controls(d.run,d.asks);document.getElementById('detail').innerHTML=`
   <h2><span class="st ${d.run.status}">${d.run.status}</span> ${esc(d.run.id)}</h2><div>${esc(d.run.goal)}</div>
   ${d.run.result?`<h2>Result</h2><pre>${esc(d.run.result)}</pre>`:''}
   <h2>Activity</h2><table>${d.events.map(e=>`<tr><td class="mut">${t(e.ts)}</td><td>${esc(e.agent)}</td><td>${esc(e.kind)}</td><td><pre>${esc(e.detail)}</pre></td></tr>`).join('')}</table>
   <h2>Messages</h2><table><tr><th>#</th><th>route</th><th>status</th><th>content</th></tr>${d.messages.map(m=>`<tr><td>${m.id}</td><td>${esc(m.sender)}→${esc(m.recipient)}</td><td>${m.status}${m.attempts>1?' ×'+m.attempts:''}${m.error?'<br><span class="mut">'+esc(m.error)+'</span>':''}</td><td><pre>${esc(m.content)}</pre></td></tr>`).join('')}</table>
   <h2>Artifacts</h2>${d.artifacts.map(a=>`<details><summary><b>${esc(a.key)}</b> <span class="mut">by ${esc(a.author)} · ${a.size} chars · ${t(a.updated)}</span></summary><pre>${esc(a.content)}</pre></details>`).join('')||'<p class="mut">none</p>'}`}}
  document.getElementById('ts').textContent='updated '+new Date().toLocaleTimeString();
 }catch(e){if(e!='unauthorized')document.getElementById('ts').textContent='disconnected ('+e+')'}
}
function pick(id){sel=id;location.hash=id;lastCtl='';document.body.classList.toggle('detail',!!id);
 if(!id){document.getElementById('controls').innerHTML='';document.getElementById('detail').innerHTML='<p class="mut">Select a run.</p>'}
 tick();window.scrollTo(0,0)}
window.addEventListener('hashchange',()=>{if(location.hash.slice(1)!=sel)pick(location.hash.slice(1))});
// Poll every 2s while visible; pause in the background to save battery; refresh on return.
setInterval(()=>{if(document.visibilityState==='visible')tick()},2000);
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible')tick(true)});
tick();
</script></body></html>"""


def load_or_create_token(data_dir: str) -> str:
    """MONITOR_TOKEN wins, if it has at least MIN_TOKEN characters; otherwise a random token persisted next to
    the database, in a file that is private from the moment it exists (runner hardening 3.1, 3.3)."""
    path = Path(data_dir) / TOKEN_FILE
    if os.environ.get("MONITOR_TOKEN"):
        tok = os.environ["MONITOR_TOKEN"]
        if len(tok) < MIN_TOKEN:  # its value is never echoed
            raise ValueError(f"MONITOR_TOKEN has {len(tok)} characters; use at least {MIN_TOKEN}")
    else:
        # the token is written to a private file of its own first and only then linked into place, which
        # fails if a token file exists: no one ever reads a file whose token is not all there
        part = path.with_name(f"{TOKEN_FILE}.{os.getpid()}.{secrets.token_hex(4)}")
        fd = os.open(part, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_urlsafe(MIN_TOKEN))
            try:
                os.link(part, path)
            except FileExistsError:
                pass
        finally:
            part.unlink()
        tok = path.read_text().strip()
        if len(tok) < MIN_TOKEN:  # its value is never echoed
            raise ValueError(f"{path} holds {len(tok)} characters; delete it, or use at least {MIN_TOKEN}")
    register_secret(tok)  # redacted wherever agentgraph redacts, like the environment's secrets
    return tok


LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="agentgraph.db")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    if a.host not in LOOPBACK and not os.environ.get("MONITOR_TOKEN"):  # as `graph serve` (runner hardening 3.5)
        raise SystemExit(f"serving on {a.host} reaches beyond this machine, so it needs MONITOR_TOKEN set")
    token = load_or_create_token(os.path.dirname(os.path.abspath(a.db)))
    print(f"console: http://{a.host}:{a.port}/  (sign in with MONITOR_TOKEN or the console_token file)")
    Console(a.db, token).serve(a.host, a.port)


if __name__ == "__main__":
    main()
