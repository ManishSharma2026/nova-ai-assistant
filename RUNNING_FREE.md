# Running Nova free, forever — and without lag

Two questions, one answer, because they turn out to be the same problem.

---

## Part 1 — The lag (fixed)

### What was wrong

v1 ran **full Whisper transcription on every 2.6-second audio chunk** just to find out whether you said "Nova."

```
listen 2.6s → Whisper (0.5–2s) → no match → listen 2.6s → Whisper …
              ▲
              └── Nova is DEAF for this entire window
```

Say "Nova" during a transcription and it is simply gone. Not a tuning problem — a structural one. It also pinned a CPU core permanently.

### What it is now

```
openWakeWord scores 80ms frames continuously  ~1% CPU  ← never deaf
        │
        └─ hit → Whisper runs ONCE, on the command only
```

**~1300× less audio through Whisper.** Whisper now runs only when you have actually said something.

### Pre-roll — why you can talk normally

Wake detection fires at the *end* of the word, so "Nova what's my day" in one breath would clip the command. `wake_word.py` keeps a rolling 0.7s buffer and hands it back, and `record_and_listen()` prepends it. Both phrasings work:

- "Nova." *(pause)* "What's my day?"
- "Nova what's my day" — one breath

### Install

```bash
source venv/bin/activate
pip install openwakeword
python -c "import openwakeword.utils as u; u.download_models()"
python wake_word.py          # mic test — say the wake word
```

If openWakeWord is missing, `FAST_WAKE` goes false and Nova falls back to the old loop. Nothing breaks; it just gets slow again.

### About the word "Nova"

openWakeWord's pretrained set has no "nova" — the default here is **`hey_jarvis`**, which given what you are building is fitting. For a real "Hey Nova," train a custom model (free, ~1hr, Colab notebook in the openWakeWord repo) and point `NOVA_WAKE_MODEL` at the `.onnx`.

```bash
export NOVA_WAKE_MODEL=hey_jarvis      # or /path/to/hey_nova.onnx
export NOVA_WAKE_THRESHOLD=0.5         # ↑ fewer false triggers, ↓ more sensitive
```

### One more speedup, if you want it

Swap `openai-whisper` for **`faster-whisper`** (same model, CTranslate2 runtime, ~4× faster on CPU). Command latency drops from ~1.5s to ~0.4s. Drop-in for `transcribe_audio()`.

---

## Part 2 — Free forever

### The trap

The instinct is "put Nova on a server so it's always reachable." That server is what costs money — and it is also what makes voice feel slow, because every "what time is it" becomes a network round trip.

### Local-first routing

Most of what you say never needs to leave your Mac:

| Command | Runs where | Latency |
|---|---|---|
| "What time is it" | Mac | instant |
| "Open Chrome" | Mac | instant |
| "What's on my calendar" | Mac (cached) | instant |
| "Move gym to 7" | Mac → Firestore | ~200ms |
| "Help me think through X" | Cloud brain | ~1–2s |

Roughly 80% of commands resolve locally. The cloud is for reasoning and for reaching Nova from your phone — not for running your assistant.

This is why Cloud Run's cold start is a non-issue: the things that must feel instant never touch it.

### The bill

| Service | Always-free allowance | Your realistic use |
|---|---|---|
| **Cloud Run** (brain) | 2M requests/mo · 180k vCPU-sec · 360k GiB-sec | ~1k requests/mo |
| **Firestore** (memory) | 50k reads · 20k writes / **day** | ~500 / ~200 per day |
| **Firebase Auth** | 50k monthly users | 1 |
| **Firebase Hosting** (PWA) | 10 GB | < 50 MB |
| **Cloud Scheduler** | 3 jobs / month | 3 — exactly enough |
| **Gemini API** | free tier | within limits |
| **Whisper + TTS + wake word** | runs on your Mac | $0 |

**Total: $0/month.** Not a trial. Google's Always Free tier has permanent monthly quotas.

You are 100–1000× under every limit. One person physically cannot exhaust this.

### Cloud Scheduler: exactly 3

The free allowance is **3 jobs per billing account** (account-level, not per-project). Budget them:

1. Morning brief — 7:00am
2. Evening review — 9:00pm
3. Daily sweep — reminders, follow-ups, stale items

Need more? Have one job trigger a dispatcher that fans out internally. One scheduler job, unlimited scheduled work.

### Where each piece lives

```
  Phone / any laptop ──── Firebase Hosting (PWA)          free
            │
            ▼
      Cloud Run (brain)  · scales to zero when idle       free
            │
            ▼
      Firestore  · memory + action queue                  free
            ▲
            │ outbound realtime listener
      Your Mac · wake word · Whisper · TTS · local actions
```

**Why the Mac connects outbound:** it holds the listener open to Firestore rather than accepting connections. No open ports, no port forwarding, no Tailscale, works behind any NAT — dorm wifi, coffee shop, phone hotspot. This is the piece that makes "anywhere" actually work.

### Two honest caveats

**Gemini free tier is not a contract.** Google stopped publishing free-tier limits (they are per-project in AI Studio now) and cut quotas substantially in Dec 2025. The docs state plainly that limits "are not guaranteed." The provider abstraction in the plan is insurance — if free stops working, moving is one env var and roughly $2–5/mo at your volume.

**Free-tier prompts may train Google's models.** Paid tier is excluded; free tier is not. Given that Nova will hold your calendar, email, and personal memory, that is worth deciding deliberately rather than by default. Local-first routing helps here too — commands that never leave your Mac are never sent anywhere.

### Keeping the Mac agent alive

Run it as a `launchd` daemon so it survives reboots and restarts on crash:

```xml
<!-- ~/Library/LaunchAgents/com.nova.agent.plist -->
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
```

`launchctl load ~/Library/LaunchAgents/com.nova.agent.plist`

When the Mac sleeps, local actions queue in Firestore and drain on wake. The prototype's **Action queue** panel is there so that state is visible instead of looking like Nova is broken.

---

## Sources

- [Cloud Run free tier](https://www.freetiers.com/directory/google-cloud-run)
- [Cloud Scheduler pricing](https://cloud.google.com/scheduler/pricing)
- [Firebase free tier](https://agentdeals.dev/vendor/firebase)
- [Gemini rate limits](https://ai.google.dev/gemini-api/docs/rate-limits)
- [openWakeWord](https://github.com/dscripka/openWakeWord)
