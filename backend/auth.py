"""
Standard-library authentication, PIN hashing, signed tokens, and login rate limiting
for DawaSetu's isolated Live Pilot workspace.

Accounts (configured via environment variables):
- PHC1    (role='phc',     facility_id='LIVE-PHC-1', PIN from PHC1_PIN)
- PHC2    (role='phc',     facility_id='LIVE-PHC-2', PIN from PHC2_PIN)
- Officer (role='officer', facility_id=None,         PIN from OFFICER_PIN)
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

LIVE_PHC1_ID = "LIVE-PHC-1"
LIVE_PHC2_ID = "LIVE-PHC-2"

DEFAULT_PINS: dict[str, str] = {
    "PHC1": "1111",
    "PHC2": "2222",
    "Officer": "9999",
}

ACCOUNT_META: dict[str, dict[str, str | None]] = {
    "PHC1": {"account": "PHC1", "role": "phc", "facility_id": LIVE_PHC1_ID, "pin_env": "PHC1_PIN"},
    "PHC2": {"account": "PHC2", "role": "phc", "facility_id": LIVE_PHC2_ID, "pin_env": "PHC2_PIN"},
    "Officer": {"account": "Officer", "role": "officer", "facility_id": None, "pin_env": "OFFICER_PIN"},
}

PBKDF2_ITERATIONS = 100_000
TOKEN_TTL_SECONDS = 12 * 60 * 60  # 12 hours

_PROCESS_SECRET = secrets.token_bytes(32)


@dataclass(frozen=True)
class LiveUser:
    account: str
    role: str  # "phc" or "officer"
    facility_id: str | None


def normalize_account(account: str) -> str | None:
    """Normalize account input ('phc1', 'PHC1', 'officer') to canonical key."""
    key = (account or "").strip().lower()
    mapping = {"phc1": "PHC1", "phc2": "PHC2", "officer": "Officer"}
    return mapping.get(key)


def get_live_phc_defaults() -> tuple[str, str]:
    """Read initial Live Pilot PHC names from env vars PHC1_NAME and PHC2_NAME."""
    phc1 = os.environ.get("PHC1_NAME", "").strip() or "PHC 1"
    phc2 = os.environ.get("PHC2_NAME", "").strip() or "PHC 2"
    return phc1, phc2


def _get_signing_secret() -> bytes:
    env_secret = os.environ.get("DAWASETU_AUTH_SECRET", "").strip()
    if env_secret:
        return hashlib.sha256(env_secret.encode("utf-8")).digest()
    return _PROCESS_SECRET


def hash_pin(pin: str, salt: bytes) -> str:
    """Derive a PBKDF2-HMAC-SHA256 hex digest for a PIN using Python stdlib only."""
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return dk.hex()


def verify_pin(account: str, candidate_pin: str) -> bool:
    """Verify a candidate PIN against the configured env var PIN using PBKDF2 + constant-time compare."""
    canonical = normalize_account(account)
    if not canonical or not candidate_pin:
        return False

    meta = ACCOUNT_META[canonical]
    pin_env = str(meta["pin_env"])
    expected_pin = os.environ.get(pin_env, "").strip() or DEFAULT_PINS[canonical]

    # Deterministic per-account salt derived from process secret so PBKDF2 is always exercised
    salt = hashlib.sha256(f"dawasetu-pin-salt:{canonical}".encode("utf-8") + _get_signing_secret()).digest()[:16]
    expected_hash = hash_pin(expected_pin, salt)
    candidate_hash = hash_pin(candidate_pin.strip(), salt)
    return hmac.compare_digest(expected_hash, candidate_hash)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def create_signed_token(user: LiveUser, ttl_seconds: int = TOKEN_TTL_SECONDS) -> str:
    """Create an HMAC-SHA256 signed token containing the authenticated live user payload."""
    now = int(time.time())
    payload = {
        "sub": user.account,
        "role": user.role,
        "facility_id": user.facility_id,
        "workspace": "live",
        "iat": now,
        "exp": now + ttl_seconds,
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig = hmac.new(_get_signing_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_signed_token(token: str) -> LiveUser | None:
    """Validate token signature, expiration, and workspace claim. Returns LiveUser or None."""
    if not token or "." not in token:
        return None
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    try:
        expected_sig = hmac.new(_get_signing_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None

    if payload.get("workspace") != "live":
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None

    canonical = normalize_account(str(payload.get("sub", "")))
    if not canonical:
        return None
    meta = ACCOUNT_META[canonical]
    return LiveUser(
        account=canonical,
        role=str(meta["role"]),
        facility_id=meta["facility_id"],
    )


class LoginRateLimiter:
    """In-memory sliding-window rate limiter to protect Live PIN logins against brute force."""

    def __init__(self, max_attempts: int = 5, window_seconds: int = 300):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _prune(self, key: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        attempts = [ts for ts in self._failures.get(key, []) if ts > cutoff]
        if attempts:
            self._failures[key] = attempts
        else:
            self._failures.pop(key, None)
        return attempts

    def check_blocked(self, key: str) -> int:
        """Return remaining lockout seconds if blocked, else 0."""
        now = time.time()
        with self._lock:
            attempts = self._prune(key, now)
            if len(attempts) >= self.max_attempts:
                retry_after = int(max(1, (attempts[0] + self.window_seconds) - now))
                return retry_after
            return 0

    def record_failure(self, key: str) -> int:
        """Record a failed attempt and return total recent failures."""
        now = time.time()
        with self._lock:
            attempts = self._prune(key, now)
            attempts.append(now)
            self._failures[key] = attempts
            return len(attempts)

    def clear(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


def get_account_user(account: str) -> LiveUser | None:
    canonical = normalize_account(account)
    if not canonical:
        return None
    meta = ACCOUNT_META[canonical]
    return LiveUser(
        account=canonical,
        role=str(meta["role"]),
        facility_id=meta["facility_id"],
    )
