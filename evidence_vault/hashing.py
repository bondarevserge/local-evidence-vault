"""Streaming SHA-256 with a hard input cap."""

import hashlib
import os

from .errors import IntegrityError, VaultError

CHUNK_SIZE = 64 * 1024
MAX_INPUT_BYTES = 64 * 1024 * 1024
HEX = set("0123456789abcdef")


def is_sha256_hex(value):
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX


def stream_sha256(path, max_bytes=MAX_INPUT_BYTES):
    """Return (sha256_hex, byte_count), reading in 64 KiB chunks.

    Refuses files larger than ``max_bytes`` (64 MiB by default).
    """
    size = os.path.getsize(path)
    if size > max_bytes:
        raise VaultError(f"input exceeds {max_bytes} byte cap: {size} bytes")
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise VaultError(f"input exceeds {max_bytes} byte cap while reading")
            digest.update(chunk)
    return digest.hexdigest(), total


def verify_file(path, expected_sha256, expected_bytes, label=""):
    """Re-verify size and streaming SHA-256; raise IntegrityError on any mismatch."""
    tag = f"{label}: " if label else ""
    if not os.path.isfile(path):
        raise IntegrityError(f"{tag}source missing: {os.path.basename(path)}")
    size = os.path.getsize(path)
    if expected_bytes is not None and size != expected_bytes:
        raise IntegrityError(
            f"{tag}size mismatch (catalogue {expected_bytes}, now {size} bytes)"
        )
    actual, _ = stream_sha256(path)
    if actual != expected_sha256:
        raise IntegrityError(
            f"{tag}SHA-256 mismatch (catalogue {expected_sha256[:12]}..., now {actual[:12]}...)"
        )
    return actual
