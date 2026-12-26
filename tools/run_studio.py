#!/usr/bin/env python3
"""Start FE8 Hack Studio: the API server plus the Vite frontend. Ctrl+C stops both.

    python tools/run_studio.py [--port 5173] [--api-port 8765] [--no-open]

Needs Node.js (npm) and the clean FE8 US ROM (FE8_US_ROM). Runs `npm install`
in studio/ when dependencies are missing.
"""
import argparse
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STUDIO = ROOT / "studio"


def stop(process):
    """Stop a child and everything it started (npm runs node under a shell on Windows)."""
    if process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        process.terminate()
    process.wait(10)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=5173, help="frontend port")
    parser.add_argument("--api-port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        print("error: npm not found; install Node.js", file=sys.stderr)
        return 1
    if not (STUDIO / "node_modules/@thenick775/mgba-wasm").is_dir():
        subprocess.run([npm, "install"], cwd=STUDIO, check=True)

    env = dict(os.environ, FE8_API_PORT=str(args.api_port))
    children = []
    try:
        children.append(subprocess.Popen(
            [sys.executable, ROOT / "server/app.py", "--port", str(args.api_port)]))
        children.append(subprocess.Popen(
            [npm, "run", "dev", "--", "--port", str(args.port), "--strictPort"], cwd=STUDIO, env=env))
        url = f"http://localhost:{args.port}/"
        print(f"FE8 Hack Studio: {url}", flush=True)
        if not args.no_open:
            opener = threading.Timer(2, webbrowser.open, [url])
            opener.daemon = True
            opener.start()
        while True:
            for child in children:
                try:
                    return child.wait(0.5)  # one half exiting ends the session
                except subprocess.TimeoutExpired:
                    pass
    except KeyboardInterrupt:
        return 0
    finally:
        for child in children:
            stop(child)


if __name__ == "__main__":
    sys.exit(main())
