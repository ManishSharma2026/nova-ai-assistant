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


# Bad-token attempts per IP. A single shared secret with no lockout can be
# brute-forced given enough time; this makes that pointless.
_FAILS: dict[str, list[float]] = {}
LOCKOUT_AFTER = 8
LOCKOUT_SECONDS = 300


def _too_many(ip: str) -> bool:
    import time as _t

    now = _t.time()
    hits = [h for h in _FAILS.get(ip, []) if now - h < LOCKOUT_SECONDS]
    _FAILS[ip] = hits
    return len(hits) >= LOCKOUT_AFTER


def _note_fail(ip: str) -> None:
    import time as _t

    _FAILS.setdefault(ip, []).append(_t.time())


def check(request: Request, t: str | None = None) -> None:
    """
    Accepts, in order of preference:
      1. Authorization: Bearer <token>   — never logged, never in history
      2. Cookie nova_token               — set once, then the URL stays clean
      3. ?t=<token>                      — first visit only

    The query param is a real weakness: it lands in browser history, server
    access logs and referrer headers. It is kept only so a phone can be
    paired by opening one link — after which the cookie takes over and the
    token should be dropped from the URL.
    """
    ip = request.client.host if request.client else "?"
    if _too_many(ip):
        raise HTTPException(status_code=429,
                            detail="too many failed attempts, try later")

    auth = request.headers.get("authorization", "")
    supplied = ""
    if auth.lower().startswith("bearer "):
        supplied = auth[7:]
    elif request.cookies.get("nova_token"):
        supplied = request.cookies["nova_token"]
    elif t:
        supplied = t

    if not supplied:
        # No token at all is "not signed in", NOT a guess. Counting these as
        # brute-force attempts meant the UI locked itself out: the page polls
        # /state every few seconds, so opening it without ?t= produced eight
        # failures in eight seconds and banned the browser for five minutes.
        # An attacker guessing the secret always supplies something; a person
        # who opened the bare URL supplies nothing. Only the former is an
        # attack, and only the former should count.
        raise HTTPException(status_code=401, detail="not signed in")

    if not secrets.compare_digest(supplied, TOKEN):
        _note_fail(ip)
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

    return {"answer": answer, "tools": used, "stats": brain().stats,
            "route": getattr(brain(), "last_route", {})}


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

    try:
        import finance

        fin = finance.overview()
    except Exception:
        fin = {"empty": True}

    prov = getattr(brain().provider, "status", lambda: [])()
    facts = memory.current_facts()
    return {
        "weather": wx,
        "finance": fin,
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


@app.post("/watch/wake")
def watch_wake(request: Request, payload: dict = Body(default={}),
               t: str | None = Query(None)):
    """
    A button on your watch face. Apple Shortcuts on watchOS:
      Get Contents of URL -> POST http://<nova>:8765/watch/wake?t=<token>

    Nothing to install, no developer account. Optionally send text with it:
      {"text": "what's next"}  behaves exactly like typing that.
    """
    check(request, t)
    text = (payload.get("text") or "").strip()
    if text:
        used: list[str] = []
        answer = brain().ask(text, on_tool=lambda n, a: used.append(n))
        return {"answer": answer, "tools": used}

    import ui_state

    ui_state.set_flag("hand_control", False)   # placeholder ping
    return {"ok": True, "listening": True,
            "note": "wake received — send {'text': ...} to ask something"}


@app.get("/watch/pending")
def watch_pending(request: Request, t: str | None = Query(None)):
    """
    What Nova is waiting on you to confirm. The watch polls this so a
    complication can show 'gym 6pm -> 7pm?' and you answer from your wrist.
    """
    check(request, t)
    items = memory.pending()
    if not items:
        return {"pending": False, "text": ""}
    p = items[0]
    return {
        "pending": True,
        "id": p["id"],
        "text": f"{p['key']}: {p.get('old') or 'unset'} -> {p['value']}?",
        "count": len(items),
    }


@app.post("/watch/answer")
def watch_answer(request: Request, payload: dict = Body(...),
                 t: str | None = Query(None)):
    """Yes or no from the wrist. Two Shortcuts, two buttons."""
    check(request, t)
    yes = bool(payload.get("yes", True))
    pid = (payload.get("id") or "").strip()

    if not pid:
        items = memory.pending()
        if not items:
            return {"ok": False, "note": "nothing pending"}
        pid = items[0]["id"]

    if yes:
        result = memory.confirm(pid)
        return {"ok": bool(result), "confirmed": True,
                "text": f"{result['key']} is now {result['value']}" if result else ""}
    return {"ok": memory.reject(pid), "confirmed": False}


@app.post("/watch/health")
def watch_health(request: Request, payload: dict = Body(...),
                 t: str | None = Query(None)):
    """
    Heart rate and HRV from the watch, via a Shortcuts automation.

    This is the context signal — elevated heart rate with suppressed HRV is a
    reasonable stress proxy, and it is what should decide whether Nova
    interrupts you. Cheaper and more practical than an EEG headband, and you
    already own it.
    """
    check(request, t)
    import devices

    hr = payload.get("hr")
    hrv = payload.get("hrv")
    rec = devices.report_health(hr=hr, hrv=hrv)
    return {"ok": True, **rec}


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
def index(t: str | None = Query(None)):
    """
    Serves the orb interface, reading from disk each time so you can edit the
    UI and just refresh.

    If a valid token arrives in the URL, it is moved into an HttpOnly cookie
    and the page rewrites its own address to drop it — so the secret stops
    living in browser history after the first visit.
    """
    from fastapi.responses import HTMLResponse as HR

    try:
        with open(UI_FILE, "r", encoding="utf-8") as f:
            body = f.read()
    except Exception:
        body = PAGE

    resp = HR(body)
    if t and secrets.compare_digest(t, TOKEN):
        resp.set_cookie("nova_token", TOKEN, httponly=True, samesite="lax",
                        max_age=60 * 60 * 24 * 365)
    return resp


@app.get("/simple", response_class=HTMLResponse)
def simple():
    """The minimal page, kept as a fallback if the orb misbehaves on a device."""
    return PAGE


@app.get("/workshop", response_class=HTMLResponse)
def workshop():
    """
    Hand-tracked board, served from Nova so it is same-origin — the camera
    needs localhost or HTTPS, and this way the API token works without CORS.
    """
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hand_orb.html")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        raise HTTPException(status_code=404, detail="hand_orb.html not found")


@app.get("/manifest.json")
def manifest():
    """Makes Add to Home Screen install Nova as a standalone app."""
    from fastapi.responses import FileResponse

    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manifest.json")
    if not os.path.exists(p):
        raise HTTPException(status_code=404, detail="manifest missing")
    return FileResponse(p, media_type="application/manifest+json")


@app.get("/icon.svg")
def icon():
    from fastapi.responses import FileResponse

    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.svg")
    if not os.path.exists(p):
        raise HTTPException(status_code=404, detail="icon missing")
    return FileResponse(p, media_type="image/svg+xml")


@app.get("/hands.js")
def hands_js():
    from fastapi.responses import FileResponse

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hands.js")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="hands.js not found")
    return FileResponse(path, media_type="application/javascript")


@app.get("/say")
def say(request: Request, text: str = Query(...), t: str | None = Query(None)):
    """
    Nova's voice, as audio the browser can play.

    Rendering here rather than using the browser's built-in speech means the
    phone gets the same Kokoro voice as the laptop. If Kokoro is not installed
    we return 503 rather than silence, which is the browser's cue to fall back
    to its own synthesiser — worse sounding, but never mute.
    """
    check(request, t)
    text = (text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="text required")
    if len(text) > 2000:
        text = text[:2000]

    try:
        import voice
        wav = voice.render_wav(text)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"tts unavailable: {e}")

    if not wav:
        raise HTTPException(status_code=503, detail="no server tts")

    from fastapi.responses import Response
    return Response(content=wav, media_type="audio/wav",
                    headers={"Cache-Control": "private, max-age=600"})


