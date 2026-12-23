"""Unit tests for the standalone LuvLink async API client and helpers."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import importlib.util
import json
from pathlib import Path
import sys
import types
from typing import Any

import aiohttp
import pytest

COMPONENT_DIR = (
    Path(__file__).resolve().parents[1] / "custom_components" / "luvlink"
)


def _load_api_module():
    """Load const.py and api.py without importing Home Assistant."""
    pkg_name = "luvlink_pkg_test"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(COMPONENT_DIR)]
        sys.modules[pkg_name] = pkg

    const_spec = importlib.util.spec_from_file_location(
        f"{pkg_name}.const", COMPONENT_DIR / "const.py"
    )
    const_mod = importlib.util.module_from_spec(const_spec)
    sys.modules[f"{pkg_name}.const"] = const_mod
    assert const_spec and const_spec.loader
    const_spec.loader.exec_module(const_mod)

    api_spec = importlib.util.spec_from_file_location(
        f"{pkg_name}.api", COMPONENT_DIR / "api.py"
    )
    api_mod = importlib.util.module_from_spec(api_spec)
    sys.modules[f"{pkg_name}.api"] = api_mod
    assert api_spec and api_spec.loader
    api_spec.loader.exec_module(api_mod)
    return api_mod


api = _load_api_module()


class _FakeResponse:
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._payload = payload

    async def json(self, content_type=None) -> Any:
        return self._payload

    async def text(self) -> str:
        return json.dumps(self._payload)


class _FakeSession:
    def __init__(self, routes: dict[tuple[str, str], tuple[int, Any]]) -> None:
        self._routes = routes
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str]]] = []

    @asynccontextmanager
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        timeout: Any = None,
    ):
        self.calls.append((method, url, json, headers or {}))
        key = (method.upper(), url)
        assert key in self._routes, f"Unexpected request: {key}"
        status, payload = self._routes[key]
        yield _FakeResponse(status, payload)


def test_color_conversions():
    assert api.luvlink_hs_to_rgb(0, 255) == (255, 0, 0)
    assert api.rgb_to_hex((255, 0, 0)) == "#FF0000"
    assert api.rgb_to_luvlink_hs(255, 0, 0) == (0, 255)

    ha_h, ha_s = api.luvlink_hs_to_ha_hs(170, 255)
    assert 238.0 <= ha_h <= 240.0
    assert ha_s == 100.0
    luv_h, luv_s = api.ha_hs_to_luvlink_hs(ha_h, ha_s)
    assert luv_h == 170
    assert luv_s == 255


def test_notification_secret_color_resolution():
    secrets = [
        api.LuvLinkSecretColor(1, "grp1", 0, 255, "Love you!"),
        api.LuvLinkSecretColor(2, "grp1", 13, 255, "Miss you!"),
    ]

    n1 = api.LuvLinkNotification.from_dict(
        {
            "id": 100,
            "groupId": "grp1",
            "color": 0,
            "sat": 255,
            "description": '"Love you!" to Group',
            "firstName": "Alice",
            "userIdSent": 1,
            "createdAt": "2026-12-16T13:11:28.000Z",
        }
    )
    assert n1.resolve_secret_color(secrets) == "Love you!"
    assert not n1.is_single_lamp_signal

    n2 = api.LuvLinkNotification.from_dict(
        {
            "id": 101,
            "groupId": "grp1",
            "color": 13,
            "sat": 255,
            "description": "a message to you",
            "firstName": "Bob",
            "userIdSent": 2,
            "createdAt": "2026-12-16T13:12:00.000Z",
        }
    )
    assert n2.resolve_secret_color(secrets) == "Miss you!"
    assert n2.is_single_lamp_signal


@pytest.mark.asyncio
async def test_login_and_groups():
    session = _FakeSession(
        {
            ("POST", "https://app.luvlink.com/v1/auth/login"): (
                200,
                {
                    "payload": {
                        "token": "jwt-token-123",
                        "user": {
                            "id": 42,
                            "email": "user@example.com",
                            "firstName": "Test",
                            "lastName": "User",
                        },
                    },
                    "error": {"status": False},
                },
            ),
            ("GET", "https://app.luvlink.com/v1/groups/all"): (
                200,
                {
                    "payload": {
                        "groups": [
                            {
                                "id": 10,
                                "groupId": "grp_abc",
                                "name": "Home Group",
                                "ownerId": 42,
                                "owned": True,
                                "lamps": [
                                    {
                                        "id": 1001,
                                        "mac": "aabbccddeeff",
                                        "name": "Living Room",
                                        "userId": 42,
                                        "owned": True,
                                        "isOnline": True,
                                        "color": 170,
                                        "sat": 255,
                                        "pattern": 1,
                                        "ver": "22250211",
                                    }
                                ],
                            }
                        ],
                        "otherGroups": [
                            {
                                "id": 11,
                                "groupId": "grp_xyz",
                                "name": "Friends",
                                "ownerId": 99,
                                "owned": False,
                                "lamps": [],
                            }
                        ],
                    },
                    "error": {"status": False},
                },
            ),
        }
    )

    client = api.LuvLinkApiClient(session)  # type: ignore[arg-type]
    token, user = await client.login("user@example.com", "secret")
    assert token == "jwt-token-123"
    assert user.id == 42
    assert client.token == "jwt-token-123"

    groups = await client.get_groups()
    assert len(groups) == 2
    assert groups[0].group_id == "grp_abc"
    assert groups[0].lamps[0].mac == "AABBCCDDEEFF"
    assert groups[1].group_id == "grp_xyz"
    assert session.calls[1][3]["Authorization"] == "Bearer jwt-token-123"


@pytest.mark.asyncio
async def test_auth_error_handling():
    session = _FakeSession(
        {
            ("POST", "https://app.luvlink.com/v1/auth/login"): (
                401,
                {"error": {"status": True, "message": "Invalid password"}},
            )
        }
    )
    client = api.LuvLinkApiClient(session)  # type: ignore[arg-type]
    with pytest.raises(api.LuvLinkAuthError):
        await client.login("user@example.com", "wrong")


@pytest.mark.asyncio
async def test_send_signals_and_history():
    session = _FakeSession(
        {
            ("POST", "https://app.luvlink.com/v2/lamps/1001/sendColorWithNotificationByLamp"): (
                200,
                {"payload": {}, "error": {"status": False}},
            ),
            ("POST", "https://app.luvlink.com/v2/groups/grp_abc/sendColorHSVWithNotifications"): (
                200,
                {"payload": {}, "error": {"status": False}},
            ),
            ("POST", "https://app.luvlink.com/v1/users/secretColor/listByTopic"): (
                200,
                {
                    "payload": [
                        {
                            "id": 1,
                            "topic": "grp_abc",
                            "color": 0,
                            "sat": None,
                            "description": "Love you!",
                        }
                    ],
                    "error": {"status": False},
                },
            ),
            ("POST", "https://app.luvlink.com/v1/notificationHistory/grp_abc/getNotificationHistoryByGroup"): (
                200,
                {
                    "payload": {
                        "result": [
                            {
                                "id": 500,
                                "groupId": "grp_abc",
                                "color": 0,
                                "sat": 255,
                                "description": '"Love you!" to Home Group',
                                "firstName": "Alice",
                                "userIdSent": 42,
                                "createdAt": "2026-12-16T13:11:28.000Z",
                            }
                        ]
                    },
                    "error": {"status": False},
                },
            ),
        }
    )

    client = api.LuvLinkApiClient(session, token="tok")  # type: ignore[arg-type]
    await client.send_lamp_signal(1001, "grp_abc", color=13, sat=255, pattern=1)
    await client.send_group_signal(
        "grp_abc", color=0, sat=255, description="Love you!", pattern=1
    )
    secrets = await client.get_secret_colors("grp_abc")
    assert len(secrets) == 1
    assert secrets[0].sat == 255
    assert secrets[0].description == "Love you!"

    history = await client.get_notification_history("grp_abc")
    assert len(history) == 1
    assert history[0].id == 500
    assert history[0].resolve_secret_color(secrets) == "Love you!"


@pytest.mark.asyncio
async def test_socket_frame_filtering():
    received: list[tuple[str, int]] = []

    async def on_event(mac: str, val: int) -> None:
        received.append((mac, val))

    listener = api.LuvLinkSocketListener(
        session=None,  # type: ignore[arg-type]
        tracked_macs_provider=lambda: {"AABBCCDDEEFF"},
        on_mac_event=on_event,
    )
    await listener._handle_event_frame('["DEADBEEF0001", 120]')
    await listener._handle_event_frame('["aabbccddeeff", 13]')
    await listener._handle_event_frame("not-json")

    assert received == [("AABBCCDDEEFF", 13)]


class _SequentialFakeSession:
    """Fake aiohttp session returning a sequence of responses or exceptions."""

    def __init__(self, responses: list[tuple[int, Any] | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    @asynccontextmanager
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        timeout: Any = None,
    ):
        self.calls.append((method, url))
        outcome = self._responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        status, payload = outcome
        yield _FakeResponse(status, payload)


@pytest.mark.asyncio
async def test_read_request_retries_once_on_transient_connection_error():
    session = _SequentialFakeSession(
        [
            aiohttp.ClientConnectionError("reset by peer"),
            (200, {"payload": {"groups": [], "otherGroups": []}, "error": {"status": False}}),
        ]
    )
    client = api.LuvLinkApiClient(session, token="tok", retry_delay=0.0)  # type: ignore[arg-type]
    groups = await client.get_groups()
    assert groups == []
    assert len(session.calls) == 2


@pytest.mark.asyncio
async def test_read_request_retries_once_on_503():
    session = _SequentialFakeSession(
        [
            (503, {"error": "temporarily unavailable"}),
            (200, {"payload": {"id": 42, "email": "user@example.com"}, "error": {"status": False}}),
        ]
    )
    client = api.LuvLinkApiClient(session, token="tok", retry_delay=0.0)  # type: ignore[arg-type]
    user = await client.get_me()
    assert user.id == 42
    assert len(session.calls) == 2


@pytest.mark.asyncio
async def test_read_request_raises_after_retry_exhausted():
    session = _SequentialFakeSession(
        [
            TimeoutError("timed out"),
            TimeoutError("timed out again"),
        ]
    )
    client = api.LuvLinkApiClient(session, token="tok", retry_delay=0.0)  # type: ignore[arg-type]
    with pytest.raises(api.LuvLinkConnectionError):
        await client.get_groups()
    assert len(session.calls) == 2


@pytest.mark.asyncio
async def test_auth_error_is_not_retried():
    session = _SequentialFakeSession(
        [
            (401, {"error": {"status": True, "message": "Unauthorized"}}),
            (200, {"payload": {"groups": []}, "error": {"status": False}}),
        ]
    )
    client = api.LuvLinkApiClient(session, token="expired", retry_delay=0.0)  # type: ignore[arg-type]
    with pytest.raises(api.LuvLinkAuthError):
        await client.get_groups()
    assert len(session.calls) == 1


@pytest.mark.asyncio
async def test_write_requests_are_not_retried():
    session = _SequentialFakeSession(
        [
            aiohttp.ClientConnectionError("reset"),
            (200, {"payload": {}, "error": {"status": False}}),
        ]
    )
    client = api.LuvLinkApiClient(session, token="tok", retry_delay=0.0)  # type: ignore[arg-type]
    with pytest.raises(api.LuvLinkConnectionError):
        await client.send_lamp_signal(1001, "grp_abc", color=13)
    assert len(session.calls) == 1

    session2 = _SequentialFakeSession([TimeoutError("timeout")])
    client2 = api.LuvLinkApiClient(session2, token="tok", retry_delay=0.0)  # type: ignore[arg-type]
    with pytest.raises(api.LuvLinkConnectionError):
        await client2.send_group_signal("grp_abc", color=0)
    assert len(session2.calls) == 1


@pytest.mark.asyncio
async def test_socket_listener_configures_receive_timeout():
    captured_timeouts: list[Any] = []

    class _FakeWSSession:
        @asynccontextmanager
        async def ws_connect(self, url: str, **kwargs: Any):
            captured_timeouts.append(kwargs.get("timeout"))
            raise asyncio.CancelledError
            yield  # pragma: no cover

    async def on_event(mac: str, val: int) -> None:
        return None

    listener = api.LuvLinkSocketListener(
        session=_FakeWSSession(),  # type: ignore[arg-type]
        tracked_macs_provider=set,
        on_mac_event=on_event,
    )
    listener._running = True
    with pytest.raises(asyncio.CancelledError):
        await listener._run_loop()

    assert len(captured_timeouts) == 1
    assert isinstance(captured_timeouts[0], aiohttp.ClientWSTimeout)
    assert captured_timeouts[0].ws_receive == 60.0
    assert captured_timeouts[0].ws_close == 10.0
