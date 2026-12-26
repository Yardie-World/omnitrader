import ipaddress
import re
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
from jose import jwt

from app.config import get_settings

settings = get_settings()

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
# bcrypt only considers the first 72 bytes of a password; reject longer input
# instead of silently truncating it (CWE-521).
BCRYPT_MAX_PASSWORD_BYTES = 72


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def validate_username(username: str) -> bool:
    return bool(_USERNAME_RE.match(username or ""))


def validate_password_strength(password: str) -> tuple[bool, str]:
    if len(password or "") < 10:
        return False, "Password must be at least 10 characters"
    if len((password or "").encode("utf-8")) > BCRYPT_MAX_PASSWORD_BYTES:
        return False, f"Password must be at most {BCRYPT_MAX_PASSWORD_BYTES} bytes"
    if not re.search(r"[A-Za-z]", password):
        return False, "Password must contain a letter"
    if not re.search(r"[0-9]", password):
        return False, "Password must contain a number"
    return True, "OK"


def _trusted_proxy_networks() -> list:
    nets: list = []
    for raw in (settings.TRUSTED_PROXIES or "").split(","):
        entry = raw.strip()
        if not entry:
            continue
        try:
            nets.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            continue
    return nets


def _parse_ip(value: str | None):
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.startswith("[") and "]" in cleaned:
        cleaned = cleaned[1 : cleaned.index("]")]
    elif cleaned.count(":") == 1 and "." in cleaned:
        # IPv4 with :port (e.g. from a proxy header)
        host, _, port = cleaned.rpartition(":")
        if port.isdigit():
            cleaned = host
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_trusted_proxy(peer: str | None) -> bool:
    ip = _parse_ip(peer)
    if ip is None:
        return False
    for net in _trusted_proxy_networks():
        if ip.version == net.version and ip in net:
            return True
    return False


def client_ip_from_request(request) -> str:
    """Resolve the effective client IP, trusting proxy headers only from
    configured reverse proxies (prevents X-Forwarded-For spoofing).

    ``X-Real-IP`` is preferred (set by nginx from ``$remote_addr``); otherwise
    the right-most valid ``X-Forwarded-For`` entry is used. Invalid values are
    ignored so a bogus header never becomes a rate-limit/lockout identity.
    """
    peer = request.client.host if getattr(request, "client", None) else None
    if _is_trusted_proxy(peer):
        headers = request.headers
        real_ip = _parse_ip(headers.get("x-real-ip"))
        if real_ip is not None:
            return str(real_ip)
        xff = headers.get("x-forwarded-for")
        if xff:
            for candidate in reversed(xff.split(",")):
                parsed = _parse_ip(candidate)
                if parsed is not None:
                    return str(parsed)
    if peer:
        parsed = _parse_ip(peer)
        return str(parsed) if parsed is not None else peer
    return "unknown"


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    now = datetime.now(timezone.utc)
    to_encode = data.copy()
    to_encode.update(
        {
            "exp": now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)),
            "iat": now,
            "nbf": now,
            "jti": str(uuid.uuid4()),
            "typ": "access",
        }
    )
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> dict:
    payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
    if payload.get("typ") not in (None, "access"):
        raise ValueError("invalid token type")
    return payload


def sanitize_symbol(symbol: str) -> str:
    cleaned = symbol.upper().strip()
    if not re.match(r"^[A-Z0-9.\-/]{1,20}$", cleaned):
        raise ValueError("Invalid symbol format")
    return cleaned


# Each entry is (pattern, replacement). The replacement is applied verbatim:
# only patterns that deliberately capture a *prefix* use a backreference. A
# pattern that captures the whole secret must NOT re-emit that capture, or the
# redaction puts the secret straight back into the string.
_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "***REDACTED***"),
    (re.compile(r"pmxt_live_[A-Za-z0-9_\-]+"), "***REDACTED***"),
    (re.compile(r"thk_live_[A-Za-z0-9_\-]+"), "***REDACTED***"),
    (
        re.compile(r"([?&](?:api_?key|apikey|key|token|access_token|secret|signature)=)[^&\s\"'<>]+", re.IGNORECASE),
        r"\1***REDACTED***",
    ),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1***REDACTED***"),
    (re.compile(r"(Authorization\s*[:=]\s*Token\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1***REDACTED***"),
    (
        re.compile(
            r"([\"']?(?:APCA-API-KEY-ID|APCA-API-SECRET-KEY|X-API-KEY|API-KEY|X-MBX-APIKEY)[\"']?\s*[:=]\s*[\"']?)[^\s,;\"'&}]+",
            re.IGNORECASE,
        ),
        r"\1***REDACTED***",
    ),
]


def mask_secret(text: str) -> str:
    """Redact anything that looks like a credential from a log/error message."""
    if not text:
        return text
    out = text
    for pattern, replacement in _SECRET_PATTERNS:
        out = pattern.sub(replacement, out)
    return out