"""
server.py — Nova over HTTP, so your phone can talk to her.

Deliberately deployment-agnostic. The exact same file runs:

    on your Mac      reachable over Tailscale while the laptop is open
    on Cloud Run     reachable always, including when the laptop is shut

That matters because you close your laptop. A Mac-only server is not
"anywhere" — it is "anywhere, provided the lid is up". Building the HTTP
layer first means moving to the cloud later is a deploy, not a rewrite.

    pip install fastapi uvicorn
    export NOVA_API_TOKEN=$(python -c "import secrets;print(secrets.token_urlsafe(32))")
    python server.py

Then on your phone:  http://<mac-tailscale-name>:8765/?t=<token>

SECURITY: one bearer token, checked on every request. That is proportionate
for a single-user service behind a private VPN — but it is the *only* thing
standing between the internet and your calendar if you ever expose this
publicly. Never port-forward this without putting real auth in front of it.
"""

from __future__ import annotations

import os
import secrets

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

import memory
import nova_tools
from brain import Brain

TOKEN = os.getenv("NOVA_API_TOKEN", "")
if not TOKEN:
    TOKEN = secrets.token_urlsafe(24)
    print("\n⚠️  NOVA_API_TOKEN not set — generated one for this run only:")
    print(f"    {TOKEN}")
    print("    Set it permanently so your phone does not need re-pairing:")
    print(f"    export NOVA_API_TOKEN={TOKEN}\n")

app = FastAPI(title="Nova", docs_url=None, redoc_url=None)
_brain: Brain | None = None


def brain() -> Brain:
    global _brain
    if _brain is None:
        _brain = Brain()
    return _brain


def check(request: Request, t: str | None = None) -> None:
    """Bearer header or ?t= query param — the latter so a phone can bookmark."""
    auth = request.headers.get("authorization", "")
    supplied = auth[7:] if auth.lower().startswith("bearer ") else (t or "")
    if not secrets.compare_digest(supplied, TOKEN):
        raise HTTPException(status_code=401, detail="unauthorised")


@app.get("/health")
def health():
    """Unauthenticated on purpose: uptime checks should not need the token."""
    return {"ok": True}


@app.post("/ask")
def ask(request: Request, payload: dict = Body(...), t: str | None = Query(None)):
    check(request, t)
    text = (payload.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="text required")

    used: list[str] = []
    try:
        answer = brain().ask(text, on_tool=lambda n, a: used.append(n))
    except Exception as e:
        return JSONResponse({"error": str(e)}, status_code=503)

    return {"answer": answer, "tools": used, "stats": brain().stats}


@app.get("/state")
def state(request: Request, t: str | None = Query(None)):
    check(request, t)
    import action_queue
    import devices

    try:
        import weather

        wx = weather.current()
    except Exception:
        wx = {}

    prov = getattr(brain().provider, "status", lambda: [])()
    facts = memory.current_facts()
    return {
        "weather": wx,
        "devices": devices.all_devices(),
        "facts": len(facts),
        "pending": memory.pending(),
        "tasks": nova_tools.t_list_tasks(),
        "providers": prov,
        "stats": brain().stats,
        # so the phone can show "2 actions waiting for your Mac"
        "queued": action_queue.pending(),
        "queue_note": action_queue.summary(),
    }


@app.post("/memory/confirm")
def mem_confirm(request: Request, payload: dict = Body(...), t: str | None = Query(None)):
    check(request, t)
    pid = payload.get("id", "")
    if payload.get("reject"):
        return {"ok": memory.reject(pid)}
    return {"ok": bool(memory.confirm(pid))}


