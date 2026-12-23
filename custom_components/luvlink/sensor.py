"""Sensor platform for LuvLink."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory, PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LuvLinkConfigEntry
from .api import (
    LuvLinkGroup,
    LuvLinkLamp,
    LuvLinkNotification,
    luvlink_hs_to_rgb,
    rgb_to_hex,
)
from .coordinator import LuvLinkCoordinator, group_device_info, lamp_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuvLinkConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LuvLink sensors from a config entry."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = []

    for group_id in coordinator.data.groups:
        entities.extend(
            [
                LuvLinkGroupLastSignalSensor(coordinator, group_id),
                LuvLinkGroupLastSenderSensor(coordinator, group_id),
                LuvLinkGroupLastTriggeredSensor(coordinator, group_id),
            ]
        )

    for lamp in coordinator.data.lamps.values():
        entities.extend(
            [
                LuvLinkLampDefaultColorSensor(coordinator, lamp.id),
                LuvLinkLampFirmwareSensor(coordinator, lamp.id),
            ]
        )
        if lamp.owned:
            entities.extend(
                [
                    LuvLinkLampBrightnessSensor(coordinator, lamp.id),
                    LuvLinkLampFadeoutSensor(coordinator, lamp.id),
                    LuvLinkLampLastSeenSensor(coordinator, lamp.id),
                ]
            )

    async_add_entities(entities)


class _LuvLinkGroupSensorBase(CoordinatorEntity[LuvLinkCoordinator], SensorEntity):
    """Base sensor for a LuvLink group."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: LuvLinkCoordinator, group_id: str) -> None:
        super().__init__(coordinator)
        self._group_id = group_id
        group = coordinator.data.groups[group_id]
        self._attr_device_info = group_device_info(group)

    @property
    def _group(self) -> LuvLinkGroup | None:
        return self.coordinator.data.groups.get(self._group_id)

    @property
    def _latest(self) -> LuvLinkNotification | None:
        group = self._group
        if not group or not group.history:
            return None
        return group.history[0]

    @property
    def available(self) -> bool:
        return super().available and self._group is not None


class LuvLinkGroupLastSignalSensor(_LuvLinkGroupSensorBase):
    """Human-readable label (or hex color) of the most recent signal."""

    _attr_translation_key = "last_signal_label"
    _attr_icon = "mdi:palette"

    def __init__(self, coordinator: LuvLinkCoordinator, group_id: str) -> None:
        super().__init__(coordinator, group_id)
        self._attr_unique_id = f"group_{group_id}_last_signal_label"

    @property
    def native_value(self) -> str | None:
        group = self._group
        latest = self._latest
        if not group or not latest:
            return None
        secret = latest.resolve_secret_color(group.secret_colors)
        if secret:
            return secret
        return rgb_to_hex(luvlink_hs_to_rgb(latest.color, latest.sat))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        group = self._group
        latest = self._latest
        if not group or not latest:
            return {"group_id": self._group_id}
        rgb = luvlink_hs_to_rgb(latest.color, latest.sat)
        return {
            "event_id": latest.id,
            "group_id": self._group_id,
            "sender": latest.sender_name,
            "secret_color": latest.resolve_secret_color(group.secret_colors),
            "description": latest.description,
            "hue": latest.color,
            "saturation": latest.sat,
            "rgb_color": list(rgb),
            "hex_color": rgb_to_hex(rgb),
            "single_lamp": latest.is_single_lamp_signal,
            "timestamp": (
                latest.created_at.isoformat() if latest.created_at else None
            ),
        }


class LuvLinkGroupLastSenderSensor(_LuvLinkGroupSensorBase):
    """Sender name of the most recent signal in the group."""

    _attr_translation_key = "last_sender"
    _attr_icon = "mdi:account-heart"

    def __init__(self, coordinator: LuvLinkCoordinator, group_id: str) -> None:
        super().__init__(coordinator, group_id)
        self._attr_unique_id = f"group_{group_id}_last_sender"

    @property
    def native_value(self) -> str | None:
        latest = self._latest
        return latest.sender_name if latest and latest.sender_name else None


