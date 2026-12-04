"""
Author: Jacob Wills-Brennan

Performance benchmark for the chat API.

Sends real, concurrent HTTP requests through the full stack (auth, AI pipeline, database
writes, ticket creation) and reports latency percentiles and throughput. By default it starts
the app with uvicorn on a free local port and a temporary SQLite database, so it needs no
running server:

    python scripts/benchmark.py                       # 300 requests, 8 concurrent clients
    python scripts/benchmark.py --requests 1000 --concurrency 16
    python scripts/benchmark.py --url http://localhost:8000 --email customer@... --password ...
    python scripts/benchmark.py --markdown            # table for the CI job summary

Results are also written to benchmark-results.json. Targets from our test plan: chat p95
under 1 second and no failed requests.
"""

import argparse
import json
import statistics
import sys
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

QUESTIONS = (
    "How long do refunds take?",
    "Do you price match?",
    "What size backpack do I need?",
    "Can I return boots I already wore outside?",
    "When will TW-10482 arrive?",
    "How many rewards points do I have?",
    "Do you ship to Canada?",
    "Do you sell kayaks?",  # escalates: exercises ticket creation
    "hello",
    "Is my broken tent zipper covered by the warranty?",
)
P95_TARGET_MS = 1000.0


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(fraction * (len(ordered) - 1)))]


class HttpTarget:
    """A running server, for example the Docker image or a staging deployment."""

    def __init__(self, url: str, concurrency: int = 8) -> None:
        import httpx

        limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
        self._client = httpx.Client(base_url=url, timeout=30, limits=limits)

    def post(self, path: str, json_body: dict, headers: dict | None = None):
        return self._client.post(path, json=json_body, headers=headers or {})

    def close(self) -> None:
        self._client.close()


class LocalServerTarget(HttpTarget):
    """Starts the real app with uvicorn on a free local port and a temporary SQLite file."""

    def __init__(self, concurrency: int) -> None:
        import socket

        import uvicorn

        from app.config import RateLimit, load_settings
        from app.main import create_app
        from app.seed import seed_demo_users

        self._tmp = tempfile.TemporaryDirectory()
        settings = replace(
            load_settings(),
            app_env="test",
            database_url=f"sqlite:///{Path(self._tmp.name) / 'bench.db'}",
            confidence_threshold=0.60,
            ai_reply_mode="extractive",
            chat_rate_limit=RateLimit(1_000_000, 60),
            login_rate_limit=RateLimit(1_000_000, 60),
        )
        self.app = create_app(settings)
        with self.app.state.session_factory() as session:
            seed_demo_users(session)

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        config = uvicorn.Config(self.app, host="127.0.0.1", port=port, log_level="warning")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 20
        while not self._server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("The benchmark server did not start.")
            time.sleep(0.05)
        super().__init__(f"http://127.0.0.1:{port}", concurrency)

    def close(self) -> None:
        super().close()
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._tmp.cleanup()


def server_ms(response) -> float | None:
    timing = response.headers.get("Server-Timing", "")
    if "dur=" in timing:
        return float(timing.split("dur=")[1].split(",")[0])
    return None


def run(target, email: str, password: str, requests: int, concurrency: int) -> dict:
    login = target.post("/api/v1/auth/login", {"email": email, "password": password})
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    client_ms: list[float] = []
    server_side: list[float] = []
    errors = 0
    escalations = 0
    lock = threading.Lock()

    def one(index: int) -> None:
        nonlocal errors, escalations
        body = {
            "message": QUESTIONS[index % len(QUESTIONS)],
            "client_request_id": str(uuid.uuid4()),
        }
        started = time.perf_counter()
        response = target.post("/api/v1/chat/messages", body, headers)
        elapsed = (time.perf_counter() - started) * 1000
        with lock:
            if response.status_code != 200:
                errors += 1
                return
            client_ms.append(elapsed)
            measured = server_ms(response)
            if measured is not None:
                server_side.append(measured)
            escalations += bool(response.json()["escalated"])

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(one, range(requests)))
    wall = time.perf_counter() - started

    timings = server_side or client_ms
    return {
        "requests": requests,
        "concurrency": concurrency,
        "errors": errors,
        "escalated": escalations,
        "throughput_rps": round(len(client_ms) / wall, 1),
        "server_ms": {
            "p50": round(statistics.median(timings), 2),
            "p95": round(percentile(timings, 0.95), 2),
            "p99": round(percentile(timings, 0.99), 2),
            "max": round(max(timings), 2),
        },
        "client_ms": {
            "p50": round(statistics.median(client_ms), 2),
            "p95": round(percentile(client_ms, 0.95), 2),
        },
        "p95_target_ms": P95_TARGET_MS,
        "passed": errors == 0 and percentile(timings, 0.95) < P95_TARGET_MS,
    }


def to_markdown(results: dict) -> str:
    s = results["server_ms"]
    status = "PASS" if results["passed"] else "FAIL"
    return "\n".join(
        [
            "## Chat API benchmark",
            "",
            f"{results['requests']} chat requests, {results['concurrency']} concurrent clients, "
            "full stack (auth, AI, database, tickets).",
            "",
            "| Metric | Result |",
            "| --- | --- |",
            f"| Server time p50 / p95 / p99 | {s['p50']} / {s['p95']} / {s['p99']} ms |",
            f"| Slowest request | {s['max']} ms |",
            f"| Throughput | {results['throughput_rps']} requests/s |",
            f"| Errors | {results['errors']} |",
            f"| Escalated to an agent | {results['escalated']} |",
            f"| Target (p95 < {results['p95_target_ms']:.0f} ms, no errors) | {status} |",
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark the Timberwick Support chat API.")
    parser.add_argument("--requests", type=int, default=300)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--url", help="benchmark a running server instead of an in-process app")
    parser.add_argument("--email", default="customer@timberwickexample.com")
    parser.add_argument("--password", default="customer-demo-pass")
    parser.add_argument("--markdown", action="store_true", help="print a Markdown table")
    parser.add_argument("--output", default="benchmark-results.json")
    args = parser.parse_args()

    if args.url:
        target = HttpTarget(args.url, args.concurrency)
    else:
        target = LocalServerTarget(args.concurrency)
    try:
        results = run(target, args.email, args.password, args.requests, args.concurrency)
    finally:
        target.close()

    Path(args.output).write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(to_markdown(results) if args.markdown else json.dumps(results, indent=2))
    return 0 if results["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
