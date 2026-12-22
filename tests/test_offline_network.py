from __future__ import annotations

import socket
from dataclasses import dataclass

import pytest
from pytest_socket import SocketBlockedError

from _offline_network_guard import configured_escape_hatches, collected_escape_hatches


@dataclass
class FakeMarker:
    name: str


class FakeItem:
    nodeid = "tests/test_example.py::test_example"

    def __init__(self, *, marker: str | None = None, fixtures: tuple[str, ...] = ()) -> None:
        self.marker = marker
        self.fixturenames = fixtures

    def get_closest_marker(self, name: str) -> FakeMarker | None:
        if name == self.marker:
            return FakeMarker(name)
        return None


class FakeConfig:
    def __init__(self, **options: object) -> None:
        self.options = options

    def getoption(self, name: str, default: object = None) -> object:
        return self.options.get(name, default)


def test_python_socket_creation_is_blocked() -> None:
    with pytest.warns(UserWarning), pytest.raises(SocketBlockedError):
        with socket.socket():
            pass


def test_dns_resolution_is_blocked() -> None:
    with pytest.warns(UserWarning), pytest.raises(SocketBlockedError):
        socket.getaddrinfo("localhost", 443)


@pytest.mark.parametrize("marker", ["enable_socket", "allow_hosts"])
def test_collection_guard_rejects_network_exception_markers(marker: str) -> None:
    assert collected_escape_hatches((FakeItem(marker=marker),)) == (
        f"tests/test_example.py::test_example: marker {marker}",
    )


@pytest.mark.parametrize(
    "fixture",
    ["socket_enabled", "socket_allow_hosts", "allow_hosts"],
)
def test_collection_guard_rejects_network_exception_fixtures(fixture: str) -> None:
    assert collected_escape_hatches((FakeItem(fixtures=(fixture,)),)) == (
        f"tests/test_example.py::test_example: fixture {fixture}",
    )


@pytest.mark.parametrize(
    "option",
    ["force_enable_socket", "allow_hosts", "allow_unix_socket"],
)
def test_configuration_guard_rejects_project_network_allowances(option: str) -> None:
    assert configured_escape_hatches(FakeConfig(**{option: True})) == (option,)
