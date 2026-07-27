# Dell Setup — turning the Inspiron 15 into Nova's home

Everything you need to do, in order. Roughly 2 hours, most of it waiting.

---

## Part 1 — Should you wipe it?

**Yes.** Three reasons, in order of how much they matter:

1. **Security.** A 2013 Inspiron is running Windows 8.1, which stopped getting
   security patches in January 2023. This machine will be online 24/7 holding
   your calendar, email access and personal memory. An unpatched OS is the one
   genuinely bad choice available here.

2. **RAM.** Windows idles around 2GB. Ubuntu Server idles around 400MB. On a
   4-8GB machine that difference is most of your headroom.

3. **The disk.** If it still has the original 5400rpm drive, a clean install is
   the only thing that makes it tolerable. Twelve years of accumulated Windows
   on a spinning disk is genuinely painful.

**Back up first.** Anything on that laptop is gone. Photos, documents, anything.

---

## Part 2 — What I need from you

### API keys — required

| key | where | notes |
|---|---|---|
| `GEMINI_API_KEY` | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | Free tier, no card. **This is the only mandatory one.** |

### API keys — recommended

| key | where | why |
|---|---|---|
| `GROQ_API_KEY` | [console.groq.com](https://console.groq.com) | Free, no card. Different limits to Gemini — when one hits a wall the other is usually fine. This is what makes the fallback chain actually worth having. |

Skip Grok for now. Its free credits may have ended in May 2025 — sources
contradict each other, and it is not worth debugging on day one.

### Google Calendar — do this on your Mac, not the Dell

Needs a browser, so it has to happen on the Mac first:

1. [console.cloud.google.com](https://console.cloud.google.com) → new project "Nova"
2. APIs & Services → Library → enable **Google Calendar API**
3. Credentials → Create → **OAuth client ID** → Application type: **Desktop app**
4. Download the JSON, rename to `credentials.json`, put it in `nova-assistant/`
5. Run `python nova.py` once — a browser opens, approve it, `token.json` appears
6. Copy **both** files to the Dell later

Without this the morning brief has no calendar in it, which is most of its value.

### Accounts

- **Tailscale** — [tailscale.com](https://tailscale.com), free personal tier.
  Sign in with Google. Needed on Dell, Mac, and phone.

### Hardware

- A USB stick, 4GB or larger (it gets erased)
- Ethernet cable if you have one — saves fighting wifi drivers during install
- The Dell's wifi password if you don't

### Things you generate yourself

```bash
# your API token — pick one, use the same on Dell, Mac and phone
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## Part 3 — Installing Ubuntu Server

**Get it:** [ubuntu.com/download/server](https://ubuntu.com/download/server) —
Ubuntu Server 24.04 LTS. Supported until 2029.

Choose **Server**, not Desktop. No GUI means more RAM for Nova and less to
patch. You will only ever reach this machine over SSH.

**Make the USB:** [balena.io/etcher](https://www.balena.io/etcher) — works on Mac.

**Boot from it:** Power on, tap `F12` repeatedly for the Dell boot menu, pick
the USB. If F12 does nothing, `F2` gets you into BIOS where you can change boot
order.

**During install:**
- Erase the whole disk. That is the point.
- Set the hostname to `nova`
- **Check "Install OpenSSH server"** — without it you cannot reach the machine
- Skip every snap it offers

**After first boot:**

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-pip python3-venv git
```

---

## Part 4 — The lid problem

A laptop suspends when you close it. That would defeat the entire purpose.

```bash
sudo nano /etc/systemd/logind.conf
```

Set these three lines (remove the `#` from each):

```
HandleLidSwitch=ignore
HandleLidSwitchDocked=ignore
HandleLidSwitchExternalPower=ignore
```

```bash
sudo systemctl restart systemd-logind
```

Now test it: close the lid, then from your Mac run `ssh nova@<ip>`. If you get
in, you are done. If not, the setting did not take.

**Also worth doing:** the screen will sit on forever burning power for nobody.

```bash
sudo nano /etc/default/grub
# change: GRUB_CMDLINE_LINUX_DEFAULT="quiet splash consoleblank=60"
sudo update-grub
```

---

## Part 5 — Nova on the Dell

```bash
git clone <your-repo> ~/nova        # or scp the folder from your Mac
cd ~/nova
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**Skip the heavy audio packages on the Dell.** Whisper and Coqui TTS will not
run usefully on a Haswell i5, and voice stays on the Mac anyway:

```bash
pip install fastapi uvicorn google-genai requests \
    google-auth google-auth-oauthlib google-api-python-client
```

**Environment** — `nano ~/nova/.env` then source it from `.bashrc`:

```bash
export GEMINI_API_KEY=...
export GROQ_API_KEY=...
export NOVA_API_TOKEN=...              # the one you generated
export NOVA_ROLE=server                # queues Mac-only actions
export NOVA_TIMEZONE=America/Los_Angeles
export NOVA_PROVIDER_ORDER=gemini,groq # no ollama — too slow here
```

`NOVA_ROLE=server` is the important one. It tells Nova she is not on your Mac,
so "open Chrome" gets queued for the agent instead of failing silently.

**Copy your calendar credentials over:**

```bash
scp credentials.json token.json nova@<ip>:~/nova/
```

**Seed memory and check:**

```bash
python seed_memory.py
python doctor.py
```

---

## Part 6 — Keep it running

```bash
sudo nano /etc/systemd/system/nova.service
```

```ini
[Unit]
Description=Nova
After=network-online.target

[Service]
Type=simple
User=nova
WorkingDirectory=/home/nova/nova
EnvironmentFile=/home/nova/nova/.env
ExecStart=/home/nova/nova/venv/bin/python server.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now nova
sudo systemctl status nova
```

`Restart=always` means a crash or a power cut brings Nova back on its own.

---

## Part 7 — Tailscale

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

Follow the login link. Then install Tailscale on your phone and your Mac,
signed into the same account.

Your phone can now reach:

```
http://nova:8765/?t=<your token>
```

Add to Home Screen and it behaves like an app.

**Do not port-forward this.** Tailscale is a private mesh — nothing is publicly
routable. The moment you expose it, that single token is all that stands
between the internet and your calendar.

---

## Part 8 — The Mac side

On your Mac, so queued actions actually run:

```bash
export NOVA_SERVER=http://nova:8765
export NOVA_API_TOKEN=<same token>
python mac_agent.py
```

To have it start automatically, put it in a LaunchAgent — but run it by hand
for a week first and see whether you actually want it always on.

---

## What runs where, when you are done

| | Dell (always on) | Mac (when open) |
|---|---|---|
| Nova brain, memory, tasks | ✓ | |
| Calendar | ✓ | |
| Morning / evening briefs | ✓ | |
| Phone access | ✓ | |
| Voice, wake word, TTS | | ✓ |
| Opening apps, browser | | ✓ via agent |

---

## Still not built

Being straight about the gaps:

- **Voice on the phone.** You can type to Nova from anywhere; you cannot talk
  to her from anywhere. Browser speech APIs would fix this.
- **The UI prototype is not wired up.** `nova-v2-ui-prototype.html` is still a
  mockup with sample data. The phone page in `server.py` is the real one.
- **Excel tracker tool.** Designed for but not written.
- **Email access.** Nova cannot read email yet, so no deadline radar.

---

## Order of operations

1. Get the Gemini key, do the calendar OAuth **on your Mac**
2. Run Nova on your Mac first — confirm it works before touching the Dell
3. Back up the Dell, then wipe it
4. Ubuntu Server, lid fix, Nova, systemd, Tailscale
5. Point your phone at it
6. Run the Mac agent

Do step 2 properly. Debugging Nova and a fresh Linux install at the same time
is how people give up.
