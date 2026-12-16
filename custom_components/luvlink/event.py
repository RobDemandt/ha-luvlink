"""Event platform for LuvLink lamp/group trigger signals."""

from __future__ import annotations

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LuvLinkConfigEntry
from .api import LuvLinkGroup, LuvLinkNotification, luvlink_hs_to_rgb, rgb_to_hex
from .const import EVENT_TYPE_GROUP_SIGNAL, EVENT_TYPE_LAMP_SIGNAL
from .coordinator import LuvLinkCoordinator, group_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuvLinkConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LuvLink event entities from a config entry."""
    coordinator = entry.runtime_data
    entities = [
        LuvLinkGroupSignalEvent(coordinator, group_id)
        for group_id in coordinator.data.groups
    ]
    async_add_entities(entities)


class LuvLinkGroupSignalEvent(CoordinatorEntity[LuvLinkCoordinator], EventEntity):
    """Event entity that fires whenever a new signal is triggered in a group."""

    _attr_has_entity_name = True
    _attr_translation_key = "last_signal"
    _attr_event_types = [EVENT_TYPE_GROUP_SIGNAL, EVENT_TYPE_LAMP_SIGNAL]
    _attr_icon = "mdi:lamps"

    def __init__(self, coordinator: LuvLinkCoordinator, group_id: str) -> None:
        super().__init__(coordinator)
        self._group_id = group_id
        group = coordinator.data.groups[group_id]
        self._attr_unique_id = f"group_{group_id}_signal_event"
        self._attr_device_info = group_device_info(group)

    @property
    def available(self) -> bool:
        return super().available and self._group_id in self.coordinator.data.groups

    async def async_added_to_hass(self) -> None:
        """Register signal listener when entity is added to Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.coordinator.async_add_signal_listener(self._handle_signal)
        )

    @callback
    def _handle_signal(
        self, group: LuvLinkGroup, notification: LuvLinkNotification
    ) -> None:
        """Fire a Home Assistant event when a new signal arrives for this group."""
        if group.group_id != self._group_id:
            return

        event_type = (
            EVENT_TYPE_LAMP_SIGNAL
            if notification.is_single_lamp_signal
            else EVENT_TYPE_GROUP_SIGNAL
        )
        rgb = luvlink_hs_to_rgb(notification.color, notification.sat)
        secret_color = notification.resolve_secret_color(group.secret_colors)

        self._trigger_event(
            event_type,
            {
                "event_id": notification.id,
                "group_id": group.group_id,
                "group_name": group.name,
                "sender": notification.sender_name,
                "secret_color": secret_color,
                "description": notification.description,
                "hue": notification.color,
                "saturation": notification.sat,
                "rgb_color": list(rgb),
                "hex_color": rgb_to_hex(rgb),
                "timestamp": (
                    notification.created_at.isoformat()
                    if notification.created_at
                    else None
                ),
            },
        )
        self.async_write_ha_state()