@app.post("/device/battery")
def device_battery(request: Request, payload: dict = Body(...),
                   t: str | None = Query(None)):
    """
    Where your iPhone Shortcut reports in.

    Shortcuts: Get Battery Level -> Get Contents of URL
      URL    http://<nova-host>:8765/device/battery?t=<token>
      Method POST,  Request Body: JSON
      Fields device=iPhone, level=<Battery Level>, charging=false
    """
    check(request, t)
    import devices

    name = (payload.get("device") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="device required")
    try:
        level = float(payload.get("level", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="level must be a number")

    # Shortcuts sends 0-1 for battery level, most other clients send 0-100.
    if level <= 1:
        level *= 100

    return devices.report(name, int(round(level)),
                          bool(payload.get("charging", False)),
                          payload.get("kind", ""))


@app.get("/devices")
def list_devices(request: Request, t: str | None = Query(None)):
    check(request, t)
    import devices

    return {"devices": devices.all_devices()}


@app.get("/briefs")
def get_briefs(request: Request, t: str | None = Query(None),
               unread: bool = Query(False)):
    check(request, t)
    import scheduler

    return {"briefs": scheduler.briefs(unread_only=unread)}


@app.post("/briefs/read")
def read_briefs(request: Request, payload: dict = Body(default={}),
                t: str | None = Query(None)):
    check(request, t)
    import scheduler

    return {"marked": scheduler.mark_read(payload.get("id", ""))}


@app.post("/briefs/run")
def run_brief(request: Request, payload: dict = Body(...),
              t: str | None = Query(None)):
    """Generate one on demand — useful for testing without waiting for 7am."""
    check(request, t)
    import scheduler

    kind = payload.get("kind", "morning")
    if kind not in scheduler.PROMPTS:
        raise HTTPException(status_code=400, detail="kind must be morning|evening|sweep")
    return scheduler.run_job(kind, brain())


@app.get("/agent/pending")
def agent_pending(request: Request, t: str | None = Query(None)):
    """Polled by mac_agent.py — outbound only, so no ports to open."""
    check(request, t)
    import action_queue

    return {"actions": action_queue.pending()}


@app.post("/agent/complete")
def agent_complete(request: Request, payload: dict = Body(...),
                   t: str | None = Query(None)):
    check(request, t)
    import action_queue

    return {"ok": action_queue.complete(payload.get("id", ""),
                                        payload.get("result", ""))}


PAGE = """<!doctype html><html><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="theme-color" content="#04060b"><title>Nova</title>
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{background:#04060b;color:#e8edf7;font:16px/1.5 -apple-system,system-ui,sans-serif;
 height:100dvh;display:flex;flex-direction:column;padding:env(safe-area-inset-top) 14px env(safe-area-inset-bottom)}
header{padding:14px 0 10px;display:flex;align-items:center;gap:9px;flex:none}
.dot{width:8px;height:8px;border-radius:50%;background:#48caff;box-shadow:0 0 12px #48caff}
h1{font-size:12px;letter-spacing:.42em;font-weight:600;color:#48caff}
#log{flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:9px;padding:6px 0 12px}
.m{padding:10px 13px;border-radius:14px;max-width:86%;font-size:15px;white-space:pre-wrap;word-wrap:break-word}
.me{background:rgba(72,202,255,.16);color:#bfe9ff;align-self:flex-end;border-bottom-right-radius:5px}
.nv{background:rgba(255,255,255,.06);align-self:flex-start;border-bottom-left-radius:5px}
.brief{background:linear-gradient(180deg,rgba(72,202,255,.14),rgba(72,202,255,.05));
 border:1px solid rgba(72,202,255,.3);align-self:stretch;max-width:100%;border-radius:14px}
.brief .k{font-size:10px;letter-spacing:.18em;color:#48caff;margin-bottom:5px;font-weight:700}
.q{font-size:11px;color:#f0a}
.tool{font-size:11px;color:#6b7688;align-self:flex-start;padding-left:4px}
form{display:flex;gap:8px;padding:10px 0 14px;flex:none}
input{flex:1;background:rgba(255,255,255,.06);border:1px solid rgba(72,202,255,.3);
 border-radius:13px;padding:13px 15px;color:#e8edf7;font-size:16px;outline:0}
input:focus{border-color:rgba(72,202,255,.7)}
button{background:#48caff;color:#04060b;border:0;border-radius:13px;padding:0 19px;
 font-size:19px;font-weight:600}
button:disabled{opacity:.4}
</style></head><body>
<header><span class="dot"></span><h1>NOVA</h1></header>
<div id="log"></div>
<form id="f"><input id="i" placeholder="Ask Nova…" autocomplete="off" enterkeyhint="send"><button>↑</button></form>
<script>
const T=new URLSearchParams(location.search).get("t")||"";
const log=document.getElementById("log"), f=document.getElementById("f"), i=document.getElementById("i");
function add(cls,txt){const d=document.createElement("div");d.className="m "+cls;d.textContent=txt;
  log.appendChild(d);log.scrollTop=log.scrollHeight;return d;}

// Briefs Nova wrote while you were away are the first thing you see.
async function loadBriefs(){
  try{
    const r=await fetch("/briefs?unread=true&t="+encodeURIComponent(T));
    const j=await r.json();
    (j.briefs||[]).reverse().forEach(b=>{
      const d=document.createElement("div");
      d.className="m brief";
      d.innerHTML='<div class="k">'+b.kind.toUpperCase()+'</div>';
      const p=document.createElement("div"); p.textContent=b.text; d.appendChild(p);
      log.appendChild(d);
    });
    if((j.briefs||[]).length)
      fetch("/briefs/read?t="+encodeURIComponent(T),{method:"POST",
        headers:{"Content-Type":"application/json"},body:"{}"});
    const s=await (await fetch("/state?t="+encodeURIComponent(T))).json();
    if(s.queue_note){const q=document.createElement("div");
      q.className="tool";q.textContent="⏳ "+s.queue_note;log.appendChild(q);}
    log.scrollTop=log.scrollHeight;
  }catch(e){}
}
loadBriefs();
f.onsubmit=async e=>{
  e.preventDefault();
  const q=i.value.trim(); if(!q) return;
  add("me",q); i.value=""; i.disabled=true;
  const w=add("nv","…");
  try{
    const r=await fetch("/ask?t="+encodeURIComponent(T),{method:"POST",
      headers:{"Content-Type":"application/json"},body:JSON.stringify({text:q})});
    const j=await r.json();
    w.textContent = j.answer || j.error || "no reply";
    if(j.tools&&j.tools.length){const t=document.createElement("div");
      t.className="tool";t.textContent="used: "+j.tools.join(", ");log.appendChild(t);}
  }catch(err){ w.textContent="Could not reach Nova. Is the Mac awake?"; }
  i.disabled=false; i.focus(); log.scrollTop=log.scrollHeight;
};
</script></body></html>"""


UI_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nova_ui.html")


@app.get("/", response_class=HTMLResponse)
def index():
    """
    Serves the full orb interface from nova_ui.html, falling back to the
    plain built-in page if that file is missing. Reading from disk each time
    means you can edit the UI and just refresh — no restart.

    The page itself is public; every API call it makes still needs the token.
    """
    try:
        with open(UI_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return PAGE


@app.get("/simple", response_class=HTMLResponse)
def simple():
    """The minimal page, kept as a fallback if the orb misbehaves on a device."""
    return PAGE


if __name__ == "__main__":
    import uvicorn

    # The scheduler is why the Dell exists — Nova initiating rather than
    # only reacting. Runs in-process so there is one thing to keep alive.
    if os.getenv("NOVA_SCHEDULER", "1") != "0":
        import scheduler

        scheduler.start(brain())

    port = int(os.getenv("NOVA_PORT", "8765"))
    print(f"\n  Nova listening on 0.0.0.0:{port}")
    print(f"  Phone:  http://<this-machine>:{port}/?t={TOKEN}\n")
    # 0.0.0.0 so Tailscale can reach it; keep it off public interfaces.
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
