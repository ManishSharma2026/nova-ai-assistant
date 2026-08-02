# Nova v2 — Architecture & Build Plan

**Goal:** Nova reachable from anywhere, only by me, able to plan my day and do real work — while keeping the parts of v1 that already work.

---

## 1. Where v1 actually stands

Honest inventory, after reading every file.

| File | Lines | State |
|---|---|---|
| `voice_input.py` | ~330 | **Strong.** Adaptive noise thresholds, rolling pre-speech buffer, silence detection. Keep nearly as-is. |
| `calendar_service.py` | ~365 | **Works.** Google OAuth, list/create events, regex NL time parsing. Keep. |
| `nova.py` | ~950 | **Mixed.** Good command router and TTS. Brain (Ollama) and dashboard bridge get replaced. |
| `nova-dashboard/` | React 19 + Vite 8 | **Orb is excellent.** Surrounding layout is a read-only dashboard with hardcoded data. |

### Bugs found and fixed in this pass

1. **`dashboard_state` was never assigned.** Read at line 97, mutated throughout `update_dashboard_status()`, but no initializer existed. `run_nova()` → `ensure_dashboard_files()` has no try/except, so this raised `NameError` on every launch. *Fixed — and wired in `load_saved_theme()`, which was defined but never called, so theme persistence now works.*

2. **`sync_calendar_agenda` was never defined.** Called 3× (lines 490, 516, 817), absent from both modules. Two call sites sat inside `try/except`, so it failed silently — this is why calendar always answered *"I could not read your calendar right now."* Not an OAuth problem. *Fixed: `list_events_for_day` → `write_agenda_file` → return events.*

3. **`.gitignore` had no rule for `credentials.json` / `token.json`.** Nothing tracked yet, but one `git add -A` would have committed Google OAuth secrets. *Fixed.*

### Known issues not yet addressed

- **Wake-word loop is the responsiveness bottleneck.** Full Whisper transcription runs on every 2.6s chunk; on CPU that's ~0.5–2s each, and Nova is *deaf during transcription*. Real window where "Nova" is missed. → openWakeWord (decided).
- **Dashboard shows fabricated data.** `"Ollama / LLaMA3"`, `"Coqui TTS"`, `"78% Context Used"` are hardcoded in `App.jsx`. The first two are true today but silently lie after the Gemini switch. The 78% measures nothing.
- **`temp.wav` (320KB)** left in repo root.

---

## 2. The core constraint

Two requirements pull in opposite directions:

- *"Use it anywhere"* → must live on the internet
- *"Fill my Excel tracker, open my apps"* → must run on my Mac

Neither side can be dropped. So Nova splits in two, and the **action queue** is the seam.

```
   Phone / any laptop
          │  HTTPS
          ▼
   ┌─────────────────┐
   │  NOVA BRAIN     │   Cloud Run · always on · scales to zero
   │  intent → plan  │
   └────────┬────────┘
            │ writes action docs
            ▼
   ┌─────────────────┐
   │   FIRESTORE     │   state · queue · realtime listeners
   └────────┬────────┘
            │ realtime listener (outbound only)
            ▼
   ┌─────────────────┐
   │  NOVA AGENT     │   my Mac · Whisper · TTS · Excel · app control
   └─────────────────┘
```

**Why the queue matters:** Mac asleep? Actions queue and drain on wake. Phone-only request? Brain answers directly, never touches the queue.

**Why Firestore listeners instead of polling:** the agent holds an *outbound* connection. No open ports, no port forwarding, no Tailscale, works behind any NAT or coffee-shop wifi. This is the piece that makes "anywhere" actually work.

---

## 3. Stack decision

You asked "Excel or Firebase — whatever is better." **Firebase**, and the margin is large.

### Free tier vs. actual single-user need

| Resource | Spark (free) | My realistic use | Headroom |
|---|---|---|---|
| Firestore reads | 50,000 / day | ~500 / day | **100×** |
| Firestore writes | 20,000 / day | ~200 / day | **100×** |
| Auth | 50,000 MAU | 1 | — |
| Hosting | 10 GB | < 50 MB | — |