class LuvLinkGroupLastTriggeredSensor(_LuvLinkGroupSensorBase):
    """Timestamp of the most recent signal in the group."""

    _attr_translation_key = "last_triggered"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: LuvLinkCoordinator, group_id: str) -> None:
        super().__init__(coordinator, group_id)
        self._attr_unique_id = f"group_{group_id}_last_triggered"

    @property
    def native_value(self) -> datetime | None:
        latest = self._latest
        return latest.created_at if latest else None


class _LuvLinkLampDiagnosticSensor(CoordinatorEntity[LuvLinkCoordinator], SensorEntity):
    """Base diagnostic sensor for a LuvLink lamp."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator)
        self._lamp_id = lamp_id
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_device_info = lamp_device_info(
            lamp, coordinator.group_device_ids.get(lamp.group_id)
        )

    @property
    def _lamp(self) -> LuvLinkLamp | None:
        return self.coordinator.data.lamps.get(self._lamp_id)

    @property
    def available(self) -> bool:
        return super().available and self._lamp is not None


class LuvLinkLampDefaultColorSensor(_LuvLinkLampDiagnosticSensor):
    """Configured default color of the lamp."""

    _attr_translation_key = "default_color"
    _attr_icon = "mdi:palette-outline"

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator, lamp_id)
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_default_color"

    @property
    def native_value(self) -> str | None:
        lamp = self._lamp
        if not lamp:
            return None
        return rgb_to_hex(luvlink_hs_to_rgb(lamp.color, lamp.sat))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        lamp = self._lamp
        if not lamp:
            return {}
        rgb = luvlink_hs_to_rgb(lamp.color, lamp.sat)
        return {
            "hue": lamp.color,
            "saturation": lamp.sat,
            "rgb_color": list(rgb),
        }


class LuvLinkLampFirmwareSensor(_LuvLinkLampDiagnosticSensor):
    """Firmware version reported by the lamp."""

    _attr_translation_key = "firmware_version"
    _attr_icon = "mdi:chip"

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator, lamp_id)
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_firmware"

    @property
    def native_value(self) -> str | None:
        lamp = self._lamp
        return lamp.firmware_version if lamp and lamp.firmware_version else None


class LuvLinkLampBrightnessSensor(_LuvLinkLampDiagnosticSensor):
    """Configured lamp brightness percentage."""

    _attr_translation_key = "brightness"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_icon = "mdi:brightness-6"

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator, lamp_id)
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_brightness"

    @property
    def native_value(self) -> int | None:
        lamp = self._lamp
        if not lamp or not lamp.details:
            return None
        return round(lamp.details.brightness * 100 / 255)


class LuvLinkLampFadeoutSensor(_LuvLinkLampDiagnosticSensor):
    """Configured lamp fadeout duration in minutes."""

    _attr_translation_key = "fadeout_time"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_icon = "mdi:timer-outline"

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator, lamp_id)
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_fadeout_time"

    @property
    def native_value(self) -> int | None:
        lamp = self._lamp
        if not lamp or not lamp.details:
            return None
        return lamp.details.fadeout_minutes


class LuvLinkLampLastSeenSensor(_LuvLinkLampDiagnosticSensor):
    """Last telemetry timestamp reported by the lamp."""

    _attr_translation_key = "last_seen"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: LuvLinkCoordinator, lamp_id: int) -> None:
        super().__init__(coordinator, lamp_id)
        lamp = coordinator.data.lamps[lamp_id]
        self._attr_unique_id = f"lamp_{lamp.mac or lamp.id}_last_seen"

    @property
    def native_value(self) -> datetime | None:
        lamp = self._lamp
        if not lamp or not lamp.details:
            return None
        return lamp.details.last_seen
