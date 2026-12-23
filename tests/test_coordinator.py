"""Unit tests for coordinator debouncing, cache preservation, and entity availability."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
import importlib.util
from pathlib import Path
import sys
import types
from typing import Any, Generic, TypeVar

import pytest

COMPONENT_DIR = (
    Path(__file__).resolve().parents[1] / "custom_components" / "luvlink"
)

_T = TypeVar("_T")


def _install_ha_stubs() -> dict[str, types.ModuleType | None]:
    """Install minimal Home Assistant stubs so integration modules can be tested standalone."""
    previous: dict[str, types.ModuleType | None] = {}

    def _register(name: str, mod: types.ModuleType) -> None:
        previous[name] = sys.modules.get(name)
        sys.modules[name] = mod

    class _ConfigEntry:
        def __init__(self, options: dict[str, Any] | None = None) -> None:
            self.options = options or {}

    class _ConfigEntryAuthFailed(Exception):
        pass

    class _HomeAssistantError(Exception):
        pass

    class _UpdateFailed(Exception):
        pass

    class _DataUpdateCoordinator(Generic[_T]):
        def __init__(
            self,
            hass: Any,
            logger: Any,
            *,
            name: str,
            config_entry: Any = None,
            update_interval: Any = None,
        ) -> None:
            self.hass = hass
            self.logger = logger
            self.name = name
            self.config_entry = config_entry
            self.update_interval = update_interval
            self.data: Any = None
            self.last_update_success: bool = True

        async def async_request_refresh(self) -> None:
            return None

    class _CoordinatorEntity(Generic[_T]):
        def __init__(self, coordinator: _T) -> None:
            self.coordinator = coordinator

        @property
        def available(self) -> bool:
            return bool(getattr(self.coordinator, "last_update_success", True))

        def _handle_coordinator_update(self) -> None:
            return None

        def async_write_ha_state(self) -> None:
            return None

    class _EntityCategory(StrEnum):
        CONFIG = "config"
        DIAGNOSTIC = "diagnostic"

    class _BinarySensorDeviceClass(StrEnum):
        CONNECTIVITY = "connectivity"

    class _BinarySensorEntity:
        pass

    class _ColorMode(StrEnum):
        HS = "hs"

    class _LightEntity:
        pass

    class _DeviceInfo(dict):
        __optional_keys__ = frozenset({"via_device_id", "via_device"})

    ha = types.ModuleType("homeassistant")
    _register("homeassistant", ha)

    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = _ConfigEntry  # type: ignore[attr-defined]
    _register("homeassistant.config_entries", config_entries)

    const = types.ModuleType("homeassistant.const")
    const.EntityCategory = _EntityCategory  # type: ignore[attr-defined]
    _register("homeassistant.const", const)

    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object  # type: ignore[attr-defined]
    core.callback = lambda fn: fn  # type: ignore[attr-defined]
    _register("homeassistant.core", core)

    exceptions = types.ModuleType("homeassistant.exceptions")
    exceptions.ConfigEntryAuthFailed = _ConfigEntryAuthFailed  # type: ignore[attr-defined]
    exceptions.HomeAssistantError = _HomeAssistantError  # type: ignore[attr-defined]
    _register("homeassistant.exceptions", exceptions)

    helpers = types.ModuleType("homeassistant.helpers")
    _register("homeassistant.helpers", helpers)

    dr = types.ModuleType("homeassistant.helpers.device_registry")
    dr.CONNECTION_NETWORK_MAC = "mac"  # type: ignore[attr-defined]
    dr.DeviceInfo = _DeviceInfo  # type: ignore[attr-defined]
    helpers.device_registry = dr  # type: ignore[attr-defined]
    _register("homeassistant.helpers.device_registry", dr)

    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client.async_get_clientsession = lambda hass: None  # type: ignore[attr-defined]
    _register("homeassistant.helpers.aiohttp_client", aiohttp_client)

    entity_platform = types.ModuleType("homeassistant.helpers.entity_platform")
    entity_platform.AddEntitiesCallback = Any  # type: ignore[attr-defined]
    _register("homeassistant.helpers.entity_platform", entity_platform)

    uc = types.ModuleType("homeassistant.helpers.update_coordinator")
    uc.DataUpdateCoordinator = _DataUpdateCoordinator  # type: ignore[attr-defined]
    uc.CoordinatorEntity = _CoordinatorEntity  # type: ignore[attr-defined]
    uc.UpdateFailed = _UpdateFailed  # type: ignore[attr-defined]
    _register("homeassistant.helpers.update_coordinator", uc)

    components = types.ModuleType("homeassistant.components")
    _register("homeassistant.components", components)

    binary_sensor = types.ModuleType("homeassistant.components.binary_sensor")
    binary_sensor.BinarySensorDeviceClass = _BinarySensorDeviceClass  # type: ignore[attr-defined]
    binary_sensor.BinarySensorEntity = _BinarySensorEntity  # type: ignore[attr-defined]
    _register("homeassistant.components.binary_sensor", binary_sensor)

    light = types.ModuleType("homeassistant.components.light")
    light.ATTR_HS_COLOR = "hs_color"  # type: ignore[attr-defined]
    light.ColorMode = _ColorMode  # type: ignore[attr-defined]
    light.LightEntity = _LightEntity  # type: ignore[attr-defined]
    _register("homeassistant.components.light", light)

    return previous


def _load_modules() -> types.SimpleNamespace:
    previous = _install_ha_stubs()
    try:
        pkg_name = "luvlink_coord_test"
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(COMPONENT_DIR)]
        pkg.LuvLinkConfigEntry = Any  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg

        loaded: dict[str, types.ModuleType] = {}
        for name in ("const", "api", "coordinator", "light", "binary_sensor"):
            spec = importlib.util.spec_from_file_location(
                f"{pkg_name}.{name}", COMPONENT_DIR / f"{name}.py"
            )
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            sys.modules[f"{pkg_name}.{name}"] = mod
            spec.loader.exec_module(mod)
            loaded[name] = mod

        return types.SimpleNamespace(
            const=loaded["const"],
            api=loaded["api"],
            coordinator=loaded["coordinator"],
            light=loaded["light"],
            binary_sensor=loaded["binary_sensor"],
            ConfigEntry=sys.modules["homeassistant.config_entries"].ConfigEntry,
            ConfigEntryAuthFailed=sys.modules["homeassistant.exceptions"].ConfigEntryAuthFailed,
            EntityCategory=sys.modules["homeassistant.const"].EntityCategory,
        )
    finally:
        for name, old_mod in previous.items():
            if old_mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old_mod


mods = _load_modules()


class _FakeClient:
    def __init__(self) -> None:
        self.groups: list[Any] = []
        self.secret_colors: Any = []
        self.history: Any = []
        self.details_by_lamp: dict[int, Any] = {}

    async def get_groups(self):
        return self.groups

    async def get_secret_colors(self, group_id: str):
        if isinstance(self.secret_colors, Exception):
            raise self.secret_colors
        return list(self.secret_colors)

    async def get_notification_history(self, group_id: str, *, limit: int = 20):
        if isinstance(self.history, Exception):
            raise self.history
        return list(self.history)

    async def get_lamp_details(self, lamp_id: int, group_id: str):
        res = self.details_by_lamp.get(lamp_id)
        if isinstance(res, Exception):
            raise res
        return res


def _make_group(*, is_online: bool) -> Any:
    lamp = mods.api.LuvLinkLamp(
        id=1001,
        mac="AABBCCDDEEFF",
        name="Living Room",
        group_id="grp_abc",
        user_id=42,
        owned=True,
        is_online=is_online,
        color=170,
        sat=255,
        pattern=1,
        firmware_version="22250211",
    )
    return mods.api.LuvLinkGroup(
        id=10,
        group_id="grp_abc",
        name="Home Group",
        owned=True,
        owner_id=42,
        lamps=[lamp],
    )


@pytest.mark.asyncio
async def test_offline_debounce_ignores_brief_flaps_and_flips_after_grace():
    client = _FakeClient()
    coord = mods.coordinator.LuvLinkCoordinator(
        hass=None,
        config_entry=mods.ConfigEntry(),
        client=client,
    )
    now = [1000.0]
    coord._monotonic = lambda: now[0]

    # Online initially
    client.groups = [_make_group(is_online=True)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is True

    # Brief offline flap (< 90s) should keep effective state True
    now[0] = 1030.0
    client.groups = [_make_group(is_online=False)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is True

    now[0] = 1119.0  # 89s elapsed since 1030
    client.groups = [_make_group(is_online=False)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is True

    # Recovery clears the grace timer
    now[0] = 1125.0
    client.groups = [_make_group(is_online=True)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is True

    # New sustained offline period starts fresh at 1200
    now[0] = 1200.0
    client.groups = [_make_group(is_online=False)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is True

    # At exactly 90s elapsed (1290), flips to False
    now[0] = 1290.0
    client.groups = [_make_group(is_online=False)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is False

    # Reconnect flips immediately back to True
    now[0] = 1320.0
    client.groups = [_make_group(is_online=True)]
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is True


@pytest.mark.asyncio
async def test_offline_on_initial_poll_reports_false_immediately():
    client = _FakeClient()
    client.groups = [_make_group(is_online=False)]
    coord = mods.coordinator.LuvLinkCoordinator(
        hass=None,
        config_entry=mods.ConfigEntry(),
        client=client,
    )
    coord.data = await coord._async_update_data()
    assert coord.is_lamp_online(1001) is False


@pytest.mark.asyncio
async def test_partial_subrequest_failure_preserves_cached_data():
    client = _FakeClient()
    details = mods.api.LuvLinkLampDetails(
        brightness=200,
        fadeout_minutes=30,
        last_seen=datetime(2026, 12, 18, 16, 46, 51, tzinfo=timezone.utc),
    )
    secret = mods.api.LuvLinkSecretColor(1, "grp_abc", 0, 255, "Love you!")
    notif = mods.api.LuvLinkNotification(
        id=500,
        group_id="grp_abc",
        color=0,
        sat=255,
        description='"Love you!" to Home Group',
        sender_name="Alice",
        user_id_sent=42,
        created_at=datetime(2026, 12, 18, 16, 0, 0, tzinfo=timezone.utc),
    )

    client.groups = [_make_group(is_online=True)]
    client.secret_colors = [secret]
    client.history = [notif]
    client.details_by_lamp = {1001: details}

    coord = mods.coordinator.LuvLinkCoordinator(
        hass=None,
        config_entry=mods.ConfigEntry(),
        client=client,
    )
    fired: list[Any] = []
    coord.async_add_signal_listener(lambda g, e: fired.append(e))

    coord.data = await coord._async_update_data()
    assert coord.data.groups["grp_abc"].secret_colors == [secret]
    assert coord.data.groups["grp_abc"].history == [notif]
    assert coord.data.lamps[1001].details == details
    assert fired == []

    # Next poll: all three sub-requests fail with transient connection errors
    client.groups = [_make_group(is_online=True)]
    client.secret_colors = mods.api.LuvLinkConnectionError("secret colors timeout")
    client.history = mods.api.LuvLinkConnectionError("history timeout")
    client.details_by_lamp = {1001: mods.api.LuvLinkConnectionError("details timeout")}

    coord.data = await coord._async_update_data()
    assert coord.data.groups["grp_abc"].secret_colors == [secret]
    assert coord.data.groups["grp_abc"].history == [notif]
    assert coord.data.lamps[1001].details == details
    assert fired == []


@pytest.mark.asyncio
async def test_partial_subrequest_auth_error_triggers_reauth():
    client = _FakeClient()
    client.groups = [_make_group(is_online=True)]
    client.details_by_lamp = {1001: mods.api.LuvLinkAuthError("expired")}
    coord = mods.coordinator.LuvLinkCoordinator(
        hass=None,
        config_entry=mods.ConfigEntry(),
        client=client,
    )
    with pytest.raises(mods.ConfigEntryAuthFailed):
        await coord._async_update_data()


@pytest.mark.asyncio
async def test_light_available_even_when_cloud_is_online_false():
    client = _FakeClient()
    client.groups = [_make_group(is_online=False)]
    coord = mods.coordinator.LuvLinkCoordinator(
        hass=None,
        config_entry=mods.ConfigEntry(),
        client=client,
    )
    coord.data = await coord._async_update_data()

    entity = mods.light.LuvLinkLampLight(coord, 1001)
    assert entity.available is True

    coord.last_update_success = False
    assert entity.available is False


@pytest.mark.asyncio
async def test_online_binary_sensor_is_diagnostic_and_exposes_raw_cloud_flag():
    client = _FakeClient()
    last_seen = datetime(2026, 12, 18, 16, 46, 51, tzinfo=timezone.utc)
    client.groups = [_make_group(is_online=True)]
    client.details_by_lamp = {
        1001: mods.api.LuvLinkLampDetails(last_seen=last_seen)
    }

    coord = mods.coordinator.LuvLinkCoordinator(
        hass=None,
        config_entry=mods.ConfigEntry(),
        client=client,
    )
    now = [500.0]
    coord._monotonic = lambda: now[0]
    coord.data = await coord._async_update_data()

    sensor = mods.binary_sensor.LuvLinkLampOnlineBinarySensor(coord, 1001)
    assert sensor._attr_entity_category == mods.EntityCategory.DIAGNOSTIC
    assert sensor.is_on is True
    assert sensor.extra_state_attributes["cloud_is_online"] is True
    assert sensor.extra_state_attributes["last_seen"] == last_seen.isoformat()

    # Cloud flaps false within grace window: debounced state stays True, raw attr shows False
    now[0] = 530.0
    client.groups = [_make_group(is_online=False)]
    coord.data = await coord._async_update_data()
    assert sensor.is_on is True
    assert sensor.extra_state_attributes["cloud_is_online"] is False