One user cannot exhaust this. Compare the alternatives:

- **Render** — free tier exists but spins down after 15 min idle, ~1 min cold start. Fatal for a voice assistant.
- **Railway** — no free tier; ~$5–9/mo realistically.
- **Fly.io** — no free tier in 2026 (trial is 2 VM-hours or 7 days).

Firebase also solves auth almost for free, which matters more than it sounds.

### "Only I am allowed to use it"

Firebase Auth (Google sign-in) + a hard UID allowlist in Firestore security rules:

```javascript
rules_version = '2';
service cloud.firestore {
  match /databases/{db}/documents {
    match /{document=**} {
      allow read, write: if request.auth != null
        && request.auth.uid == "MY_UID_HERE";
    }
  }
}
```

Enforced server-side by Google. Even with the URL and a valid Google account, nobody else gets a single byte. Same Google account already authorizing Calendar — one consent screen.

### Excel is not gone

Firestore is the source of truth; Excel becomes an **export**, not the database. `openpyxl` regenerates a formatted `.xlsx` on demand. Best of both: log a job from my phone on the bus, still hand someone a spreadsheet.

Keeping the live `.xlsx` as the store would have made "log from phone" impossible and risked corruption on concurrent writes.

---

## 4. Model layer

Decision: **provider abstraction, Gemini behind it.**

```python
class LLMProvider(Protocol):
    def complete(self, messages: list[Msg], tools: list[Tool]) -> Response: ...

# providers/gemini.py · providers/claude.py · providers/ollama.py
# selected by NOVA_LLM_PROVIDER env var
```

Roughly an hour of work that prevents a rewrite. Two things make it worth more than it looks:

**Free-tier limits are real and unstable.** Google does not publish a free-tier table anymore — limits are per-project in AI Studio, and the docs state plainly that *"specified rate limits are not guaranteed."* Google cut free quotas substantially in Dec 2025. Third-party reports for early 2026 put Gemini 2.5 Flash near 10 RPM / 250 requests per day. Workable for one person, but not something to hard-code against.

**Free-tier prompts may be used to train Google's models.** Paid tier is excluded from product improvement; free tier is not. For calendar and job-tracker content that's a judgment call — but it should be a deliberate one. The abstraction makes moving a one-line change.

**Routing to stay inside limits:** cheap deterministic work (parsing a job page, formatting a row) shouldn't burn brain calls. Route those to Flash-Lite or plain Python; save the strong model for planning and drafting.

---

## 5. Build order

Each phase leaves Nova working. No big-bang cutover.

### Phase 0 — Stabilize v1 *(mostly done)*
- [x] Fix `dashboard_state` NameError
- [x] Implement `sync_calendar_agenda`
- [x] Harden `.gitignore`
- [ ] Swap wake word to openWakeWord
- [ ] Delete `temp.wav`

### Phase 1 — Extract the brain
- [ ] `providers/` abstraction; Gemini implementation
- [ ] Replace `think_streaming()`'s Ollama call
- [ ] Convert the `if/elif` router into declarative tool definitions
- [ ] Keep everything local — no cloud yet

*Nova now runs on Gemini, still on the Mac.*

### Phase 2 — Cloud brain
- [ ] Firebase project, Auth, UID allowlist rules
- [ ] Brain on Cloud Run: intent → plan → tool calls
- [ ] Firestore schema: `tasks`, `applications`, `actions`, `memory`
- [ ] Mac agent subscribes to `actions` via realtime listener

*Nova is reachable from anywhere. Mac executes local actions.*

### Phase 3 — PWA
- [ ] Rebuild dashboard as installable PWA (see §7)
- [ ] Orb driven by real backend state, not polled JSON
- [ ] Command bar as primary surface
- [ ] Delete every hardcoded stat

### Phase 4 — Automations
- [ ] Job capture, daily planner, follow-up nudges (see §6)

---

## 6. Automations

### Confirmed

