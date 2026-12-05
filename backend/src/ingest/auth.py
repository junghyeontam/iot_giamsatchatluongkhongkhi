"""Device token hashing and constant-time SHA-256 verification (Section 8.2)."""

import hashlib
import hmac
import secrets


def hash_device_token(raw_token: str) -> str:
    """Compute lowercase 64-char hex SHA-256 digest of a raw device token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_device_token(raw_token: str | None, expected_hash: str | None) -> bool:
    """Constant-time check comparing SHA-256(raw_token) against Devices.TokenHash."""
    if not raw_token or not expected_hash:
        return False
    computed = hash_device_token(raw_token)
    return hmac.compare_digest(computed.lower(), expected_hash.strip().lower())


def generate_device_token() -> str:
    """Generate a high-entropy random device token (returned once on POST /api/devices)."""
    return secrets.token_urlsafe(32)
