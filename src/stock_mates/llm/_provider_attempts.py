"""Passive OpenAI accounting.

The private LiteLLM acquisition bridge is deliberately guarded. Unknown client
or transport compositions keep working, but cannot supply exact telemetry.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from importlib.metadata import version
from threading import RLock
from typing import Any
from weakref import WeakSet


_active: ContextVar[AttemptObservation | None] = ContextVar("llm_attempts", default=None)
_dispatch_guard: ContextVar[Any] = ContextVar("llm_dispatch_guard", default=None)
_installation_lock = RLock()
_dispatch_wrappers: WeakSet = WeakSet()
# Revalidate the native dispatch/retry path before expanding this tuple. This
# declines telemetry on dependency drift; it does not pin or replace libraries.
_VERIFIED_VERSIONS = {
    "litellm": "1.101.3",
    "openai": "2.54.0",
    "httpx": "0.28.1",
    "httpcore": "1.0.9",
}


@dataclass
class AttemptObservation:
    dispatched: int = 0
    unavailable: bool = False
    clients: list[Any] = field(default_factory=list)
    transports: dict[int, tuple[Any, Any]] = field(default_factory=dict)
    finished: bool = False
    count: int | None = None

    def finish(self) -> int | None:
        if self.unavailable or not self.clients:
            return None
        for client in self.clients:
            if not _supported_client(client):
                return None
            for transport in _transports(client):
                observed = self.transports.get(id(transport))
                if observed is None or transport.handle_request is not observed[1]:
                    return None
        return self.dispatched


def active_dispatch_guard():
    """The guard installed by guard_provider_dispatch in this context, for direct transports (#1120)."""
    return _dispatch_guard.get()


@contextmanager
def guard_provider_dispatch(guard):
    """Opt-in operator reservation before each supported physical dispatch."""
    if _dispatch_guard.get() is not None:
        raise ValueError("provider_dispatch_guard_already_active")
    token = _dispatch_guard.set(guard)
    try:
        install_openai_attempt_bridge()
        yield
    finally:
        _dispatch_guard.reset(token)


@contextmanager
def observe_provider_attempts(*, enabled: bool = True):
    if _dispatch_guard.get() is not None and not enabled:
        raise ValueError("provider_dispatch_guard_unsupported_boundary")
    observation = AttemptObservation()
    token = _active.set(observation if enabled else None)
    try:
        yield observation
    finally:
        try:
            observation.count = observation.finish()
        except Exception:
            observation.count = None
        observation.finished = True
        _active.reset(token)


def _transports(client):
    candidates = (client._transport, *client._mounts.values())
    return tuple({id(t): t for t in candidates if t is not None}.values())


def _supported_client(client) -> bool:
    import httpcore
    import httpx

    # Hooks/custom dispatch can change routing after acquisition. Do not execute
    # or remove them to obtain telemetry; simply decline to certify coverage.
    return (
        all(version(name) == expected for name, expected in _VERIFIED_VERSIONS.items())
        and type(client) in (httpx.Client, _openai_http_client_type())
        and not any(client.event_hooks.values())
        and not any(
            name in vars(client)
            for name in ("send", "_send_single_request", "_transport_for_url")
        )
        and all(
            type(t) is httpx.HTTPTransport
            and type(t._pool) is httpcore.ConnectionPool
            and t._pool._retries == 0
            for t in _transports(client)
        )
    )


def _openai_http_client_type():
    from openai import DefaultHttpxClient

    return DefaultHttpxClient


def _instrument(client, observation):
    if not _supported_client(client):
        observation.unavailable = True
        return
    observation.clients.append(client)
    for transport in _transports(client):
        dispatch = transport.handle_request
        if dispatch not in _dispatch_wrappers:
            import httpx

            if getattr(dispatch, "__func__", None) is not httpx.HTTPTransport.handle_request:
                observation.unavailable = True
                continue

            @wraps(dispatch)
            def counted(request, _dispatch=dispatch, _transport=transport):
                current = _active.get()
                guard = _dispatch_guard.get()
                if guard is not None:
                    if current is None or current.finished or current.unavailable or id(_transport) not in current.transports:
                        raise ValueError("provider_dispatch_guard_unavailable")
                    guard(request)
                if current is not None and not current.finished:
                    if id(_transport) in current.transports:
                        current.dispatched += 1
                    else:
                        current.unavailable = True
                return _dispatch(request)

            _dispatch_wrappers.add(counted)
            transport.handle_request = counted
            dispatch = counted
        observation.transports[id(transport)] = (transport, dispatch)


def install_openai_attempt_bridge() -> None:
    """Install once without altering completion kwargs, clients, or retries."""
    try:
        if any(version(name) != expected for name, expected in _VERIFIED_VERSIONS.items()):
            if _dispatch_guard.get() is not None:
                raise ValueError("provider_dispatch_guard_dependency_drift")
            return
        from litellm.llms.openai.openai import OpenAIChatCompletion
        from openai import OpenAI

        with _installation_lock:
            original = OpenAIChatCompletion._get_openai_client
            if getattr(original, "_stock_mates_attempt_bridge", False):
                return

            @wraps(original)
            def acquire(*args, **kwargs):
                client = original(*args, **kwargs)
                observation = _active.get()
                if observation is not None and not observation.finished:
                    try:
                        with _installation_lock:
                            if type(client) is OpenAI:
                                _instrument(client._client, observation)
                            else:
                                observation.unavailable = True
                    except Exception:
                        observation.unavailable = True
                if _dispatch_guard.get() is not None and (
                    observation is None or observation.finished or observation.unavailable
                    or not observation.transports
                ):
                    raise ValueError("provider_dispatch_guard_unsupported_transport")
                return client

            acquire._stock_mates_attempt_bridge = True
            OpenAIChatCompletion._get_openai_client = acquire
    except (ImportError, AttributeError):
        if _dispatch_guard.get() is not None:
            raise ValueError("provider_dispatch_guard_unavailable") from None
        # Instrumentation is optional; provider behavior is not.
        return
