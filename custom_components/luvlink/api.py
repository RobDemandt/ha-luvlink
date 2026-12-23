"""Async API client and Socket.IO listener for LuvLink."""

from __future__ import annotations

import asyncio
import colorsys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import re
from typing import Any

import aiohttp

from .const import (
    API_BASE_URL,
    DEFAULT_PATTERN,
    DEFAULT_SATURATION,
    SOCKET_IO_RECEIVE_TIMEOUT,
    SOCKET_IO_URL,
)

_LOGGER = logging.getLogger(__name__)

_QUOTED_SECRET_RE = re.compile(r'^"([^"]+)"\s+to\b')
_USER_AGENT = "LuvLink-HomeAssistant/0.1.5"
_RETRYABLE_STATUS_CODES = frozenset({502, 503, 504})


class LuvLinkError(Exception):
    """Base exception for LuvLink API errors."""


class LuvLinkAuthError(LuvLinkError):
    """Authentication or authorization failure."""


class LuvLinkConnectionError(LuvLinkError):
    """Network or transport error talking to LuvLink."""


def luvlink_hs_to_ha_hs(color: int, sat: int = DEFAULT_SATURATION) -> tuple[float, float]:
    """Convert LuvLink 8-bit HSV (0-255, 0-255) to Home Assistant HS (0-360, 0-100)."""
    hue_clamped = max(0, min(255, int(color)))
    sat_clamped = max(0, min(255, int(sat)))
    return (
        round((hue_clamped * 360.0) / 256.0, 2),
        round((sat_clamped * 100.0) / 255.0, 2),
    )


def ha_hs_to_luvlink_hs(hue_deg: float, sat_pct: float = 100.0) -> tuple[int, int]:
    """Convert Home Assistant HS (0-360, 0-100) to LuvLink 8-bit HSV (0-255, 0-255)."""
    hue_luv = round((float(hue_deg) % 360.0) * 256.0 / 360.0) % 256
    sat_luv = max(0, min(255, round(float(sat_pct) * 255.0 / 100.0)))
    return hue_luv, sat_luv


def luvlink_hs_to_rgb(color: int, sat: int = DEFAULT_SATURATION) -> tuple[int, int, int]:
    """Convert LuvLink 8-bit HSV (0-255, 0-255) to RGB (0-255, 0-255, 0-255)."""
    hue_clamped = max(0, min(255, int(color)))
    sat_clamped = max(0, min(255, int(sat)))
    r, g, b = colorsys.hsv_to_rgb(hue_clamped / 256.0, sat_clamped / 255.0, 1.0)
    return (round(r * 255), round(g * 255), round(b * 255))


