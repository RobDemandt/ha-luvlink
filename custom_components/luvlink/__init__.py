"""The LuvLink integration."""

from __future__ import annotations

import logging
from typing import TypeAlias

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import LuvLinkApiClient, LuvLinkError, rgb_to_luvlink_hs
from .const import (
    ATTR_COLOR,
    ATTR_DESCRIPTION,
    ATTR_GROUP_ID,
    ATTR_LAMP_ID,
    ATTR_PATTERN,
    ATTR_RGB_COLOR,
    ATTR_SATURATION,
    ATTR_SECRET_COLOR,
    CONF_TOKEN,
    DEFAULT_PATTERN,
    DEFAULT_SATURATION,
    DOMAIN,
    MANUFACTURER,
    SERVICE_SEND_GROUP_SIGNAL,
    SERVICE_SEND_LAMP_SIGNAL,
)
from .coordinator import LuvLinkCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.SENSOR,
]

LuvLinkConfigEntry: TypeAlias = ConfigEntry[LuvLinkCoordinator]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SERVICE_SEND_GROUP_SIGNAL_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_GROUP_ID): cv.string,
        vol.Optional(ATTR_SECRET_COLOR): cv.string,
        vol.Optional(ATTR_COLOR): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Optional(ATTR_SATURATION): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
        vol.Optional(ATTR_RGB_COLOR): vol.All(
            vol.ExactSequence(
                (
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                )
            )
        ),
        vol.Optional(ATTR_DESCRIPTION, default=""): cv.string,
        vol.Optional(ATTR_PATTERN, default=DEFAULT_PATTERN): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
    }
)

SERVICE_SEND_LAMP_SIGNAL_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_LAMP_ID): vol.Coerce(int),
        vol.Optional(ATTR_COLOR): vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
        vol.Optional(ATTR_SATURATION): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
        vol.Optional(ATTR_RGB_COLOR): vol.All(
            vol.ExactSequence(
                (
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                    vol.All(vol.Coerce(int), vol.Range(min=0, max=255)),
                )
            )
        ),
        vol.Optional(ATTR_PATTERN, default=DEFAULT_PATTERN): vol.All(
            vol.Coerce(int), vol.Range(min=0, max=255)
        ),
    }
)


