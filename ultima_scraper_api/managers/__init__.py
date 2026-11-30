"""Managers for UltimaScraperAPI."""

from .redis import (
    AsyncRedisLogHandler,
    RedisLogHandler,
    RedisManager,
    WebSocketStorage,
    attach_redis,
    create_websocket_storage,
    detach_redis,
    get_redis,
    initialize_redis,
    publish_custom_event,
    setup_redis_logging,
    shutdown_redis,
    with_hooks,
    with_hooks_class,
)

__all__ = [
    "AsyncRedisLogHandler",
    # Redis logging
    "RedisLogHandler",
    # Redis connection management
    "RedisManager",
    # WebSocket storage
    "WebSocketStorage",
    "attach_redis",
    "create_websocket_storage",
    "detach_redis",
    "get_redis",
    "initialize_redis",
    "publish_custom_event",
    "setup_redis_logging",
    "shutdown_redis",
    # Redis hooks/instrumentation
    "with_hooks",
    "with_hooks_class",
]
