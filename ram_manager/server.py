"""agent-ram-saver — local dashboard server.

Serves the dashboard on http://127.0.0.1:8765 (localhost only), samples
memory stats in the background, and exposes action endpoints protected by
a per-run CSRF token plus Host/Origin checks against DNS rebinding.

Run:  python3 -m ram_manager [--port 8765]
"""
from __future__ import annotations

import argparse
import contextlib
import json
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import __version__, actions, launchd, memstats, orphans

DEFAULT_PORT = 8765
BIND_HOST = "127.0.0.1"
SAMPLE_INTERVAL_SECONDS = 10
HISTORY_MAX_SAMPLES = 360  # one hour at 10s
MAX_BODY_BYTES = 4096

# Slow collectors are cached between dashboard polls. `brew services list`
# alone takes over a second; running it every 5 s would dominate CPU use.
SERVICES_TTL_SECONDS = 30
AGENTS_TTL_SECONDS = 10
ORPHANS_TTL_SECONDS = 10

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_TYPES = {".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8",
                ".html": "text/html; charset=utf-8", ".svg": "image/svg+xml"}
LOCAL_HOSTNAMES = ("127.0.0.1", "localhost")

CSRF_TOKEN = secrets.token_hex(16)

history: deque[dict] = deque(maxlen=HISTORY_MAX_SAMPLES)
history_lock = threading.Lock()


class TTLCache:
    """Memoise a zero-arg collector for `ttl` seconds; thread-safe."""

    def __init__(self, fn: Callable[[], object], ttl: float,
                 errors: tuple[type[Exception], ...], fallback: object):
        self._fn, self._ttl = fn, ttl
        self._errors, self._fallback = errors, fallback
        self._value: object = None
        self._expires = 0.0
        self._lock = threading.Lock()

    def get(self) -> object:
        with self._lock:
            if time.monotonic() >= self._expires:
                try:
                    self._value = self._fn()
                except self._errors:
                    self._value = self._fallback
                self._expires = time.monotonic() + self._ttl
            return self._value

    def invalidate(self) -> None:
        with self._lock:
            self._expires = 0.0


services_cache = TTLCache(actions.list_services, SERVICES_TTL_SECONDS,
                          (actions.ActionError,), [])
agents_cache = TTLCache(launchd.list_agents, AGENTS_TTL_SECONDS,
                        (launchd.LaunchdError,), [])
orphans_cache = TTLCache(orphans.find_clusters, ORPHANS_TTL_SECONDS,
                         (orphans.OrphanError,), [])
ALL_CACHES = (services_cache, agents_cache, orphans_cache)


def sample_once() -> None:
    memory = memstats.get_memory()
    swap = memstats.get_swap()
    pressure = memstats.get_pressure()
    with history_lock:
        history.append({
            "t": int(time.time()),
            "usedBytes": memory["usedBytes"],
            "swapUsedBytes": swap["usedBytes"],
            "pressureLevel": pressure["level"],
        })


def sampler_loop() -> None:
    while True:
        # A transient tool failure just skips this sample; the next tick retries.
        with contextlib.suppress(memstats.CollectorError):
            sample_once()
        time.sleep(SAMPLE_INTERVAL_SECONDS)


