"""Redis cache for computed order totals."""

import os

import redis
from redis.backoff import NoBackoff
from redis.retry import Retry

ENABLED = os.environ.get("CACHE_ENABLED", "1") != "0"

client = redis.Redis(
    host=os.environ.get("REDIS_HOST", "127.0.0.1"),
    port=int(os.environ.get("REDIS_PORT", "6379")),
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
    retry=Retry(NoBackoff(), 1),
)


def _key(order_id: int) -> str:
    return f"order:{order_id}"


def check_connection() -> None:
    """Raise if the cache is enabled and Redis cannot be reached."""
    if ENABLED:
        client.ping()


def get_total(order_id: int) -> str | None:
    if not ENABLED:
        return None
    try:
        return client.get(_key(order_id))
    except redis.RedisError:
        return None


def set_total(order_id: int, total: str) -> None:
    if not ENABLED:
        return
    try:
        client.set(_key(order_id), total)
    except redis.RedisError:
        pass