def rgb_to_luvlink_hs(r: int, g: int, b: int) -> tuple[int, int]:
    """Convert RGB (0-255) to LuvLink 8-bit HSV (0-255, 0-255)."""
    h, s, _ = colorsys.rgb_to_hsv(
        max(0, min(255, int(r))) / 255.0,
        max(0, min(255, int(g))) / 255.0,
        max(0, min(255, int(b))) / 255.0,
    )
    hue_luv = round(h * 256.0) % 256
    sat_luv = max(0, min(255, round(s * 255.0)))
    return hue_luv, sat_luv


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Format an RGB tuple as #RRGGBB."""
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Parse an ISO-8601 or space-separated UTC timestamp from LuvLink."""
    if not value:
        return None
    cleaned = value.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass(slots=True)
class LuvLinkUser:
    """Authenticated LuvLink user."""

    id: int
    email: str
    first_name: str = ""
    last_name: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LuvLinkUser:
        return cls(
            id=int(data["id"]),
            email=str(data.get("email", "")),
            first_name=str(data.get("firstName") or ""),
            last_name=str(data.get("lastName") or ""),
        )


@dataclass(slots=True)
class LuvLinkLampDetails:
    """Detailed lamp settings and telemetry from /v2/lamps/{id}/{groupId}."""

    brightness: int = 255
    fadeout_minutes: int = 15
    sensitivity: int = 20
    night_mode: bool = False
    night_brightness: int = 0
    night_start: int = 0
    night_end: int = 0
    pattern: int = 1
    multicolor: bool = False
    pattern_length: int = 30
    firmware_version: str = ""
    last_seen: datetime | None = None
    color: int = 0
    sat: int = 255

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LuvLinkLampDetails:
        return cls(
            brightness=int(data.get("bri") or 0),
            fadeout_minutes=int(data.get("min") or 0),
            sensitivity=int(data.get("sen") or 0),
            night_mode=bool(data.get("nightMode")),
            night_brightness=int(data.get("nbri") or 0),
            night_start=int(data.get("ns") or 0),
            night_end=int(data.get("ne") or 0),
            pattern=int(data.get("pattern") or 1),
            multicolor=bool(data.get("multicolor")),
            pattern_length=int(data.get("patternLength") or 0),
            firmware_version=str(data.get("ver") or ""),
            last_seen=parse_iso_datetime(data.get("time")),
            color=int(data.get("color") or 0),
            sat=int(data.get("sat") if data.get("sat") is not None else 255),
        )


@dataclass(slots=True)
class LuvLinkLamp:
    """A physical LuvLink lamp inside a group."""

    id: int
    mac: str
    name: str
    group_id: str
    user_id: int
    owned: bool
    is_online: bool
    color: int
    sat: int
    pattern: int
    firmware_version: str = ""
    location: str = ""
    wifi: str = ""
    details: LuvLinkLampDetails | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], group_id: str) -> LuvLinkLamp:
        return cls(
            id=int(data["id"]),
            mac=str(data.get("mac") or "").upper(),
            name=str(data.get("name") or f"Lamp {data['id']}"),
            group_id=group_id,
            user_id=int(data.get("userId") or 0),
            owned=bool(data.get("owned")),
            is_online=bool(data.get("isOnline")),
            color=int(data.get("color") or 0),
            sat=int(data.get("sat") if data.get("sat") is not None else 255),
            pattern=int(data.get("pattern") or 1),
            firmware_version=str(data.get("ver") or ""),
            location=str(data.get("location") or ""),
            wifi=str(data.get("wifi") or ""),
        )


@dataclass(slots=True)
class LuvLinkSecretColor:
    """A user-defined secret color label for a group."""

    id: int
    group_id: str
    color: int
    sat: int
    description: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LuvLinkSecretColor:
        sat_val = data.get("sat")
        return cls(
            id=int(data["id"]),
            group_id=str(data.get("topic") or ""),
            color=int(data.get("color") or 0),
            sat=int(sat_val) if sat_val is not None else DEFAULT_SATURATION,
            description=str(data.get("description") or "").strip(),
        )


@dataclass(slots=True)
class LuvLinkNotification:
    """A signal/trigger event from a group's notification history."""

    id: int
    group_id: str
    color: int
    sat: int
    description: str
    sender_name: str
    user_id_sent: int
    created_at: datetime | None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LuvLinkNotification:
        return cls(
            id=int(data["id"]),
            group_id=str(data.get("groupId") or ""),
            color=int(data.get("color") or 0),
            sat=int(data.get("sat") if data.get("sat") is not None else 255),
            description=str(data.get("description") or ""),
            sender_name=str(data.get("firstName") or ""),
            user_id_sent=int(data.get("userIdSent") or data.get("userId") or 0),
            created_at=parse_iso_datetime(data.get("createdAt")),
        )

    @property
    def is_single_lamp_signal(self) -> bool:
        """Return True if the description indicates a single-lamp signal."""
        return self.description.strip().lower().endswith("to you")

    def resolve_secret_color(
        self, secret_colors: list[LuvLinkSecretColor]
    ) -> str | None:
        """Extract explicit secret color label from description or match by hue."""
        match = _QUOTED_SECRET_RE.match(self.description.strip())
        if match:
            return match.group(1)
        for sc in secret_colors:
            if sc.color == self.color and sc.description:
                return sc.description
        return None


@dataclass(slots=True)
class LuvLinkGroup:
    """A LuvLink lamp group."""

    id: int
    group_id: str
    name: str
    owned: bool
    owner_id: int
    lamps: list[LuvLinkLamp] = field(default_factory=list)
    secret_colors: list[LuvLinkSecretColor] = field(default_factory=list)
    history: list[LuvLinkNotification] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LuvLinkGroup:
        group_id = str(data["groupId"])
        lamps = [
            LuvLinkLamp.from_dict(lamp_raw, group_id)
            for lamp_raw in data.get("lamps") or []
            if lamp_raw.get("id") is not None
        ]
        return cls(
            id=int(data["id"]),
            group_id=group_id,
            name=str(data.get("name") or group_id),
            owned=bool(data.get("owned")),
            owner_id=int(data.get("ownerId") or 0),
            lamps=lamps,
        )