**1. Job capture** — *"Nova, log this."* Grabs active tab URL, scrapes company / role / location, appends to Firestore, stamps the date. Excel export stays in sync.
> *Design note: capturing the URL is trivial; parsing arbitrary job pages is not. Every board has different markup, many render client-side. Expect ~80% auto-fill with a confirm-before-write step, not 100% silent capture.*

**2. Daily planner** — morning brief (calendar, top 3, due today); evening review (what slipped, replan tomorrow). Calendar plumbing already exists.

**3. Follow-up nudges** — tracks days-since-applied, surfaces anything at the 7-day mark, drafts the follow-up.

### Proposed

**4. Interview prep pack** — interview hits the calendar → 24h before, Nova assembles company news, the original JD, applied date, and prior notes into one card. High value, entirely automatic, and it uses data Nova already holds.

**5. Weekly scorecard** — applications sent, response rate, which sources actually convert. Turns the tracker from a log into feedback. *This one changes behavior* — it tells you where to stop spending time.

**6. Stale sweep** — auto-flag applications with no response after 30 days so the pipeline reflects reality instead of accumulating dead rows.

**7. Voice memo inbox** — speak a thought from the phone, Nova files it as task / idea / note. No UI, no friction. The feature most likely to get daily use.

**8. Meeting notes → tasks** — paste or dictate notes, Nova extracts action items into the task list.

**9. Context handoff** — end of day, Nova writes "where you left off" so tomorrow's brief starts warm instead of cold.

---

## 7. UI/UX direction

See `nova-v2-ui-prototype.html` for the interactive version.

The orb carries forward — it's the strongest thing in v1 and the part that reads as JARVIS. What changes is everything around it.

**Four principles:**

1. **Command-first, not dashboard-first.** JARVIS isn't a dashboard you read; it's something you talk to. v1 has no input at all — the command bar becomes the permanent center of gravity.

2. **Mobile is the real target.** A three-column desktop grid can't collapse to a phone. Redesigned as one column that *expands* to three, orb scaling from hero to compact header.

3. **No fabricated data.** Every number is real or absent. The 78% ring goes.

4. **Confirm before acting.** Any write — a tracker row, an email — shows a preview card with Confirm / Edit. This is the whole difference between a demo and something you trust with your job search.

**New surface v1 lacks:** the action queue. When the Mac is asleep, you need to see *"2 actions waiting for your Mac"* — otherwise queued work is invisible and Nova feels broken.

---

## 8. Cost

| Item | Cost |
|---|---|
| Firebase (Auth, Firestore, Hosting) | **$0** |
| Cloud Run | **$0** at this volume (scales to zero) |
| Gemini API | **$0** free tier |
| Whisper + Coqui TTS | **$0** local |
| Domain *(optional)* | ~$12/yr |
| **Total** | **~$0/mo** |

If free-tier limits bite or the training-data policy becomes a concern, moving to paid Gemini is one env var and roughly $2–5/mo at personal volume.

---

## 9. Durability — Cass must not be losable

**Standing requirement, applies to every future change.** Manish raised this
directly: the assistant and everything that makes him *his* must survive
accidents, hardware failure, and time.

Nothing is literally undeletable — if every copy is destroyed it is gone. The
achievable goal is that **no single mistake or failure can lose him**, which is
a different and reachable bar.

### What must survive, in order of how irreplaceable it is

| Asset | Where it lives | If lost |
|---|---|---|
| **LoRA adapter** (once trained) | `train/adapters/` | **Gone forever.** Exists nowhere else on earth. Cannot be re-derived without the original dataset. |
| **Memory** (`nova_memory.json`) | repo root, gitignored | Years of accumulated facts and episodes. Also the training corpus. |
| **Persona + character** | `nova_persona.md`, `nova_character.md` | Rewritable, but a real loss of tuning |
| **`.env`** | repo root, gitignored | Keys are reissuable; annoying, not fatal |
| **Base model weights** | `~/.ollama/models` | Re-downloadable while Qwen is published — but see below |
| **Code** | GitHub | Already safe |

The top two are the whole problem. Everything protecting them is currently a
single copy on one laptop, and every one of them is gitignored precisely so it
*cannot* be saved by the mechanism that saves the code.

