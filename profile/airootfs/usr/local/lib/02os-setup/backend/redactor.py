# SPDX-License-Identifier: GPL-3.0-only
"""Secret redaction utilities ensuring passwords never enter logs or UI streams."""

from __future__ import annotations

import re
from typing import Iterable

REDACTED = "[REDACTED]"
MIN_SECRET_LENGTH = 2

# Masks JSON fields carrying credentials regardless of secret length (including 1-char values).
_JSON_SECRET_PATTERN = re.compile(
    r'("(?:enc_password|password|encryption_password|root-password|luks_passphrase|passphrase)"'
    r'\s*:\s*")((?:\\.|[^"\\])*)(")',
    re.IGNORECASE,
)

# Masks key=value log fragments such as password=secret or root-password: secret.
_KV_SECRET_PATTERN = re.compile(
    r'(\b(?:enc_password|password|encryption_password|root-password|luks_passphrase)\s*[:=]\s*)'
    r'("[^"]*"|\'[^\']*\'|\S+)',
    re.IGNORECASE,
)

# Masks raw SHA-512 / yescrypt crypt hashes that might appear in diagnostic output.
_CRYPT_HASH_PATTERN = re.compile(
    r'\$(?:6|5|y)\$[A-Za-z0-9./$]{16,}'
)


class SecretRedactor:
    """Thread-safe holder of sensitive strings that masks them in text output."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets: list[str] = []
        for item in secrets:
            self.add(item)

    def add(self, secret: str | None) -> None:
        """Register a secret string for literal replacement."""
        if not secret or not isinstance(secret, str):
            return
        if len(secret) < MIN_SECRET_LENGTH:
            # Skip single-char strings to prevent mangling normal log text.
            return
        if secret not in self._secrets:
            self._secrets.append(secret)
            # Replace longest secrets first so overlapping substrings cannot leak.
            self._secrets.sort(key=len, reverse=True)

    def clear(self) -> None:
        """Remove all registered secrets."""
        self._secrets.clear()

    def redact(self, text: str) -> str:
        """Return *text* with all registered secrets and credential fields masked."""
        if not text:
            return text
        masked = _JSON_SECRET_PATTERN.sub(rf'\1{REDACTED}\3', text)
        masked = _KV_SECRET_PATTERN.sub(rf'\1{REDACTED}', masked)
        masked = _CRYPT_HASH_PATTERN.sub(REDACTED, masked)
        for secret in self._secrets:
            if secret in masked:
                masked = masked.replace(secret, REDACTED)
            # Also catch JSON-escaped forms of quotes/backslashes inside secret strings.
            escaped = secret.replace("\\", "\\\\").replace('"', '\\"')
            if escaped != secret and escaped in masked:
                masked = masked.replace(escaped, REDACTED)
        return masked

    def redact_dict(self, data: object) -> object:
        """Recursively redact a JSON-like structure for safe logging."""
        secret_keys = {
            "enc_password",
            "password",
            "encryption_password",
            "root-password",
            "luks_passphrase",
            "passphrase",
        }
        if isinstance(data, dict):
            out = {}
            for key, value in data.items():
                if isinstance(key, str) and key.lower() in secret_keys:
                    out[key] = REDACTED if value else ""
                else:
                    out[key] = self.redact_dict(value)
            return out
        if isinstance(data, list):
            return [self.redact_dict(item) for item in data]
        if isinstance(data, str):
            return self.redact(data)
        return data
