"""Diagnostics support for LuvLink."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from . import LuvLinkConfigEntry
from .const import CONF_TOKEN, CONF_USER_ID

TO_REDACT = {
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_TOKEN,
    CONF_USER_ID,
    "owner_id",
    "user_id_sent",
    "name",
    "description",
    "mac",
    "wifi",
    "location",
    "sender_name",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LuvLinkConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry with sensitive fields redacted."""
    coordinator = entry.runtime_data
    groups_dump = {
        gid: asdict(group) for gid, group in coordinator.data.groups.items()
    }
    debounced_online = {
        str(lamp_id): coordinator.is_lamp_online(lamp_id)
        for lamp_id in coordinator.data.lamps
    }
    return async_redact_data(
        {
            "entry_data": dict(entry.data),
            "entry_options": dict(entry.options),
            "debounced_online": debounced_online,
            "groups": groups_dump,
        },
        TO_REDACT,
    )
