"""End-to-end check against the real adoption API without importing it.

Starts `python -m kit serve` (Track A's CLI) on a spare port as a child process, waits for
/healthz, runs the live contract tests and a digest dry-run, then stops the server.

    notify/.venv/bin/python notify/docs/e2e_live.py [--kit-python adoption-kit/.venv/bin/python]
"""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parents[2]  # adoption-kit/


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kit-python", default=str(KIT_ROOT / ".venv" / "bin" / "python"))
    ap.add_argument("--render", action="store_true", help="also write docs/live-payload.json")
    args = ap.parse_args()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([args.kit_python, "-m", "kit", "serve", "--port", str(port)], cwd=KIT_ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"{base}/healthz", timeout=1) as r:
                    if r.status == 200:
                        break
            except OSError:
                time.sleep(0.25)
        else:
            print("kit server did not start", file=sys.stderr)
            return 1
        env = {**os.environ, "NOTIFY_LIVE_API_BASE": base}
        rc = subprocess.call([sys.executable, "-m", "pytest", "-q", "notify/tests/test_live_contract.py"], cwd=KIT_ROOT, env=env)
        cmd = [sys.executable, "-m", "notify.digest", "--dry-run", "--api-base", base,
               "--dashboard-url", "https://adoption.example.com/"]
        if args.render:
            cmd += ["--out", str(KIT_ROOT / "notify" / "docs" / "live-payload.json")]
        rc2 = subprocess.call(cmd, cwd=KIT_ROOT, stdout=subprocess.DEVNULL)
        print(f"live contract tests exit={rc}, digest dry-run exit={rc2}")
        return rc or rc2
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main())
