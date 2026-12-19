"""Stateless, signed invitations and isolated per-request provider credentials."""
import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from contextvars import ContextVar
from dataclasses import dataclass
from contextlib import contextmanager

from fastapi import HTTPException

INVITE_TTL = 48 * 3600
GUEST_TTL = 365 * 86400
PREFIX = "rf1"
OWNER = "owner"


def owner_secret():
    value = os.getenv("APP_ACCESS_KEY", "")
    if len(value) < 16:
        raise HTTPException(503, "Configure APP_ACCESS_KEY sur Render.")
    return value


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def signature(message):
    key = hmac.new(owner_secret().encode(), b"ReelFinder signed access v1", hashlib.sha256).digest()
    return hmac.new(key, message.encode("ascii"), hashlib.sha256).digest()


def issue(scope):
    expiry = int(time.time()) + (INVITE_TTL if scope == "invite" else GUEST_TTL)
    claims = {"scope": scope, "sid": secrets.token_urlsafe(24), "exp": expiry}
    message = PREFIX + "." + b64(json.dumps(claims, separators=(",", ":")).encode())
    return message + "." + b64(signature(message)), expiry


def claims_for(value, scope):
    try:
        if not isinstance(value, str) or len(value) > 1024:
            raise ValueError()
        prefix, payload, mac = value.split(".")
        if prefix != PREFIX or not hmac.compare_digest(signature(prefix + "." + payload), unb64(mac)):
            raise ValueError()
        claims = json.loads(unb64(payload))
        if (claims.get("scope") != scope or not isinstance(claims.get("sid"), str)
                or len(claims["sid"]) != 32 or type(claims.get("exp")) is not int
                or claims["exp"] <= time.time()):
            raise ValueError()
        return claims
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(401, "Code invalide ou expiré.") from None


def is_owner(value):
    return isinstance(value, str) and hmac.compare_digest(value.encode(), owner_secret().encode())


def authorize(authorization):
    supplied = (authorization or "").removeprefix("Bearer ")
    if is_owner(supplied):
        return OWNER
    return claims_for(supplied, "guest")["sid"]


def redeem(code):
    if is_owner(code):
        return {"role": "owner", "token": code}
    claims_for(code, "invite")
    token, expiry = issue("guest")
    return {"role": "guest", "token": token, "expires": expiry}


@dataclass(frozen=True, repr=False)
class Credentials:
    subject: str
    gemini: str
    apify: str
    gemini_free: bool


CURRENT = ContextVar("reelfinder_credentials", default=None)


def clean_key(value):
    if not isinstance(value, str):
        return ""
    if len(value) > 512 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise HTTPException(400, "Format de clé API invalide.")
    return value


def credentials(subject, gemini="", apify="", free=""):
    gemini, apify = clean_key(gemini), clean_key(apify)
    if subject == OWNER:
        return Credentials(subject, gemini or os.getenv("GEMINI_API_KEY", ""),
                           apify or os.getenv("APIFY_TOKEN", ""),
                           free == "true" if gemini else os.getenv("GEMINI_FREE_CONFIRMED","").lower()=="true")
    # Important: no guest can ever inherit either owner's provider key.
    return Credentials(subject, gemini, apify, free == "true")


def current():
    return CURRENT.get() or credentials(OWNER)


@contextmanager
def provider_scope(creds):
    token = CURRENT.set(creds)
    try:
        yield
    finally:
        CURRENT.reset(token)


def usage_key():
    c = current()
    # No raw provider key, even in in-memory usage records. Scope to the
    # installation and provider key so changing keys doesn't mix counters.
    return hashlib.sha256((c.subject + "\0" + c.gemini).encode()).hexdigest()