def _loaded_coordinators(hass: HomeAssistant) -> list[LuvLinkCoordinator]:
    return [
        entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if getattr(entry, "runtime_data", None) is not None
    ]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register domain-level services for LuvLink."""

    async def _handle_send_group_signal(call: ServiceCall) -> None:
        coordinators = _loaded_coordinators(hass)
        if not coordinators:
            raise HomeAssistantError("No active LuvLink integration entries loaded")

        group_id: str | None = call.data.get(ATTR_GROUP_ID)
        target_coord: LuvLinkCoordinator | None = None
        target_group = None

        for coord in coordinators:
            if not coord.data or not coord.data.groups:
                continue
            if group_id:
                if group_id in coord.data.groups:
                    target_coord = coord
                    target_group = coord.data.groups[group_id]
                    break
            elif len(coord.data.groups) == 1:
                target_coord = coord
                target_group = next(iter(coord.data.groups.values()))
                break

        if target_coord is None or target_group is None:
            raise ServiceValidationError(
                f"Could not resolve LuvLink group '{group_id}'. "
                "Specify a valid group_id."
            )

        color: int | None = call.data.get(ATTR_COLOR)
        sat: int | None = call.data.get(ATTR_SATURATION)
        rgb: tuple[int, int, int] | None = call.data.get(ATTR_RGB_COLOR)
        secret_name: str | None = call.data.get(ATTR_SECRET_COLOR)
        description: str = call.data.get(ATTR_DESCRIPTION, "")
        pattern: int = call.data.get(ATTR_PATTERN, DEFAULT_PATTERN)

        if secret_name:
            matched = next(
                (
                    sc
                    for sc in target_group.secret_colors
                    if sc.description.lower() == secret_name.strip().lower()
                ),
                None,
            )
            if matched is None:
                available = ", ".join(
                    sc.description for sc in target_group.secret_colors if sc.description
                )
                raise ServiceValidationError(
                    f"Secret color '{secret_name}' not found in group '{target_group.group_id}'. "
                    f"Available: {available or 'none'}"
                )
            color = matched.color
            sat = matched.sat if sat is None else sat
            if not description:
                description = matched.description
        elif rgb is not None:
            rgb_hue, rgb_sat = rgb_to_luvlink_hs(rgb[0], rgb[1], rgb[2])
            color = rgb_hue
            sat = rgb_sat if sat is None else sat

        if color is None:
            raise ServiceValidationError(
                "Provide one of 'secret_color', 'rgb_color', or 'color' (0-255)."
            )

        try:
            await target_coord.client.send_group_signal(
                target_group.group_id,
                color=color,
                sat=sat if sat is not None else DEFAULT_SATURATION,
                description=description,
                pattern=pattern,
            )
        except LuvLinkError as err:
            raise HomeAssistantError(f"Failed to send LuvLink group signal: {err}") from err

        await target_coord.async_request_refresh()

    async def _handle_send_lamp_signal(call: ServiceCall) -> None:
        coordinators = _loaded_coordinators(hass)
        if not coordinators:
            raise HomeAssistantError("No active LuvLink integration entries loaded")

        lamp_id: int | None = call.data.get(ATTR_LAMP_ID)
        target_coord: LuvLinkCoordinator | None = None
        target_lamp = None

        for coord in coordinators:
            if not coord.data or not coord.data.lamps:
                continue
            if lamp_id is not None:
                if lamp_id in coord.data.lamps:
                    target_coord = coord
                    target_lamp = coord.data.lamps[lamp_id]
                    break
            else:
                owned = [l for l in coord.data.lamps.values() if l.owned]
                if len(owned) == 1:
                    target_coord = coord
                    target_lamp = owned[0]
                    break

        if target_coord is None or target_lamp is None:
            raise ServiceValidationError(
                f"Could not resolve LuvLink lamp '{lamp_id}'. Specify a valid lamp_id."
            )

        color: int | None = call.data.get(ATTR_COLOR)
        sat: int | None = call.data.get(ATTR_SATURATION)
        rgb: tuple[int, int, int] | None = call.data.get(ATTR_RGB_COLOR)
        pattern: int = call.data.get(ATTR_PATTERN, DEFAULT_PATTERN)

        if rgb is not None:
            rgb_hue, rgb_sat = rgb_to_luvlink_hs(rgb[0], rgb[1], rgb[2])
            color = rgb_hue
            sat = rgb_sat if sat is None else sat
        elif color is None:
            color = target_lamp.color
            sat = target_lamp.sat if sat is None else sat

        try:
            await target_coord.client.send_lamp_signal(
                target_lamp.id,
                target_lamp.group_id,
                color=color,
                sat=sat if sat is not None else DEFAULT_SATURATION,
                pattern=pattern,
            )
        except LuvLinkError as err:
            raise HomeAssistantError(f"Failed to send LuvLink lamp signal: {err}") from err

        await target_coord.async_request_refresh()

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_GROUP_SIGNAL):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_GROUP_SIGNAL,
            _handle_send_group_signal,
            schema=SERVICE_SEND_GROUP_SIGNAL_SCHEMA,
        )

    if not hass.services.has_service(DOMAIN, SERVICE_SEND_LAMP_SIGNAL):
        hass.services.async_register(
            DOMAIN,
            SERVICE_SEND_LAMP_SIGNAL,
            _handle_send_lamp_signal,
            schema=SERVICE_SEND_LAMP_SIGNAL_SCHEMA,
        )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: LuvLinkConfigEntry) -> bool:
    """Set up LuvLink from a config entry."""
    session = async_get_clientsession(hass)
    client = LuvLinkApiClient(session, token=entry.data[CONF_TOKEN])
    coordinator = LuvLinkCoordinator(hass, entry, client)

    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    device_registry = dr.async_get(hass)
    for group in coordinator.data.groups.values():
        group_device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"group_{group.group_id}")},
            name=group.name,
            manufacturer=MANUFACTURER,
            model="Friendship Lamp Group",
        )
        coordinator.group_device_ids[group.group_id] = group_device.id

    await coordinator.async_start_listener()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(
    hass: HomeAssistant, entry: LuvLinkConfigEntry
) -> None:
    """Reload entry when options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: LuvLinkConfigEntry) -> bool:
    """Unload a LuvLink config entry."""
    coordinator: LuvLinkCoordinator = entry.runtime_data
    await coordinator.async_stop_listener()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
