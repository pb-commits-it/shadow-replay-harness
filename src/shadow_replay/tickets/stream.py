"""SHA-256 counter-mode byte stream and unbiased integer rejection sampling."""

from __future__ import annotations

import hashlib

PUBLIC_SEED = "support-replay-v1"
GENERATOR_VERSION = "support-replay.v1"


def derive_ticket_seed(
    *,
    public_seed: str = PUBLIC_SEED,
    generator_version: str = GENERATOR_VERSION,
    split: str,
    category: str,
    slot_index: int,
    attempt_index: int = 0,
) -> bytes:
    """Derive a 32-byte seed from the public seed, version, split, category, slot, and attempt."""
    if split not in {"development", "held-out"}:
        raise ValueError(f"invalid split: {split}")
    if slot_index < 0 or attempt_index < 0:
        raise ValueError("negative index")
    framed = (
        f"{public_seed}\x00{generator_version}\x00{split}\x00"
        f"{category}\x00{slot_index}\x00{attempt_index}"
    ).encode()
    return hashlib.sha256(framed).digest()


class CounterStream:
    """Deterministic byte and integer stream backed by SHA-256 in big-endian counter mode."""

    def __init__(self, seed_bytes: bytes) -> None:
        if len(seed_bytes) != 32:
            raise ValueError("seed_bytes must be 32 bytes")
        self._seed = seed_bytes
        self._counter = 0
        self._buffer = b""
        self._offset = 0

    def read_bytes(self, count: int) -> bytes:
        if count < 0:
            raise ValueError("negative byte count")
        chunks: list[bytes] = []
        remaining = count
        while remaining > 0:
            available = len(self._buffer) - self._offset
            if available == 0:
                block = hashlib.sha256(self._seed + self._counter.to_bytes(8, "big")).digest()
                self._counter += 1
                self._buffer = block
                self._offset = 0
                available = len(block)
            take = min(remaining, available)
            chunks.append(self._buffer[self._offset : self._offset + take])
            self._offset += take
            remaining -= take
        return b"".join(chunks)

    def randbelow(self, upper: int) -> int:
        """Return an unbiased integer in [0, upper) via bit-masked rejection sampling."""
        if upper <= 0:
            raise ValueError("upper bound must be positive")
        if upper == 1:
            return 0
        bit_length = (upper - 1).bit_length()
        byte_length = (bit_length + 7) // 8
        mask = (1 << bit_length) - 1
        while True:
            raw = int.from_bytes(self.read_bytes(byte_length), "big") & mask
            if raw < upper:
                return raw

    def randint(self, low: int, high: int) -> int:
        """Return an unbiased integer in [low, high] inclusive."""
        if high < low:
            raise ValueError("high must be >= low")
        return low + self.randbelow(high - low + 1)

    def choice[T](self, items: tuple[T, ...] | list[T]) -> T:
        if not items:
            raise ValueError("cannot choose from empty sequence")
        return items[self.randbelow(len(items))]

    def sample_unique[T](self, items: tuple[T, ...] | list[T], k: int) -> list[T]:
        """Select k distinct items in deterministic Fisher-Yates partial order."""
        if k < 0 or k > len(items):
            raise ValueError("invalid sample size")
        pool = list(items)
        chosen: list[T] = []
        for i in range(k):
            j = i + self.randbelow(len(pool) - i)
            pool[i], pool[j] = pool[j], pool[i]
            chosen.append(pool[i])
        return chosen
