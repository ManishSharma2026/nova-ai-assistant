# Dell Setup — Windows

Getting Nova running on the Inspiron without wiping it. No USB, no reinstall.
About 45 minutes.

Wiping to Ubuntu is still the better long-term answer, but proving the whole
thing works first is worth more than a clean OS. Nothing here is wasted if you
migrate later — same code, same files, different service manager.

---

## Part 1 — What you need

### Keys

| key | where | required |
|---|---|---|
| `GEMINI_API_KEY` | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | **yes** |
| `GROQ_API_KEY` | [console.groq.com](https://console.groq.com) | recommended |

Both free, neither needs a card. Get Groq too — it has different rate limits
to Gemini, which is the entire point of the fallback chain. When Gemini hits
its daily wall, Groq almost certainly has not.

### Calendar — on your Mac, not the Dell

Needs a browser for the consent screen:

1. [console.cloud.google.com](https://console.cloud.google.com) → new project "Nova"
2. APIs & Services → Library → enable **Google Calendar API**
3. Credentials → Create → **OAuth client ID** → **Desktop app**
4. Download JSON → rename `credentials.json` → put in `nova-assistant/`
5. `python nova.py` once → browser opens → approve → `token.json` appears
6. Copy **both files** to the Dell

Without this the morning brief has no calendar, which is most of its value.

### Accounts

- **Tailscale** — [tailscale.com](https://tailscale.com), free. Dell, Mac, phone.

### Generate your own

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Save it. Same token goes on the Dell, the Mac agent, and your phone.

---

## Part 2 — Prepare Windows

### Install Python

[python.org/downloads](https://python.org/downloads) — Python 3.11.

**Tick "Add Python to PATH" on the first screen.** Miss it and every command
below fails with "python is not recognized".

Check it took:

```powershell
python --version
```

### Stop it sleeping

This is the one that matters. A laptop that suspends is not a server.

**Settings → System → Power & sleep:**
- Screen: turn off after 5 minutes (saves power, harmless)
- Sleep: **Never**

**Control Panel → Power Options → Choose what closing the lid does:**
- When I close the lid: **Do nothing** (both columns)

Then verify rather than trust it: close the lid, wait 5 minutes, and ping the
Dell from your Mac. If it answers, you are set.

### Free up what you can

An 8GB machine running Windows 8.1 wants headroom:

- `Win+R` → `msconfig` → Startup → disable everything you do not recognise
- Uninstall the Dell bloatware you have not opened in a decade

---

## Part 3 — Nova

```powershell
cd C:\Users\<you>
git clone <your-repo> nova
cd nova
python -m venv venv
venv\Scripts\activate
```

**Install only what the server needs.** Whisper and Coqui TTS are pointless on
this hardware and voice stays on your Mac:

```powershell
pip install fastapi uvicorn google-genai requests google-auth google-auth-oauthlib google-api-python-client
```

### Environment

Windows has no `.env` sourcing, so set them permanently:

```powershell
setx GEMINI_API_KEY "your_key"
setx GROQ_API_KEY "your_key"
setx NOVA_API_TOKEN "your_generated_token"
setx NOVA_ROLE "server"
setx NOVA_TIMEZONE "America/Los_Angeles"
setx NOVA_PROVIDER_ORDER "gemini,groq"
```

**Close and reopen PowerShell** — `setx` only affects new sessions.

`NOVA_ROLE=server` is the important one. It tells Nova she is not on your Mac,
so "open Chrome" gets queued for the agent instead of failing silently.

### Copy your calendar files over

`credentials.json` and `token.json` from your Mac into `C:\Users\<you>\nova\`.

### Check it

```powershell
python seed_memory.py
python doctor.py
python server.py
```

Then from your Mac: `http://<dell-ip>:8765/health` should return `{"ok":true}`.

Find the IP with `ipconfig` on the Dell.

---

## Part 4 — Keep it running

### Let it through the firewall

```powershell
# run PowerShell as Administrator
New-NetFirewallRule -DisplayName "Nova" -Direction Inbound -LocalPort 8765 -Protocol TCP -Action Allow
```

### Start on boot

Task Scheduler → **Create Task** (not "Basic Task"):

**General**
- Name: `Nova`
- **Run whether user is logged on or not**
- **Run with highest privileges**

**Triggers** → New → *At startup*

**Actions** → New → Start a program
- Program: `C:\Users\<you>\nova\venv\Scripts\python.exe`
- Arguments: `server.py`
- Start in: `C:\Users\<you>\nova`

**Conditions** — this tab is where people get caught out:
- **Untick "Start the task only if the computer is on AC power"**
- Untick "Stop if the computer switches to battery power"

**Settings**
- Tick "If the task fails, restart every: 1 minute"
- Untick "Stop the task if it runs longer than" — it is meant to run forever

Reboot and confirm it comes back on its own.

---

## Part 5 — Tailscale

Install on the Dell, your Mac, and your phone. Sign all three into the same
account.

Your phone can then reach:

```
http://<dell-tailscale-name>:8765/?t=<your token>
```

Add to Home Screen — it behaves like an app.

**Do not port-forward this.** Tailscale is a private mesh; nothing is publicly
routable. This matters more on Windows 8.1 than it would on a patched OS —
your only real exposure is what is already on your home network.

---

## Part 6 — The Mac agent

On your Mac, so queued actions actually run:

```bash
export NOVA_SERVER=http://<dell-tailscale-name>:8765
export NOVA_API_TOKEN=<same token>
python mac_agent.py
```

Run it by hand for a week before automating it. You may find you barely use
the Mac-only tools.

---

## Windows-specific gotchas

**`setx` needs a new terminal.** Existing windows keep the old environment.
Most "it says my key is missing" reports are this.

**Windows Update will reboot the machine.** With Task Scheduler set to run at
startup, Nova comes back — but the reboot itself is unannounced. Set active
hours so it does not happen mid-day.

**Antivirus may flag `uvicorn` binding a port.** Allow it once.

**Paths use backslashes.** If you copy a command from the Ubuntu guide, the
paths will not work.

---

## When you outgrow it

You will know because of RAM or Windows Update reboots. Migration is:

1. Copy `nova_memory.json`, `nova_tasks.json`, `credentials.json`, `token.json`
2. Wipe to Ubuntu Server
3. Follow `DELL_SETUP.md`
4. Drop the files back in

Your data is four files. That is deliberate — nothing about this setup is
locked to Windows.
