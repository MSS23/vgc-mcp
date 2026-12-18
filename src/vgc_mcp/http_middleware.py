"""Pure-ASGI middleware for the hosted HTTP transport.

Implemented as raw ASGI (not Starlette's ``BaseHTTPMiddleware``) because the
``/mcp`` and ``/sse`` endpoints stream responses — ``BaseHTTPMiddleware``
buffers the full response body and would break streaming.

Both middlewares are **opt-in via environment variables** so the default
(local / current hosted) behavior is unchanged:

- ``VGC_MCP_API_KEY`` — when set, require ``Authorization: Bearer <key>`` on
  MCP endpoints. Unset ⇒ no auth (local dev, backward compatible).
- ``VGC_MCP_RATE_LIMIT`` — max requests per IP per window (default window 60s).
  Unset or ``0`` ⇒ no rate limiting.
"""

from __future__ import annotations

import hmac
import time
from collections import defaultdict
from threading import Lock
from typing import Any, Awaitable, Callable, Iterable

from vgc_mcp_core.state.session_registry import RESCUED_SCOPE_KEY, session_state_refused

Scope = dict
Receive = Callable[[], Awaitable[dict]]
Send = Callable[[dict], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


async def _send_json(send: Send, status: int, payload: dict) -> None:
    import json

    body = json.dumps(payload).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BearerAuthMiddleware:
    """Require a bearer token on protected paths when an API key is configured.

    Exempt paths (health/root) and CORS preflight (``OPTIONS``) always pass so
    monitoring and browser preflight keep working.
    """

    def __init__(
        self,
        app: ASGIApp,
        api_key: str | None,
        exempt_paths: Iterable[str] = ("/", "/health"),
    ) -> None:
        self.app = app
        self.api_key = api_key or None
        self.exempt_paths = set(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.api_key is None:
            return await self.app(scope, receive, send)
        if scope.get("method") == "OPTIONS" or scope.get("path") in self.exempt_paths:
            return await self.app(scope, receive, send)

        headers = dict(scope.get("headers") or [])
        provided = headers.get(b"authorization", b"")
        expected = f"Bearer {self.api_key}".encode()
        # Constant-time bytes compare: no timing leak, no decode errors on junk headers.
        if hmac.compare_digest(provided, expected):
            return await self.app(scope, receive, send)

        await _send_json(
            send,
            401,
            {"error": "unauthorized", "detail": "Missing or invalid bearer token."},
        )


class RateLimitMiddleware:
    """Fixed-window per-IP rate limiter.

    ``limit`` requests per ``window`` seconds per client IP. ``limit <= 0``
    disables it. Exempt paths (health/root) are never limited so monitoring
    can't be throttled.
    """

    def __init__(
        self,
        app: ASGIApp,
        limit: int,
        window: float = 60.0,
        exempt_paths: Iterable[str] = ("/", "/health"),
        trusted_proxy_hops: int = 1,
    ) -> None:
        self.app = app
        self.limit = limit
        self.window = window
        self.trusted_proxy_hops = max(0, trusted_proxy_hops)
        self.exempt_paths = set(exempt_paths)
        self._lock = Lock()
        # ip -> (window_start, count)
        self._buckets: dict[str, tuple[float, int]] = defaultdict(lambda: (0.0, 0))

    def _client_ip(self, scope: Scope) -> str:
        """Return the client address as seen by the last trusted proxy.

        The client controls everything it sends in X-Forwarded-For, so the
        leftmost entry can be rotated to dodge the limit. Each proxy appends
        the address it received the request from, so with N trusted proxies
        the Nth entry from the right is the first one the client cannot forge.
        ``trusted_proxy_hops=0`` ignores the header and uses the socket peer.
        """
        client = scope.get("client")
        peer = client[0] if client else "unknown"
        if self.trusted_proxy_hops == 0:
            return peer
        headers = dict(scope.get("headers") or [])
        xff = headers.get(b"x-forwarded-for")
        if not xff:
            return peer
        hops = [h.strip() for h in xff.decode().split(",") if h.strip()]
        if not hops:
            return peer
        return hops[-min(self.trusted_proxy_hops, len(hops))]

    def _allowed(self, ip: str, now: float) -> bool:
        with self._lock:
            # Drop expired buckets so one-off client IPs don't accumulate
            # forever on a long-lived public instance.
            if len(self._buckets) > 10_000:
                self._buckets = defaultdict(
                    lambda: (0.0, 0),
                    {k: v for k, v in self._buckets.items() if now - v[0] < self.window},
                )
            start, count = self._buckets[ip]
            if now - start >= self.window:
                self._buckets[ip] = (now, 1)
                return True
            if count >= self.limit:
                return False
            self._buckets[ip] = (start, count + 1)
            return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or self.limit <= 0
            or scope.get("path") in self.exempt_paths
        ):
            return await self.app(scope, receive, send)

        ip = self._client_ip(scope)
        if self._allowed(ip, time.monotonic()):
            return await self.app(scope, receive, send)

        await _send_json(
            send,
            429,
            {"error": "rate_limited", "detail": "Too many requests; slow down."},
        )


class SessionTolerantMCP:
    """Serve Streamable HTTP requests whose MCP session is missing or unknown.

    Sessions live in one process's memory. After a Render free-plan spin-down
    or a redeploy, a client's cached ``Mcp-Session-Id`` is dead (the SDK
    answers 404 "Session not found"), and some Claude app-proxy requests
    arrive with no session id at all (400 "Missing session ID"). Neither
    recovers cleanly in the MCP Apps path.

    For a POST to one of ``routes`` whose session id is absent or unknown and
    whose JSON-RPC method is not ``initialize``, the request goes to a
    stateless session manager instead (header stripped), so it gets a 200.
    An ``initialize`` with a stale id is replayed without the id, so the SDK
    opens a fresh session. DELETE of an unknown session answers 200. Known
    sessions, GET and everything else pass through untouched, so well-behaved
    clients keep their per-session state (team, builds, regulation).

    ``routes`` maps a request path to ``(stateful_manager, stateless_manager)``.
    A rescued request runs without session state: tools see a fresh session.
    """

    def __init__(self, app: ASGIApp, routes: dict[str, tuple[Any, Any]]) -> None:
        self.app = app
        self.routes = routes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        target = self.routes.get(scope.get("path")) if scope["type"] == "http" else None
        if target is None or scope.get("method") not in ("POST", "DELETE"):
            return await self.app(scope, receive, send)
        stateful, stateless = target
        headers = list(scope.get("headers") or [])
        session_id = next((v.decode("latin-1") for k, v in headers if k == b"mcp-session-id"), None)
        if session_id is not None and session_id in stateful._server_instances:
            return await self.app(scope, receive, send)
        reason = "missing" if session_id is None else "unknown"
        user_agent = next((v.decode("latin-1") for k, v in headers if k == b"user-agent"), "")

        if scope["method"] == "DELETE":
            if session_id is None:
                return await self.app(scope, receive, send)
            _log_rescue(reason, "DELETE", user_agent)
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"0")]})
            await send({"type": "http.response.body", "body": b""})
            return

        chunks = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break

        body = b"".join(chunks)
        replayed = False

        async def replay() -> dict[str, Any]:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        methods = _jsonrpc_methods(body)
        stripped = dict(scope, headers=[(k, v) for k, v in headers if k != b"mcp-session-id"])
        if methods is None:  # not JSON: let the SDK produce its own parse error
            return await self.app(scope, replay, send)
        if "initialize" in methods:
            if session_id is not None:
                _log_rescue(reason, "initialize", user_agent)
            return await self.app(stripped if session_id is not None else scope, replay, send)
        _log_rescue(reason, ",".join(m for m in methods if m) or "?", user_agent)
        stripped[RESCUED_SCOPE_KEY] = True  # tools read it via session_rescued()
        await stateless.handle_request(stripped, replay, send)


