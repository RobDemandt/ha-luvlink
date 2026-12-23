"""DataUpdateCoordinator for the LuvLink integration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import timedelta
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    LuvLinkApiClient,
    LuvLinkAuthError,
    LuvLinkError,
    LuvLinkGroup,
    LuvLinkLamp,
    LuvLinkNotification,
    LuvLinkSocketListener,
)
from .const import (
    CONF_ENABLE_WEBSOCKET,
    CONF_SCAN_INTERVAL,
    DEFAULT_ENABLE_WEBSOCKET,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MANUFACTURER,
    OFFLINE_GRACE_SECONDS,
)

_LOGGER = logging.getLogger(__name__)

SignalCallback = Callable[[LuvLinkGroup, LuvLinkNotification], None]


@dataclass(slots=True)
class LuvLinkData:
    """Aggregated LuvLink data held by the coordinator."""

    groups: dict[str, LuvLinkGroup] = field(default_factory=dict)
    lamps: dict[int, LuvLinkLamp] = field(default_factory=dict)


class LuvLinkCoordinator(DataUpdateCoordinator[LuvLinkData]):
    """Coordinator managing LuvLink cloud polling and optional Socket.IO wake-up."""

    config_entry: ConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        client: LuvLinkApiClient,
    ) -> None:
        scan_interval = config_entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            config_entry=config_entry,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.group_device_ids: dict[str, str] = {}
        self._last_seen_event_ids: dict[str, int] = {}
        self._signal_listeners: list[SignalCallback] = []
        self._socket_listener: LuvLinkSocketListener | None = None
        self._debounce_task: asyncio.Task[None] | None = None
        self._effective_online: dict[int, bool] = {}
        self._offline_since: dict[int, float] = {}
        self._monotonic: Callable[[], float] = time.monotonic

    def is_lamp_online(self, lamp_id: int) -> bool | None:
        """Return the debounced cloud online status for a lamp."""
        if not self.data or lamp_id not in self.data.lamps:
            return None
        if lamp_id in self._effective_online:
            return self._effective_online[lamp_id]
        return self.data.lamps[lamp_id].is_online

    def _update_lamp_online_state(self, lamps: dict[int, LuvLinkLamp]) -> None:
        """Update debounced online status for all lamps.

        LuvLink's cloud isOnline flag frequently flaps false for 5-15s on brief
        MQTT reconnects. Require OFFLINE_GRACE_SECONDS of continuous offline
        reports before transitioning a previously online lamp to False.
        """
        now = self._monotonic()
        current_ids = set(lamps)

        for stale_id in list(self._effective_online):
            if stale_id not in current_ids:
                self._effective_online.pop(stale_id, None)
                self._offline_since.pop(stale_id, None)

        for lamp_id, lamp in lamps.items():
            if lamp.is_online:
                self._offline_since.pop(lamp_id, None)
                self._effective_online[lamp_id] = True
                continue

            if self._effective_online.get(lamp_id):
                offline_since = self._offline_since.setdefault(lamp_id, now)
                if (now - offline_since) >= OFFLINE_GRACE_SECONDS:
                    self._effective_online[lamp_id] = False
            else:
                self._effective_online[lamp_id] = False

    @callback
    def async_add_signal_listener(
        self, listener: SignalCallback
    ) -> Callable[[], None]:
        """Register a callback invoked whenever a new signal arrives."""
        self._signal_listeners.append(listener)

        @callback
        def _remove() -> None:
            if listener in self._signal_listeners:
                self._signal_listeners.remove(listener)

        return _remove

    def _tracked_macs(self) -> set[str]:
        if not self.data:
            return set()
        return {lamp.mac for lamp in self.data.lamps.values() if lamp.mac}

    async def async_start_listener(self) -> None:
        """Start the optional real-time Socket.IO listener."""
        enabled = self.config_entry.options.get(
            CONF_ENABLE_WEBSOCKET, DEFAULT_ENABLE_WEBSOCKET
        )
        if not enabled:
            return
        if self._socket_listener is None:
            session = async_get_clientsession(self.hass)
            self._socket_listener = LuvLinkSocketListener(
                session=session,
                tracked_macs_provider=self._tracked_macs,
                on_mac_event=self._handle_socket_event,
            )
        self._socket_listener.start()

    async def async_stop_listener(self) -> None:
        """Stop the Socket.IO listener and any pending debounce task."""
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()
            self._debounce_task = None
        if self._socket_listener is not None:
            await self._socket_listener.stop()
            self._socket_listener = None

    async def _handle_socket_event(self, mac: str, value: int) -> None:
        """Schedule a debounced coordinator refresh when a tracked lamp emits."""
        _LOGGER.debug(
            "Received real-time Socket.IO event for %s (value=%s); scheduling refresh",
            mac,
            value,
        )
        if self._debounce_task and not self._debounce_task.done():
            return

        async def _debounced_refresh() -> None:
            await asyncio.sleep(1.0)
            await self.async_request_refresh()

        self._debounce_task = self.hass.async_create_task(
            _debounced_refresh(), name="luvlink_ws_refresh"
        )

    def _detect_new_signals(
        self, group: LuvLinkGroup
    ) -> list[LuvLinkNotification]:
        """Return chronological list of unseen signals for a group and update baseline."""
        if not group.history:
            return []

        newest_id = max(item.id for item in group.history)
        previous_id = self._last_seen_event_ids.get(group.group_id)

        if previous_id is None:
            # First poll: establish baseline without re-firing old historical events
            self._last_seen_event_ids[group.group_id] = newest_id
            return []

        new_events = [item for item in group.history if item.id > previous_id]
        if not new_events:
            return []

        new_events.sort(key=lambda item: item.id)
        self._last_seen_event_ids[group.group_id] = new_events[-1].id
        return new_events

    async def _async_update_data(self) -> LuvLinkData:
        """Fetch groups, lamps, secret colors, and recent notification history."""
        try:
            groups_list = await self.client.get_groups()
        except LuvLinkAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LuvLinkError as err:
            raise UpdateFailed(f"Error fetching LuvLink groups: {err}") from err

        prev_data = self.data

        async def _populate_group(group: LuvLinkGroup) -> None:
            prev_group = (
                prev_data.groups.get(group.group_id) if prev_data else None
            )
            sc_task = self.client.get_secret_colors(group.group_id)
            hist_task = self.client.get_notification_history(group.group_id, limit=20)
            owned_lamps = [lamp for lamp in group.lamps if lamp.owned]
            detail_tasks = [
                self.client.get_lamp_details(lamp.id, group.group_id)
                for lamp in owned_lamps
            ]

            results = await asyncio.gather(
                sc_task, hist_task, *detail_tasks, return_exceptions=True
            )

            sc_res, hist_res, *details_res = results

            if isinstance(sc_res, LuvLinkAuthError):
                raise sc_res
            if isinstance(hist_res, LuvLinkAuthError):
                raise hist_res

            if isinstance(sc_res, Exception):
                _LOGGER.debug(
                    "Failed to fetch secret colors for %s: %s", group.group_id, sc_res
                )
                if prev_group is not None:
                    group.secret_colors = list(prev_group.secret_colors)
            else:
                group.secret_colors = sc_res

            if isinstance(hist_res, Exception):
                _LOGGER.debug(
                    "Failed to fetch notification history for %s: %s",
                    group.group_id,
                    hist_res,
                )
                if prev_group is not None:
                    group.history = list(prev_group.history)
            else:
                group.history = hist_res

            for lamp, detail_res in zip(owned_lamps, details_res, strict=False):
                if isinstance(detail_res, LuvLinkAuthError):
                    raise detail_res
                if isinstance(detail_res, Exception):
                    _LOGGER.debug(
                        "Failed to fetch details for lamp %s: %s", lamp.id, detail_res
                    )
                    prev_lamp = prev_data.lamps.get(lamp.id) if prev_data else None
                    if prev_lamp is not None and prev_lamp.details is not None:
                        lamp.details = prev_lamp.details
                else:
                    lamp.details = detail_res

        try:
            await asyncio.gather(*(_populate_group(g) for g in groups_list))
        except LuvLinkAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except LuvLinkError as err:
            raise UpdateFailed(f"Error updating LuvLink data: {err}") from err

        data = LuvLinkData()
        pending_callbacks: list[tuple[LuvLinkGroup, LuvLinkNotification]] = []

        for group in groups_list:
            data.groups[group.group_id] = group
            for lamp in group.lamps:
                data.lamps[lamp.id] = lamp
            for new_event in self._detect_new_signals(group):
                pending_callbacks.append((group, new_event))

        self._update_lamp_online_state(data.lamps)

        for group, event in pending_callbacks:
            for listener in list(self._signal_listeners):
                try:
                    listener(group, event)
                except Exception:
                    _LOGGER.exception("Error in LuvLink signal listener")

        return data


def group_device_info(group: LuvLinkGroup) -> DeviceInfo:
    """Build Home Assistant DeviceInfo for a LuvLink group."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"group_{group.group_id}")},
        name=group.name,
        manufacturer=MANUFACTURER,
        model="Friendship Lamp Group",
    )


