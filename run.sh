#!/usr/bin/env bash
# Cass launcher.
#
#   ./run.sh              start Cass and open it in your browser
#   ./run.sh check        is everything working?
#   ./run.sh chat         text only, in the terminal
#   ./run.sh voice        wake word + speech, no browser
#
# Everything else is setup or maintenance — see the usage line at the bottom.
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a; source .env; set +a
else
  echo "⚠️  No .env file. Copy .env.example and fill it in."; exit 1
fi

# Use the venv if there is one, otherwise whatever python is on PATH.
if [ -x "venv/bin/python" ]; then PY="venv/bin/python"; else PY="python3"; fi

TOKEN_HINT="$(grep -aoE '^[[:space:]]*(export[[:space:]]+)?NOVA_API_TOKEN=.*' .env 2>/dev/null \
              | tail -1 | sed -E 's/.*=//; s/^"//; s/"$//' || true)"

case "${1:-start}" in
  # Start Cass. Was called "phone" because it began life as the page your
  # phone would load — but it is the same server that serves your laptop, and
  # naming a thing after one of its clients is how you end up wondering what
  # "./run.sh phone" does on a Mac.
  start|web|phone|serve|up)
    if [ -n "$TOKEN_HINT" ]; then
      URL="http://localhost:${NOVA_PORT:-8765}/?t=${TOKEN_HINT}"
      echo ""
      echo "  Cass:  $URL"
      echo ""
      # Open it signed in. The token lands in a cookie on first load and is
      # scrubbed from the address bar, so this is the one time it appears.
      command -v open >/dev/null && (sleep 2 && open "$URL") &
    fi
    exec "$PY" server.py ;;

  check)  exec "$PY" doctor.py ;;
  chat)   exec "$PY" brain.py ;;            # text only, no mic
  voice)  exec "$PY" nova.py ;;             # full voice loop
  agent)  exec "$PY" mac_agent.py ;;        # drains Mac-only actions
  local)  exec "$PY" ensure_local.py ;;     # make the Ollama floor real
  brief)  exec "$PY" scheduler.py "${2:-morning}" ;;
  seed)   exec "$PY" seed_memory.py ;;
  auth)   exec "$PY" google_auth.py ;;
  pair)   exec "$PY" pair.py ;;             # phone URL + QR code
  permissions|perms)
          exec "$PY" permissions.py ;;      # what macOS is refusing, and why
  changes|whatsnew)
          exec "$PY" changelog.py ;;        # what changed since you last looked
  workshop)
    # camera needs localhost or HTTPS — file:// is blocked by the browser
    echo "  Workshop:  http://localhost:8080/hand_orb.html"
    echo "  Ctrl-C to stop"
    command -v open >/dev/null && (sleep 1 && open "http://localhost:8080/hand_orb.html") &
    exec "$PY" -m http.server 8080 ;;
  *)
    cat <<'EOF'
usage: ./run.sh <command>

  (nothing)  start Cass and open it in your browser
  start      same thing, spelled out
  check      is everything working — providers, tools, memory
  chat       text only, in this terminal
  voice      wake word + speech, no browser

setup and maintenance:
  auth       authorise Google (Calendar, Gmail, Tasks, Contacts, Drive)
  pair       phone URL + QR code
  seed       write your profile into memory
  local      pull and warm the local model
  agent      drain Mac-only actions queued from the phone
  brief      run a briefing now:  ./run.sh brief morning
  workshop   the hand-tracking sandbox
EOF
    exit 1 ;;
esac
