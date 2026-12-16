"""Button platform for LuvLink secret color triggers."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import LuvLinkConfigEntry
from .api import (
    LuvLinkError,
    LuvLinkSecretColor,
    luvlink_hs_to_rgb,
    rgb_to_hex,
)
from .const import DEFAULT_PATTERN
from .coordinator import LuvLinkCoordinator, group_device_info


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LuvLinkConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up LuvLink secret color buttons from a config entry."""
    coordinator = entry.runtime_data
    entities: list[LuvLinkSecretColorButton] = []
    for group in coordinator.data.groups.values():
        for sc in group.secret_colors:
            entities.append(LuvLinkSecretColorButton(coordinator, group.group_id, sc.id))
    async_add_entities(entities)


class LuvLinkSecretColorButton(CoordinatorEntity[LuvLinkCoordinator], ButtonEntity):
    """Button entity that sends a configured Secret Color signal to a group."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:heart-flash"

    def __init__(
        self,
        coordinator: LuvLinkCoordinator,
        group_id: str,
        secret_color_id: int,
    ) -> None:
        super().__init__(coordinator)
        self._group_id = group_id
        self._secret_color_id = secret_color_id
        group = coordinator.data.groups[group_id]
        self._attr_unique_id = f"group_{group_id}_secret_{secret_color_id}"
        self._attr_device_info = group_device_info(group)

    @property
    def _secret_color(self) -> LuvLinkSecretColor | None:
        group = self.coordinator.data.groups.get(self._group_id)
        if not group:
            return None
        for sc in group.secret_colors:
            if sc.id == self._secret_color_id:
                return sc
        return None

    @property
    def available(self) -> bool:
        return super().available and self._secret_color is not None

    @property
    def name(self) -> str | None:
        sc = self._secret_color
        if sc is None:
            return None
        label = sc.description or f"Color {sc.color}"
        return f"Send {label}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        sc = self._secret_color
        if sc is None:
            return {}
        rgb = luvlink_hs_to_rgb(sc.color, sc.sat)
        return {
            "group_id": self._group_id,
            "secret_color": sc.description,
            "hue": sc.color,
            "saturation": sc.sat,
            "rgb_color": list(rgb),
            "hex_color": rgb_to_hex(rgb),
        }

    async def async_press(self) -> None:
        """Send this secret color signal to the group."""
        sc = self._secret_color
        if sc is None:
            raise HomeAssistantError("Secret color is no longer available")
        try:
            await self.coordinator.client.send_group_signal(
                self._group_id,
                color=sc.color,
                sat=sc.sat,
                description=sc.description,
                pattern=DEFAULT_PATTERN,
            )
        except LuvLinkError as err:
            raise HomeAssistantError(
                f"Failed to send LuvLink secret color '{sc.description}': {err}"
            ) from err
        await self.coordinator.async_request_refresh()