def guard_session_lost(server: Any) -> None:
    """Answer a rescued call that needed session state with ``session_lost``. Idempotent.

    Install before ``telemetry.instrument`` so the code is counted in ``/stats``.
    """
    from vgc_mcp_core.utils.errors import SESSION_LOST_MESSAGE, ErrorCodes, error_response

    from .telemetry import result_error

    manager = server._tool_manager
    if getattr(manager, "_vgc_session_guard", False):
        return
    original = manager.call_tool

    async def call_tool(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        try:
            result = await original(name, arguments, *args, **kwargs)
        except Exception:
            if not session_state_refused():
                raise
        else:
            # A tool that treats the team as optional context and still succeeds keeps its answer.
            if not session_state_refused() or result_error(result) is None:
                return result
        lost = error_response(ErrorCodes.SESSION_LOST, SESSION_LOST_MESSAGE)
        if kwargs.get("convert_result"):
            return manager.get_tool(name).fn_metadata.convert_result(lost)
        return lost

    manager.call_tool = call_tool
    manager._vgc_session_guard = True


def _jsonrpc_methods(body: bytes) -> list[Any] | None:
    import json

    try:
        payload = json.loads(body or b"null")
    except ValueError:
        return None
    messages = payload if isinstance(payload, list) else [payload]
    return [m["method"] for m in messages if isinstance(m, dict) and isinstance(m.get("method"), str)]


def _log_rescue(reason: str, method: str, user_agent: str) -> None:
    from vgc_mcp_core.config import logger

    logger.info("session-rescue reason=%s method=%r ua=%r", reason, method[:120], user_agent[:120])


class LegacyDiscoverMiddleware:
    """Answer MCP 2026-07-28 ``server/discover`` with "Method not found".

    Claude's connector probes ``server/discover`` before ``initialize``. The
    SDK pinned here predates that revision and answered 400, which costs a
    failed round trip (7-17 s on a cold start). A server that predates the
    revision must answer JSON-RPC -32601 so the client falls back to
    ``initialize``; this does that, listing the handshake revisions the SDK
    supports and never advertising 2026-07-28.

    Only a lone ``server/discover`` request (not a batch, not a notification)
    POSTed to one of ``paths`` is answered here, with or without a session
    id. Everything else is replayed to the app unchanged.
    """

    METHOD = "server/discover"

    def __init__(self, app: ASGIApp, paths: Iterable[str]) -> None:
        self.app = app
        self.paths = set(paths)

    async def __call__(self, scope: dict[str, Any], receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST" or scope.get("path") not in self.paths:
            return await self.app(scope, receive, send)

        chunks = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        body = b"".join(chunks)

        request = _lone_discover(body)
        if request is None:
            replayed = False

            async def replay() -> dict[str, Any]:
                nonlocal replayed
                if not replayed:
                    replayed = True
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            return await self.app(scope, replay, send)

        import json

        from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS

        from vgc_mcp_core.config import logger

        headers = dict(scope.get("headers") or [])
        user_agent = headers.get(b"user-agent", b"").decode("latin-1")
        logger.info("discover-legacy ua=%r", user_agent[:120])
        payload = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request["id"],
                "error": {
                    "code": -32601,
                    "message": (
                        "Method not found: server/discover (this server speaks MCP "
                        f"{SUPPORTED_PROTOCOL_VERSIONS[-1]} and earlier; use initialize)"
                    ),
                    "data": {"supportedVersions": list(SUPPORTED_PROTOCOL_VERSIONS)},
                },
            }
        )
        # Same framing choice as the SDK's default (json_response=False):
        # an SSE stream when the client accepts one, else plain JSON.
        if b"text/event-stream" in headers.get(b"accept", b""):
            content_type, out = b"text/event-stream", f"event: message\ndata: {payload}\n\n".encode()
        else:
            content_type, out = b"application/json", payload.encode()
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", content_type), (b"content-length", str(len(out)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": out})


def _lone_discover(body: bytes) -> dict[str, Any] | None:
    """The request dict if ``body`` is one ``server/discover`` request, else None."""
    import json

    if b"server/discover" not in body:
        return None
    try:
        payload = json.loads(body)
    except ValueError:
        return None
    if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
        return None
    if payload.get("method") != LegacyDiscoverMiddleware.METHOD:
        return None
    request_id = payload.get("id")
    # JSON-RPC ids are strings or numbers; bool is an int subclass, so exclude it.
    if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
        return None
    return payload
