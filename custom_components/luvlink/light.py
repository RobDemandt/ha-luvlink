"""Light platform for triggering owned LuvLink lamps."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

from homeassistant.components.light import ATTR_HS_COLOR, ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LuvLinkConfigEntry
from .api import (
    LuvLinkError,
    LuvLinkLamp,
    ha_hs_to_luvlink_hs,
    luvlink_hs_to_ha_hs,
)
from .coordinator import LuvLinkCoordinator, lamp_device_info

_LOGGER = logging.getLogger(__name__)
_DEFAULT_FADEOUT_MINUTES = 15


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuvLinkConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LuvLink light entities for owned lamps."""
    coordinator = entry.runtime_data
    entities = [
        LuvLinkLampLight(coordinator, lamp.id)
        for lamp in coordinator.data.lamps.values()
        if lamp.owned
    ]
    async_add_entities(entities)


class LuvLinkLampLight(CoordinatorEntity[LuvLinkCoordinator], LightEntity):
    """Light entity allowing Home Assistant to trigger an owned LuvLink lamp."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes = {ColorMode.HS}
    _attr_color_mode = ColorMode.HS
    _attr_icon = "mdi:lamp"

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator)
        self._lamp_id = lamp_id
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_light"
        self._attr_device_info = lamp_device_info(
            lamp, coordinator.group_device_ids.get(lamp.group_id)
        )
        self._optimistic_hs: tuple[float, float] | None = None
        self._optimistic_off: bool = False
        self._last_local_trigger: datetime | None = None

    @property
    def _lamp(self) -> LuvLinkLamp | None:
        return self.coordinator.data.lamps.get(self._lamp_id)

    @property
    def available(self) -> bool:
        lamp = self._lamp
        return super().available and lamp is not None and lamp.is_online

    def _fadeout_minutes(self) -> int:
        lamp = self._lamp
        if lamp and lamp.details and lamp.details.fadeout_minutes > 0:
            return lamp.details.fadeout_minutes
        return _DEFAULT_FADEOUT_MINUTES

    def _latest_group_event_time(self) -> datetime | None:
        lamp = self._lamp
        if not lamp:
            return None
        group = self.coordinator.data.groups.get(lamp.group_id)
        if not group or not group.history:
            return None
        return group.history[0].created_at

    @property
    def is_on(self) -> bool:
        """Estimate whether the lamp is currently glowing based on fadeout duration."""
        if self._optimistic_off:
            return False
        now = datetime.now(timezone.utc)
        fadeout = timedelta(minutes=self._fadeout_minutes())
        latest = self._latest_group_event_time()
        if self._last_local_trigger and (
            latest is None or self._last_local_trigger > latest
        ):
            latest = self._last_local_trigger
        if latest is None:
            return False
        return (now - latest) < fadeout

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return the active HS color (latest signal or lamp default)."""
        if self._optimistic_hs is not None:
            return self._optimistic_hs
        lamp = self._lamp
        if not lamp:
            return None
        group = self.coordinator.data.groups.get(lamp.group_id)
        if group and group.history:
            latest = group.history[0]
            return luvlink_hs_to_ha_hs(latest.color, latest.sat)
        return luvlink_hs_to_ha_hs(lamp.color, lamp.sat)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Trigger this lamp with the requested color (or its default color)."""
        lamp = self._lamp
        if lamp is None:
            raise HomeAssistantError("LuvLink lamp is not available")

        hs = kwargs.get(ATTR_HS_COLOR)
        if hs is not None:
            hue_luv, sat_luv = ha_hs_to_luvlink_hs(hs[0], hs[1])
            self._optimistic_hs = (float(hs[0]), float(hs[1]))
        else:
            hue_luv, sat_luv = lamp.color, lamp.sat
            self._optimistic_hs = luvlink_hs_to_ha_hs(hue_luv, sat_luv)

        try:
            await self.coordinator.client.send_lamp_signal(
                lamp.id,
                lamp.group_id,
                color=hue_luv,
                sat=sat_luv,
                pattern=lamp.pattern,
            )
        except LuvLinkError as err:
            raise HomeAssistantError(
                f"Failed to trigger LuvLink lamp '{lamp.name}': {err}"
            ) from err

        self._optimistic_off = False
        self._last_local_trigger = datetime.now(timezone.utc)
        self.async_write_ha_state()
        await self.coordinator.async_request_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Mark lamp off locally (LuvLink lamps fade out automatically)."""
        _LOGGER.debug(
            "LuvLink does not support remote power-off; lamps fade out automatically "
            "after %s minutes",
            self._fadeout_minutes(),
        )
        self._optimistic_off = True
        self.async_write_ha_state()

    def _handle_coordinator_update(self) -> None:
        """Reset optimistic overrides when fresh coordinator data arrives."""
        self._optimistic_hs = None
        if self._optimistic_off:
            latest = self._latest_group_event_time()
            if (
                latest is not None
                and self._last_local_trigger is not None
                and latest > self._last_local_trigger
            ):
                self._optimistic_off = False
        super()._handle_coordinator_update()
