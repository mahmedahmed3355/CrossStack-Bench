"""Prediction cache in Redis. See docs/CACHE.md."""

import hashlib
import json

import redis.asyncio as redis

from foundry.config import settings


def digest(value) -> str:
    text = json.dumps(value, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


class PredictionCache:
    def __init__(self):
        self.enabled = settings.cache_enabled
        self.client = redis.Redis(
            host=settings.redis_host, port=settings.redis_port, decode_responses=True
        )

    async def scores(self, bundle, vectors: list[list[float]], compute) -> tuple[list[float], int]:
        """Scores of `vectors` and how many of them came from the cache.

        `await compute(some_vectors)` runs the model.
        """
        if not self.enabled:
            return await compute(vectors), 0
        key = f"pred:{bundle.name}:{digest(vectors)}"
        cached = await self.client.get(key)
        if cached is not None:
            return json.loads(cached), len(vectors)
        scores = await compute(vectors)
        await self.client.set(key, json.dumps(scores))
        return scores, 0

    async def close(self) -> None:
        await self.client.aclose()
