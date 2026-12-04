"""
Author: Jacob Wills-Brennan

One-step local start for Timberwick Support, used by easystart.bat (Windows) and
easystart.command (macOS). It can also be run directly:

    python scripts/easystart.py              # set up if needed, then serve on localhost:8000
    python scripts/easystart.py --port 8080
    python scripts/easystart.py --reset      # delete the local database and start fresh
    python scripts/easystart.py --no-browser

Each step is skipped when it is already done, so the second start takes a few seconds:

1. Create a virtual environment in .venv.
2. Install requirements.txt (again only when the file changes).
3. Create .env from .env.example with a freshly generated SECRET_KEY.
4. Create or upgrade the database and load the demo accounts and sample conversations.
5. Start the server, wait until /health answers, and open the browser.

Only the Python standard library is used here, because it runs before anything is installed.
"""

import argparse
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

MIN_PYTHON = (3, 12)
ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
STAMP = VENV / ".easystart-requirements"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
DATABASE_FILES = ("support.db", "support.db-shm", "support.db-wal")
DEMO_ACCOUNTS = (
    ("Customer", "customer@timberwickexample.com", "customer-demo-pass"),
    ("Agent", "agent@timberwickexample.com", "agent-demo-pass"),
    ("Support lead", "lead@timberwickexample.com", "lead-demo-pass"),
)


class StartError(Exception):
    """A problem the person starting the app can fix; shown without a traceback."""


def step(message: str) -> None:
    print(f"\n==> {message}", flush=True)


def run(command: list[str], failure: str) -> None:
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode != 0:
        raise StartError(failure)


def venv_python() -> Path:
    if os.name == "nt":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def venv_works(python: Path) -> bool:
    if not python.exists():
        return False
    check = "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)"
    try:
        return subprocess.run([str(python), "-c", check], capture_output=True).returncode == 0
    except OSError:
        return False


def ensure_venv() -> Path:
    python = venv_python()
    if venv_works(python):
        return python
    if VENV.exists():
        step("Rebuilding the virtual environment (the existing one does not work here)")
        shutil.rmtree(VENV)
    else:
        step("Creating a virtual environment in .venv (first start only)")
    run([sys.executable, "-m", "venv", str(VENV)], "Could not create the virtual environment.")
    return python


def ensure_requirements(python: Path) -> None:
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    if STAMP.exists() and STAMP.read_text().strip() == digest:
        return
    step("Installing dependencies (first start takes a minute or two)")
    run(
        [str(python), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"],
        "Could not update pip. Check your internet connection and try again.",
    )
    run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "-r",
            str(REQUIREMENTS),
        ],
        "Could not install the dependencies. Check your internet connection and try again.",
    )
    STAMP.write_text(digest)


def ensure_env_file() -> None:
    if ENV_FILE.exists():
        return
    step("Creating .env with a new secret key")
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    key = secrets.token_urlsafe(48)
    lines = [f"SECRET_KEY={key}" if line.startswith("SECRET_KEY=") else line for line in lines]
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def reset_database() -> None:
    step("Deleting the local database")
    for name in DATABASE_FILES:
        (ROOT / name).unlink(missing_ok=True)


def seed(python: Path) -> None:
    step("Preparing the database and demo data")
    run(
        [str(python), "-m", "app.seed", "--sample-data-once"],
        "Could not prepare the database. See the error above.",
    )


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def health(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            return json.loads(response.read())
    except (OSError, ValueError):
        return None


def is_timberwick(port: int) -> bool:
    body = health(port)
    return isinstance(body, dict) and "approved_articles" in body


def choose_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        if not port_in_use(port):
            return port
    raise StartError(f"Ports {preferred}-{preferred + 19} are all in use. Close another app.")


def print_banner(url: str) -> None:
    width = 64
    print("\n" + "=" * width)
    print(f"  Timberwick Support is running at  {url}")
    print("=" * width)
    print("  Demo accounts (also listed on the sign-in page):")
    for role, email, password in DEMO_ACCOUNTS:
        print(f"    {role:<13} {email:<34} {password}")
    print(f"\n  API documentation:  {url}/docs")
    print("  Keep this window open while you use the site.")
    print("  Press Ctrl+C (or close this window) to stop the server.")
    print("=" * width + "\n", flush=True)


def announce_when_ready(server: subprocess.Popen, port: int, url: str, open_browser: bool) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline and server.poll() is None:
        if health(port) is not None:
            print_banner(url)
            if open_browser:
                webbrowser.open(url)
            return
        time.sleep(0.5)


def serve(python: Path, port: int, open_browser: bool) -> int:
    url = f"http://localhost:{port}"
    step(f"Starting the server on {url}")
    server = subprocess.Popen(
        [
            str(python),
            "-m",
            "uvicorn",
            "app.main:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
    )
    watcher = threading.Thread(
        target=announce_when_ready, args=(server, port, url, open_browser), daemon=True
    )
    watcher.start()
    try:
        return server.wait()
    except KeyboardInterrupt:
        print("\nStopping the server...", flush=True)
        try:
            return server.wait(timeout=10)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            server.kill()
            return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Set up and start Timberwick Support locally.")
    parser.add_argument("--port", type=int, default=8000, help="preferred port (default 8000)")
    parser.add_argument("--reset", action="store_true", help="delete the local database first")
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser")
    args = parser.parse_args()

    if sys.version_info < MIN_PYTHON:
        raise StartError(
            "Python 3.12 or newer is required (this is Python "
            f"{sys.version_info.major}.{sys.version_info.minor}). "
            "Download it from https://www.python.org/downloads/"
        )
    os.chdir(ROOT)
    print(f"Timberwick Support - easy start (Python {sys.version.split()[0]})")

    if port_in_use(args.port) and is_timberwick(args.port):
        url = f"http://localhost:{args.port}"
        print(f"\nTimberwick Support is already running at {url}. Opening it.")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    python = ensure_venv()
    ensure_requirements(python)
    ensure_env_file()
    if args.reset:
        reset_database()
    seed(python)

    port = choose_port(args.port)
    if port != args.port:
        print(f"\nPort {args.port} is used by another program, so using port {port} instead.")
    return serve(python, port, not args.no_browser)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except StartError as error:
        print(f"\nERROR: {error}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
