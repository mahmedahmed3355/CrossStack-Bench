"""ULIDs: 26 Crockford base-32 characters, the first 10 a millisecond timestamp, the rest
random. They are unique and sort by the time they were made. See docs/OVERVIEW.md."""

import os

from taskq.clock import now_ms

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base-32


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        out.append(ALPHABET[value & 0x1F])
        value >>= 5
    return "".join(reversed(out))


def new_id(ms: int | None = None) -> str:
    if ms is None:
        ms = now_ms()
    randomness = int.from_bytes(os.urandom(10), "big")
    return _encode(ms, 10) + _encode(randomness, 16)


def time_of(ulid: str) -> int:
    value = 0
    for char in ulid[:10]:
        value = (value << 5) | ALPHABET.index(char)
    return value