### Rules for future work

1. **Anything gitignored needs a second home.** The gitignore is right — that
   data must not be public — but "not in git" currently means "one copy".
2. **Encrypted, versioned, off-machine.** Versioned matters more than it
   sounds: corruption that syncs is still corruption. Point-in-time recovery,
   not just a mirror.
3. **Restore must be tested, not assumed.** A backup nobody has restored is a
   hypothesis. Target: one command rebuilds Cass on a clean machine.
4. **Keep the base weights too.** Apache 2.0 means the published copy cannot
   be retracted, but a fine-tune is bound to the exact base it was trained
   against. Losing the base can strand the adapter.
5. **Backups multiply exposure.** More copies of memory is more surface, and
   this is the assistant that is meant to be unbreachable. Encrypt at rest,
   key held separately from the backup.

### Not yet built

Deliberately deferred — noted so it does not get lost:

- `backup.py` — encrypted snapshot of memory, persona, adapter, `.env`
- Scheduled daily local snapshot + weekly off-machine copy
- `restore.py` and a documented bare-metal recovery drill
- Multi-device presence (Mac, Dell, cloud) so no one machine is the assistant

## 10. Where things stand — 31 July 2026

Read this first if you are picking the project up cold.

### Working

- **Cass** — named, male, character in `nova_character.md`, background included
- **qwen2.5:7b local-first.** Tries local for everything except drafting;
  escalates to cloud only on real failure. `"ask Gemini"` / `"stay local"`
  override. Every escalation is logged as weighted training data.
- **Gemini ladder sorts by free QUOTA, not capability** — the newest flash
  model allows ~20 requests/day, flash-lite ~1,000.
- **50 tools.** Calendar, Gmail, Sheets, Tasks, Contacts, Drive, location,
  travel times, files, shell, screen OCR, clipboard, windows, media, and
  `control_mac` (general AppleScript — drives any scriptable app).
- **Tool router** cuts ~78% of tool tokens, fails open on anything it does
  not recognise.
- **backup.py** — AES-256 encrypted snapshot, safe to commit.
- **permissions.py** — detects which HOST APP macOS attributes requests to
  (VS Code vs Terminal), and tests capabilities end to end rather than
  trusting the permission flag.

### Not finished — in priority order

1. **Interactive confirmation is NOT wired.** `guard.Session` runs with
   `confirm=None`, so consequential tools — `run_command`, `control_mac`,
   `trash_file`, `send_message` — execute without asking. Taint tracking and
   the audit log ARE live. This is the largest open gap: the confirmation
   layer is the one described everywhere else as "the layer that actually
   holds", and it currently does not exist in the running system. It needs a
   browser prompt that blocks until answered, plus a matching path in
   `server.py`.

2. **Fine-tuning.** Threshold ~150-200 clean real exchanges; check with
   `python3 -c "import sys;sys.path.insert(0,'train');from build_dataset import load_real;print(len(load_real()))"`.
   Escalated turns are weighted 3x.

3. **Tailscale + phone.** `./run.sh pair` is written and untested.

4. **Durability (section 9)** — `backup.py` exists, the schedule and a tested
   restore drill do not.

### Bugs worth not reintroducing

- Tool results must NOT persist in history across turns — the model reads
  them as "already done" and silently refuses to repeat an action.
- `player state as string` is unreliable on recent macOS; compare inside
  AppleScript instead.
- macOS attributes permissions to the host app. Running from VS Code's
  terminal means VS Code needs the grant, and it only takes effect after a
  full quit and relaunch.
- Never report success from `osascript` exit code alone — it exits 0 while
  doing nothing. Read the state back.
- Anything gitignored has exactly one copy. `.bak` files of memory nearly
  got committed.

## Open questions

- **Mac agent lifecycle** — always-on launchd daemon, or manual start? Affects how much "anywhere" actually delivers.
- **Voice on phone** — browser Web Speech API (free, instant, decent) vs. Whisper in the cloud (better, costs money). Suggest starting with Web Speech.
- **Tracker schema** — need the current column headers to design the Firestore doc shape and match the Excel export.