def _post_routes(body: dict) -> dict[str, Callable[[], object]]:
    return {
        "/api/kill-group": lambda: actions.kill_group(
            body.get("name", ""), bool(body.get("force", False))),
        "/api/kill-pid": lambda: actions.kill_pid(
            body.get("pid", 0), bool(body.get("force", False))),
        "/api/relaunch-group": lambda: actions.relaunch_group(
            body.get("name", "")),
        "/api/launchd": lambda: launchd.control_agent(
            body.get("label", ""), body.get("action", "")),
        "/api/service": lambda: actions.control_service(
            body.get("name", ""), body.get("action", "")),
        "/api/purge": actions.purge_disk_cache,
        "/api/reap-orphans": lambda: orphans.kill_cluster(
            body.get("id", ""), bool(body.get("keepNewest", False)),
            bool(body.get("force", False))),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = f"agent-ram-saver/{__version__}"

    # -- helpers ----------------------------------------------------------
    @property
    def route(self) -> str:
        return urlsplit(self.path).path

    def _send(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, payload: dict, status: int = 200) -> None:
        self._send(json.dumps(payload).encode(), "application/json", status)

    def _ok(self, data) -> None:
        self._send_json({"ok": True, "data": data, "error": None})

    def _fail(self, message: str, status: int = 400) -> None:
        self._send_json({"ok": False, "data": None, "error": message}, status)

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if length > MAX_BODY_BYTES:
            raise ValueError("request body too large")
        if length <= 0:
            return {}
        parsed = json.loads(self.rfile.read(length).decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}

    def _is_local_host(self, value: str | None) -> bool:
        """True when a Host/Origin value names this server on loopback."""
        if not value:
            return False
        netloc = urlsplit(value).netloc if "://" in value else value
        host, _, port = netloc.rpartition(":")
        if not host:  # no port given
            host, port = netloc, "80"
        port_ok = port == str(self.server.server_address[1])
        return port_ok and host in LOCAL_HOSTNAMES

    def _check_host(self) -> bool:
        # Blocks DNS rebinding: a hostile page whose domain resolves to
        # 127.0.0.1 still sends its own name in the Host header.
        return self._is_local_host(self.headers.get("Host"))

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        return origin is None or self._is_local_host(origin)

    def _check_token(self) -> bool:
        return secrets.compare_digest(
            self.headers.get("X-RAM-Token", ""), CSRF_TOKEN
        )

    # -- routes -----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        if not self._check_host():
            self._fail("forbidden host", 403)
            return
        try:
            route = self.route
            if route in ("/", "/index.html"):
                self._serve_index()
            elif route.startswith("/static/"):
                self._serve_static(route)
            elif route == "/api/stats":
                self._serve_stats()
            else:
                self._fail("not found", 404)
        except Exception as exc:  # top-level guard: never crash the server
            self._fail(f"internal error: {exc}", 500)

    def do_POST(self) -> None:  # noqa: N802
        if not (self._check_host() and self._check_origin()):
            self._fail("forbidden host or origin", 403)
            return
        if not self._check_token():
            self._fail("bad or missing CSRF token", 403)
            return
        try:
            body = self._read_body()
            handler = _post_routes(body).get(self.route)
            if handler is None:
                self._fail("not found", 404)
                return
            result = handler()
            for cache in ALL_CACHES:
                cache.invalidate()
            self._ok(result)
        except (actions.ActionError, launchd.LaunchdError,
                orphans.OrphanError) as exc:
            self._fail(str(exc), 400)
        except json.JSONDecodeError:
            self._fail("request body must be JSON", 400)
        except ValueError as exc:
            self._fail(str(exc), 400)
        except Exception as exc:
            self._fail(f"internal error: {exc}", 500)

    # -- route bodies -----------------------------------------------------
    def _serve_index(self) -> None:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        body = (html.replace("__RAM_TOKEN__", CSRF_TOKEN)
                    .replace("__RAM_VERSION__", __version__)).encode()
        self._send(body, "text/html; charset=utf-8")

    def _serve_static(self, route: str) -> None:
        requested = (STATIC_DIR / route.removeprefix("/static/")).resolve()
        if not requested.is_relative_to(STATIC_DIR) or not requested.is_file():
            self._fail("not found", 404)
            return
        self._send(requested.read_bytes(),
                   STATIC_TYPES.get(requested.suffix, "application/octet-stream"))

    def _serve_stats(self) -> None:
        stats = memstats.get_stats()
        with history_lock:
            stats["history"] = list(history)
        stats["services"] = services_cache.get()
        stats["agents"] = agents_cache.get()
        stats["orphanClusters"] = orphans_cache.get()
        stats["version"] = __version__
        self._ok(stats)

    def log_message(self, fmt: str, *args) -> None:
        pass  # keep the terminal quiet; errors surface via JSON


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="agent-ram-saver", description="Actionable RAM dashboard for macOS")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"port to listen on (default {DEFAULT_PORT})")
    parser.add_argument("--version", action="version",
                        version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    sample_once()
    threading.Thread(target=sampler_loop, daemon=True).start()
    # Warm the slow caches off the request path so the first load is quick.
    for cache in ALL_CACHES:
        threading.Thread(target=cache.get, daemon=True).start()

    server = ThreadingHTTPServer((BIND_HOST, args.port), Handler)
    print(f"agent-ram-saver {__version__} running → http://{BIND_HOST}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
