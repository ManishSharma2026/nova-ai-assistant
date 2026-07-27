import os
import sys
import time
import signal
import webbrowser
import subprocess

BASE_DIR      = os.path.expanduser("~/nova-assistant")
DASHBOARD_DIR = os.path.join(BASE_DIR, "nova-dashboard")
DASHBOARD_URL = "http://localhost:5173"

processes = []
_shutdown_called = False


def shutdown():
    global _shutdown_called
    if _shutdown_called:
        return
    _shutdown_called = True

    print("\nShutting down Nova system...")

    for process in processes:
        try:
            process.terminate()
        except Exception:
            pass

    # Give processes a moment to exit cleanly before forcing
    for process in processes:
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()

    print("Nova stopped.")


def handle_signal(sig, frame):
    shutdown()
    sys.exit(0)


def start_dashboard():
    print("Starting Nova dashboard...")

    dashboard = subprocess.Popen(
        ["npm", "run", "dev"],
        cwd=DASHBOARD_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    processes.append(dashboard)

    # Wait for Vite to be ready before opening browser
    time.sleep(3)
    webbrowser.open(DASHBOARD_URL)
    print(f"Dashboard open at {DASHBOARD_URL}")


def start_nova():
    print("Starting Nova voice assistant...")

    nova = subprocess.Popen(
        [sys.executable, "nova.py"],
        cwd=BASE_DIR
    )
    processes.append(nova)
    nova.wait()


if __name__ == "__main__":
    signal.signal(signal.SIGINT,  handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        start_dashboard()
        start_nova()
    finally:
        shutdown()