def _supports_via_device_id() -> bool:
    """Return True if Home Assistant's DeviceInfo accepts via_device_id (HA 2026.8+)."""
    if is_dataclass(DeviceInfo):
        return any(f.name == "via_device_id" for f in fields(DeviceInfo))
    return "via_device_id" in getattr(DeviceInfo, "__optional_keys__", ())


def lamp_device_info(
    lamp: LuvLinkLamp, via_device_id: str | None = None
) -> DeviceInfo:
    """Build Home Assistant DeviceInfo for a physical LuvLink lamp."""
    connections: set[tuple[str, str]] = set()
    if len(lamp.mac) == 12:
        formatted_mac = ":".join(lamp.mac[i : i + 2] for i in range(0, 12, 2))
        connections.add((dr.CONNECTION_NETWORK_MAC, formatted_mac))

    kwargs: dict[str, Any] = {
        "identifiers": {(DOMAIN, f"lamp_{lamp.mac or lamp.id}")},
        "connections": connections,
        "name": lamp.name,
        "manufacturer": MANUFACTURER,
        "model": "Friendship Lamp",
        "sw_version": lamp.firmware_version or None,
    }
    if _supports_via_device_id():
        if via_device_id:
            kwargs["via_device_id"] = via_device_id
    else:
        kwargs["via_device"] = (DOMAIN, f"group_{lamp.group_id}")

    return DeviceInfo(**kwargs)