class LuvLinkApiClient:
    """Async REST client for https://app.luvlink.com."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        token: str | None = None,
        base_url: str = API_BASE_URL,
        request_timeout: float = 15.0,
        retry_delay: float = 1.5,
    ) -> None:
        self._session = session
        self._token = token
        self._base_url = base_url.rstrip("/")
        self._timeout = aiohttp.ClientTimeout(total=request_timeout)
        self._retry_delay = retry_delay

    @property
    def token(self) -> str | None:
        """Return the current Bearer JWT token."""
        return self._token

    @token.setter
    def token(self, value: str | None) -> None:
        self._token = value

    def _headers(self, authenticated: bool = True) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        }
        if authenticated:
            if not self._token:
                raise LuvLinkAuthError("Missing authentication token")
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        authenticated: bool = True,
        retries: int = 0,
    ) -> Any:
        url = f"{self._base_url}{path}"
        headers = self._headers(authenticated=authenticated)
        attempts = max(1, retries + 1)

        for attempt in range(attempts):
            try:
                async with self._session.request(
                    method,
                    url,
                    headers=headers,
                    json=json_body,
                    timeout=self._timeout,
                ) as resp:
                    if resp.status in (401, 403):
                        text = await resp.text()
                        raise LuvLinkAuthError(
                            f"Authentication failed ({resp.status}): {text[:200]}"
                        )
                    if resp.status in _RETRYABLE_STATUS_CODES:
                        text = await resp.text()
                        raise LuvLinkConnectionError(
                            f"Transient LuvLink HTTP {resp.status} on {path}: {text[:200]}"
                        )
                    if resp.status >= 400:
                        text = await resp.text()
                        raise LuvLinkError(
                            f"LuvLink API error ({resp.status}) on {path}: {text[:200]}"
                        )
                    try:
                        data = await resp.json(content_type=None)
                    except Exception as err:
                        raise LuvLinkError(
                            f"Invalid JSON response from {path}"
                        ) from err
            except LuvLinkConnectionError:
                if attempt + 1 < attempts:
                    _LOGGER.debug(
                        "Retrying %s %s after transient error (attempt %d/%d)",
                        method,
                        path,
                        attempt + 2,
                        attempts,
                    )
                    if self._retry_delay > 0:
                        await asyncio.sleep(self._retry_delay)
                    continue
                raise
            except (aiohttp.ClientError, TimeoutError) as err:
                if attempt + 1 < attempts:
                    _LOGGER.debug(
                        "Retrying %s %s after connection error: %s (attempt %d/%d)",
                        method,
                        path,
                        err,
                        attempt + 2,
                        attempts,
                    )
                    if self._retry_delay > 0:
                        await asyncio.sleep(self._retry_delay)
                    continue
                raise LuvLinkConnectionError(
                    f"Failed to communicate with LuvLink ({path}): {err}"
                ) from err
            break

        if isinstance(data, dict):
            err_obj = data.get("error")
            if isinstance(err_obj, dict) and err_obj.get("status"):
                msg = str(err_obj.get("message") or "Unknown API error")
                low = msg.lower()
                if any(w in low for w in ("unauthorized", "token", "password", "auth", "credential")):
                    raise LuvLinkAuthError(msg)
                raise LuvLinkError(msg)
            return data.get("payload")
        return data

    async def login(self, email: str, password: str) -> tuple[str, LuvLinkUser]:
        """Authenticate with email/password and store the JWT token."""
        payload = await self._request(
            "POST",
            "/v1/auth/login",
            json_body={"email": email.strip(), "password": password},
            authenticated=False,
        )
        if not isinstance(payload, dict) or not payload.get("token"):
            raise LuvLinkAuthError("Login succeeded without returning a token")
        token = str(payload["token"])
        self._token = token
        user_data = payload.get("user") or {"id": 0, "email": email.strip()}
        return token, LuvLinkUser.from_dict(user_data)

    async def get_me(self) -> LuvLinkUser:
        """Fetch the authenticated user profile."""
        payload = await self._request("GET", "/v1/users/me", retries=1)
        if not isinstance(payload, dict):
            raise LuvLinkError("Unexpected /v1/users/me response")
        return LuvLinkUser.from_dict(payload)

    async def get_groups(self) -> list[LuvLinkGroup]:
        """Return all groups (owned and joined) and their lamps."""
        payload = await self._request("GET", "/v1/groups/all", retries=1)
        if not isinstance(payload, dict):
            return []
        raw_groups: list[dict[str, Any]] = []
        for key in ("groups", "otherGroups"):
            items = payload.get(key)
            if isinstance(items, list):
                raw_groups.extend(items)

        seen: set[str] = set()
        result: list[LuvLinkGroup] = []
        for raw in raw_groups:
            gid = str(raw.get("groupId") or "")
            if not gid or gid in seen:
                continue
            seen.add(gid)
            result.append(LuvLinkGroup.from_dict(raw))
        return result

    async def get_lamp_details(
        self, lamp_id: int, group_id: str
    ) -> LuvLinkLampDetails | None:
        """Fetch detailed telemetry and settings for a single lamp."""
        payload = await self._request(
            "GET", f"/v2/lamps/{lamp_id}/{group_id}", retries=1
        )
        if not isinstance(payload, dict):
            return None
        details = payload.get("details")
        if not isinstance(details, dict):
            return None
        return LuvLinkLampDetails.from_dict(details)

    async def get_secret_colors(self, group_id: str) -> list[LuvLinkSecretColor]:
        """Fetch configured secret color meanings for a group."""
        payload = await self._request(
            "POST",
            "/v1/users/secretColor/listByTopic",
            json_body={"topic": group_id},
            retries=1,
        )
        if not isinstance(payload, list):
            return []
        return [
            LuvLinkSecretColor.from_dict(item)
            for item in payload
            if isinstance(item, dict) and item.get("id") is not None
        ]

    async def get_notification_history(
        self,
        group_id: str,
        *,
        limit: int = 20,
        last_id: int | None = None,
    ) -> list[LuvLinkNotification]:
        """Fetch recent signal/trigger history for a group (newest first)."""
        payload = await self._request(
            "POST",
            f"/v1/notificationHistory/{group_id}/getNotificationHistoryByGroup",
            json_body={"limit": limit, "lastId": last_id},
            retries=1,
        )
        if not isinstance(payload, dict):
            return []
        results = payload.get("result")
        if not isinstance(results, list):
            return []
        return [
            LuvLinkNotification.from_dict(item)
            for item in results
            if isinstance(item, dict) and item.get("id") is not None
        ]

    async def send_lamp_signal(
        self,
        lamp_id: int,
        group_id: str,
        color: int,
        *,
        sat: int = DEFAULT_SATURATION,
        pattern: int = DEFAULT_PATTERN,
    ) -> None:
        """Trigger a single lamp with a specific HSV color and pattern."""
        await self._request(
            "POST",
            f"/v2/lamps/{lamp_id}/sendColorWithNotificationByLamp",
            json_body={
                "groupId": group_id,
                "color": max(0, min(255, int(color))),
                "sat": max(0, min(255, int(sat))),
                "pattern": int(pattern),
            },
        )

    async def send_group_signal(
        self,
        group_id: str,
        color: int,
        *,
        sat: int = DEFAULT_SATURATION,
        description: str = "",
        pattern: int = DEFAULT_PATTERN,
    ) -> None:
        """Trigger all lamps in a group with a color and optional secret label."""
        await self._request(
            "POST",
            f"/v2/groups/{group_id}/sendColorHSVWithNotifications",
            json_body={
                "color": max(0, min(255, int(color))),
                "sat": max(0, min(255, int(sat))),
                "description": description,
                "pattern": int(pattern),
            },
        )


class LuvLinkSocketListener:
    """Lightweight Engine.IO v4 / Socket.IO listener for instant lamp updates."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        tracked_macs_provider: Callable[[], set[str]],
        on_mac_event: Callable[[str, int], Awaitable[None]],
        url: str = SOCKET_IO_URL,
    ) -> None:
        self._session = session
        self._tracked_macs_provider = tracked_macs_provider
        self._on_mac_event = on_mac_event
        self._url = url
        self._task: asyncio.Task[None] | None = None
        self._running = False

    def start(self) -> None:
        """Start the background listener task."""
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="luvlink_socketio")

    async def stop(self) -> None:
        """Stop the background listener task."""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        backoff = 5.0
        while self._running:
            try:
                async with self._session.ws_connect(
                    self._url,
                    headers={"Origin": API_BASE_URL, "User-Agent": _USER_AGENT},
                    heartbeat=None,
                    timeout=aiohttp.ClientWSTimeout(
                        ws_receive=SOCKET_IO_RECEIVE_TIMEOUT,
                        ws_close=10.0,
                    ),
                ) as ws:
                    backoff = 5.0
                    _LOGGER.debug("Connected to LuvLink Socket.IO stream")
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            if msg.type in (
                                aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.ERROR,
                            ):
                                break
                            continue
                        text = msg.data
                        if text.startswith("0"):
                            # Engine.IO OPEN -> send Socket.IO CONNECT to default namespace
                            await ws.send_str("40")
                        elif text == "2":
                            # Engine.IO PING -> PONG
                            await ws.send_str("3")
                        elif text.startswith("42"):
                            await self._handle_event_frame(text[2:])
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug(
                    "LuvLink Socket.IO connection error (%s); retrying in %.0fs",
                    err,
                    backoff,
                )
            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)

    async def _handle_event_frame(self, payload_str: str) -> None:
        try:
            data = json.loads(payload_str)
        except json.JSONDecodeError:
            return
        if not isinstance(data, list) or len(data) < 2:
            return
        mac = str(data[0]).upper()
        tracked = self._tracked_macs_provider()
        if mac not in tracked:
            return
        try:
            value = int(data[1])
        except (TypeError, ValueError):
            return
        _LOGGER.debug("LuvLink Socket.IO event for tracked lamp %s: %s", mac, value)
        await self._on_mac_event(mac, value)
