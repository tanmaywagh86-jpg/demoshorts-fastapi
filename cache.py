import json
import os
import threading
import time
from typing import Any

try:
    import redis
    from redis.exceptions import RedisError
except ImportError:  # pragma: no cover - fallback if redis package is absent
    redis = None  # type: ignore[assignment]

    class RedisError(Exception):
        pass


_memory_lock = threading.Lock()
_memory_store: dict[str, tuple[float, str]] = {}

_redis_client = None
_redis_url_checked: str | None = None


def _get_redis_client():
    """Returns a cached Redis client when REDIS_URL is configured, else None."""
    global _redis_client, _redis_url_checked
    url = os.getenv("REDIS_URL", "").strip()
    if not url or redis is None:
        return None
    if _redis_client is not None and _redis_url_checked == url:
        return _redis_client
    try:
        client = redis.Redis.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=1.0,
            socket_timeout=1.0,
        )
        client.ping()
        _redis_client = client
        _redis_url_checked = url
        return _redis_client
    except RedisError:
        return None


def cache_backend_name() -> str:
    """Reports the active cache backend ('redis' or 'memory')."""
    return "redis" if _get_redis_client() is not None else "memory"


def cache_get_json(key: str) -> Any | None:
    """Fetches a JSON-serialized value from Redis or the in-memory fallback."""
    client = _get_redis_client()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw is not None else None
        except (RedisError, json.JSONDecodeError):
            pass

    now = time.monotonic()
    with _memory_lock:
        entry = _memory_store.get(key)
        if entry is None:
            return None
        expires_at, raw = entry
        if expires_at <= now:
            del _memory_store[key]
            return None
        return json.loads(raw)


def cache_set_json(key: str, value: Any, ttl_seconds: int = 60) -> None:
    """Stores a JSON-serialized value with TTL in Redis or the in-memory fallback."""
    raw = json.dumps(value)
    client = _get_redis_client()
    if client is not None:
        try:
            client.setex(key, ttl_seconds, raw)
            return
        except RedisError:
            pass

    expires_at = time.monotonic() + ttl_seconds
    with _memory_lock:
        _memory_store[key] = (expires_at, raw)


def cache_delete_prefix(prefix: str) -> None:
    """Invalidates all cached keys matching the given prefix."""
    client = _get_redis_client()
    if client is not None:
        try:
            keys = list(client.scan_iter(match=f"{prefix}*", count=200))
            if keys:
                client.delete(*keys)
        except RedisError:
            pass

    with _memory_lock:
        stale = [k for k in _memory_store if k.startswith(prefix)]
        for k in stale:
            del _memory_store[k]


def invalidate_catalog_caches() -> None:
    """Clears feed, genre, song catalog, and library caches after catalog mutations."""
    for prefix in ("feed:", "genres:", "songs:", "library:"):
        cache_delete_prefix(prefix)


def invalidate_user_caches(user_id: int) -> None:
    """Clears a user's personalized feed and library caches after an interaction."""
    cache_delete_prefix(f"feed:user:{user_id}:")
    cache_delete_prefix(f"library:user:{user_id}:")


def clear_cache() -> None:
    """Clears all entries from the active cache store (used in tests)."""
    client = _get_redis_client()
    if client is not None:
        try:
            client.flushdb()
        except RedisError:
            pass
    with _memory_lock:
        _memory_store.clear()
