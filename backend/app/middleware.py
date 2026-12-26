import time
from collections import defaultdict, deque
import ipaddress

import structlog
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.config import get_settings
from app.utils.security import client_ip_from_request, mask_secret

logger = structlog.get_logger()
settings = get_settings()

# Mirrors infra/nginx/nginx.conf so responses served directly by the backend
# (dev/local Windows install) get the same browser hardening as behind nginx.
CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: https://*.telesco.pe https://*.telegram-cdn.org https://*.cdn-telegram.org https://*.telegram.org; "
    "connect-src 'self' ws: wss:; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)


def _private_or_loopback(ip: str) -> bool:
    """True for loopback/private/link-local addresses.

    The platform is a single-operator install: the dashboard polls live data from
    the same machine (or LAN), so those clients must not be rate-limited — that
    would let the app's own polling lock the operator out of login. Public
    clients going through a trusted proxy still resolve to their real (public)
    IP and stay limited.
    """
    try:
        addr = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_loopback or addr.is_private or addr.is_link_local


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    # Liveness/readiness probes hit frequently (the always-on supervisor polls
    # every 5 s); do not flood the request log with them. Metrics still count.
    QUIET_PATHS = frozenset({"/api/health", "/api/ready"})

    async def dispatch(self, request: Request, call_next):
        start_time = time.time()
        response = await call_next(request)
        process_time = time.time() - start_time
        # Metric labels use the route template (not the raw path) so ids do not
        # explode cardinality.
        route = request.scope.get("route")
        endpoint = getattr(route, "path", None) or request.url.path
        try:
            from app.utils import metrics

            metrics.track_request(request.method, endpoint)
            metrics.track_request_duration(request.method, endpoint, process_time)
        except Exception:  # pragma: no cover - metrics must never break a request
            pass
        if request.url.path in self.QUIET_PATHS:
            return response
        # Log the path only: query strings can carry access tokens (e.g. the
        # WebSocket JWT or signed URLs) and must not end up in logs (CWE-532).
        logger.info(
            "request",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
            duration_ms=round(process_time * 1000, 2),
            client_ip=client_ip_from_request(request),
        )
        return response


class ErrorHandlingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as exc:
            # Provider URLs/errors can embed API keys; scrub before logging so
            # an unhandled exception never leaks a credential to the log store
            # (CWE-532). Never emit raw tracebacks/stack frames.
            logger.error(
                "unhandled_exception",
                error=mask_secret(str(exc)),
                exception_type=type(exc).__name__,
                path=request.url.path,
            )
            raise


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Adds conservative security headers to every response."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Content-Security-Policy", CSP_POLICY)
        if settings.ENVIRONMENT == "production":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory per-IP sliding-window limiter (no external dependency)."""

    EXEMPT_PREFIXES = ("/api/health", "/api/metrics", "/api/docs", "/api/openapi.json", "/api/redoc", "/ws")
    _PRUNE_THRESHOLD = 2048

    def __init__(self, app, per_minute: int | None = None) -> None:
        super().__init__(app)
        self.enabled = settings.RATE_LIMIT_ENABLED
        self.per_minute = per_minute or settings.RATE_LIMIT_PER_MINUTE
        self.exempt_private = bool(getattr(settings, "RATE_LIMIT_EXEMPT_PRIVATE", True))
        self.hits: dict[str, deque] = defaultdict(deque)

    def _prune(self, now: float) -> None:
        """Drop stale/empty buckets so rotating client IPs cannot exhaust memory
        (CWE-770)."""
        if len(self.hits) <= self._PRUNE_THRESHOLD:
            return
        cutoff = now - 60
        for key in list(self.hits.keys()):
            window = self.hits[key]
            while window and window[0] < cutoff:
                window.popleft()
            if not window:
                self.hits.pop(key, None)

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if not self.enabled or any(path.startswith(p) for p in self.EXEMPT_PREFIXES):
            return await call_next(request)

        ip = self._client_ip(request)
        # The single-operator install serves and polls from the same machine
        # (and often the same LAN). Rate-limiting loopback/LAN traffic just makes
        # the dashboard's own live polling lock the operator out of login; remote
        # public clients are still limited normally.
        if self.exempt_private and _private_or_loopback(ip):
            return await call_next(request)
        now = time.time()
        self._prune(now)
        window = self.hits[ip]
        while window and window[0] < now - 60:
            window.popleft()
        if len(window) >= self.per_minute:
            retry = max(1, int(60 - (now - window[0])))
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded", "limit_per_minute": self.per_minute},
                headers={"Retry-After": str(retry)},
            )
        window.append(now)
        return await call_next(request)

    @staticmethod
    def _client_ip(request: Request) -> str:
        return client_ip_from_request(request)