@app.post("/task/complete")
def task_complete(request: Request, payload: dict = Body(...),
                  t: str | None = Query(None)):
    """Used by the workshop when you throw a task card away."""
    check(request, t)
    title = (payload.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title required")
    return {"result": nova_tools.t_complete_task(title=title)}


if __name__ == "__main__":
    import uvicorn

    # The scheduler is why the Dell exists — Nova initiating rather than
    # only reacting. Runs in-process so there is one thing to keep alive.
    if os.getenv("NOVA_SCHEDULER", "1") != "0":
        import scheduler

        scheduler.start(brain())

    port = int(os.getenv("NOVA_PORT", "8765"))

    # Print URLs you can actually click. The old line said
    # "http://<this-machine>:8765/..." — a placeholder nobody can paste, so
    # copying it lands in the address bar as a search query rather than a page.
    def _lan_ip() -> str:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        except Exception:
            return ""
        finally:
            s.close()

    def _tailscale_name() -> str:
        import json as _j
        import shutil as _sh
        import subprocess as _sp
        b = _sh.which("tailscale") or "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
        try:
            r = _sp.run([b, "status", "--json"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0:
                return (_j.loads(r.stdout).get("Self", {}).get("DNSName", "") or "").rstrip(".")
        except Exception:
            pass
        return ""

    # What changed, and what macOS is refusing. Both are things you would
    # otherwise discover by a feature silently not working.
    try:
        import changelog

        new = changelog.unread()
        if new:
            print(f"\n  {len(new)} update(s) since you last looked:")
            for e in new:
                print(f"    · {e['title']}")
            print("    ./run.sh changes  — details and how to test them")
    except Exception:
        pass

    try:
        import permissions as _perm

        missing = []
        for name, pane, fn, used_for in _perm.CHECKS:
            if not pane:
                continue
            ok, _ = fn()
            if not ok:
                missing.append((name, used_for))
        if missing:
            print("\n  ⚠️  macOS is blocking:")
            for name, used_for in missing:
                print(f"    · {name:20} so these do nothing: {used_for}")
            print("    ./run.sh permissions  — check and fix")
    except Exception:
        pass

    print(f"\n  Cass is running.\n")
    print(f"  This Mac:   http://localhost:{port}/?t={TOKEN}")
    lan = _lan_ip()
    if lan:
        print(f"  Same wifi:  http://{lan}:{port}/?t={TOKEN}")
    ts = _tailscale_name()
    if ts:
        print(f"  Anywhere:   http://{ts}:{port}/?t={TOKEN}")
    else:
        print(f"  Anywhere:   install Tailscale, then ./run.sh pair")
    print("\n  The token moves into a cookie on first load and is removed")
    print("  from the address bar, so it will not sit in your history.\n")
    # 0.0.0.0 so Tailscale can reach it; keep it off public interfaces.
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")
