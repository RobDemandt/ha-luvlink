"""Binary sensor platform for LuvLink."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LuvLinkConfigEntry
from .api import LuvLinkLamp
from .coordinator import LuvLinkCoordinator, lamp_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuvLinkConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LuvLink binary sensors from a config entry."""
    coordinator = entry.runtime_data
    entities = [
        LuvLinkLampOnlineBinarySensor(coordinator, lamp_id)
        for lamp_id in coordinator.data.lamps
    ]
    async_add_entities(entities)


class LuvLinkLampOnlineBinarySensor(
    CoordinatorEntity[LuvLinkCoordinator], BinarySensorEntity
):
    """Diagnostic binary sensor representing debounced cloud online status."""

    _attr_has_entity_name = True
    _attr_translation_key = "online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator)
        self._lamp_id = lamp_id
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_online"
        self._attr_device_info = lamp_device_info(
            lamp, coordinator.group_device_ids.get(lamp.group_id)
        )

    @property
    def _lamp(self) -> LuvLinkLamp | None:
        return self.coordinator.data.lamps.get(self._lamp_id)

    @property
    def available(self) -> bool:
        return super().available and self._lamp is not None

    @property
    def is_on(self) -> bool | None:
        return self.coordinator.is_lamp_online(self._lamp_id)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lamp = self._lamp
        if lamp is None:
            return {}
        attrs: dict[str, Any] = {
            "lamp_id": lamp.id,
            "group_id": lamp.group_id,
            "mac": lamp.mac,
            "owned": lamp.owned,
            "location": lamp.location or None,
            "cloud_is_online": lamp.is_online,
        }
        if lamp.details and lamp.details.last_seen:
            attrs["last_seen"] = lamp.details.last_seen.isoformat()
        return attrs
