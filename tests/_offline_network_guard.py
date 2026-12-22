from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol


FORBIDDEN_MARKERS = frozenset({"allow_hosts", "enable_socket"})
FORBIDDEN_FIXTURES = frozenset({"allow_hosts", "socket_allow_hosts", "socket_enabled"})


class PytestConfig(Protocol):
    def getoption(self, name: str, default: object = None) -> object: ...


class PytestItem(Protocol):
    nodeid: str
    fixturenames: Iterable[str]

    def get_closest_marker(self, name: str) -> object | None: ...


def configured_escape_hatches(config: PytestConfig) -> tuple[str, ...]:
    escapes = []
    for option in ("force_enable_socket", "allow_hosts", "allow_unix_socket"):
        if config.getoption(option, default=None):
            escapes.append(option)
    return tuple(escapes)


def collected_escape_hatches(items: Iterable[PytestItem]) -> tuple[str, ...]:
    escapes = []
    for item in items:
        for marker in sorted(FORBIDDEN_MARKERS):
            if item.get_closest_marker(marker) is not None:
                escapes.append(f"{item.nodeid}: marker {marker}")
        for fixture in sorted(FORBIDDEN_FIXTURES.intersection(item.fixturenames)):
            escapes.append(f"{item.nodeid}: fixture {fixture}")
    return tuple(escapes)


def initialize_collection_guard() -> None:
    # LanceDB 0.38 creates its local event-loop socketpair at import. Initialize
    # that SDK once, then deny all Python sockets/DNS before project collection.
    # This does not authorize provider work or install any network allowance.
    import lancedb  # noqa: F401
    import pytest_socket
    pytest_socket.disable_socket()
