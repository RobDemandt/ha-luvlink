"""Unit tests for diagnostics redaction and config flow password selectors."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
import importlib.util
import json
from pathlib import Path
import sys
import types
from typing import Any

import pytest

COMPONENT_DIR = (
    Path(__file__).resolve().parents[1] / "custom_components" / "luvlink"
)

REDACTED = "**REDACTED**"


def _async_redact_data(data: Any, to_redact: Iterable[Any]) -> Any:
    """Minimal faithful replica of Home Assistant's async_redact_data."""
    to_redact_set = set(to_redact)
    if isinstance(data, Mapping):
        return {
            key: (
                REDACTED
                if key in to_redact_set
                else _async_redact_data(value, to_redact_set)
            )
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [_async_redact_data(item, to_redact_set) for item in data]
    if isinstance(data, tuple):
        return tuple(_async_redact_data(item, to_redact_set) for item in data)
    return data


def _install_stubs() -> dict[str, types.ModuleType | None]:
    """Install minimal Home Assistant and voluptuous stubs for standalone testing."""
    previous: dict[str, types.ModuleType | None] = {}

    def _register(name: str, mod: types.ModuleType) -> None:
        previous[name] = sys.modules.get(name)
        sys.modules[name] = mod

    class _TextSelectorType(StrEnum):
        EMAIL = "email"
        PASSWORD = "password"
        TEXT = "text"

    @dataclass
    class _TextSelectorConfig:
        type: _TextSelectorType = _TextSelectorType.TEXT

    @dataclass
    class _TextSelector:
        config: _TextSelectorConfig

    class _ConfigFlow:
        def __init_subclass__(cls, **kwargs: Any) -> None:
            super().__init_subclass__()

        def async_show_form(
            self,
            *,
            step_id: str,
            data_schema: Any = None,
            errors: dict[str, str] | None = None,
            description_placeholders: dict[str, str] | None = None,
        ) -> dict[str, Any]:
            return {
                "type": "form",
                "step_id": step_id,
                "data_schema": data_schema,
                "errors": errors or {},
                "description_placeholders": description_placeholders or {},
            }

    class _OptionsFlow:
        pass

    class _Required:
        def __init__(self, key: str, default: Any = None) -> None:
            self.schema = key
            self.default = default

        def __hash__(self) -> int:
            return hash(self.schema)

        def __eq__(self, other: object) -> bool:
            if isinstance(other, _Required):
                return self.schema == other.schema
            return self.schema == other

    class _Schema:
        def __init__(self, schema: dict[Any, Any]) -> None:
            self.schema = schema

    vol = types.ModuleType("voluptuous")
    vol.Schema = _Schema  # type: ignore[attr-defined]
    vol.Required = _Required  # type: ignore[attr-defined]
    vol.All = lambda *args: args  # type: ignore[attr-defined]
    vol.Coerce = lambda typ: typ  # type: ignore[attr-defined]
    vol.Range = lambda **kwargs: kwargs  # type: ignore[attr-defined]
    _register("voluptuous", vol)

    ha = types.ModuleType("homeassistant")
    _register("homeassistant", ha)

    components = types.ModuleType("homeassistant.components")
    _register("homeassistant.components", components)

    diagnostics = types.ModuleType("homeassistant.components.diagnostics")
    diagnostics.async_redact_data = _async_redact_data  # type: ignore[attr-defined]
    _register("homeassistant.components.diagnostics", diagnostics)

    config_entries = types.ModuleType("homeassistant.config_entries")
    config_entries.ConfigEntry = object  # type: ignore[attr-defined]
    config_entries.ConfigFlow = _ConfigFlow  # type: ignore[attr-defined]
    config_entries.ConfigFlowResult = dict  # type: ignore[attr-defined]
    config_entries.OptionsFlow = _OptionsFlow  # type: ignore[attr-defined]
    _register("homeassistant.config_entries", config_entries)

    const = types.ModuleType("homeassistant.const")
    const.CONF_EMAIL = "email"  # type: ignore[attr-defined]
    const.CONF_PASSWORD = "password"  # type: ignore[attr-defined]
    _register("homeassistant.const", const)

    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object  # type: ignore[attr-defined]
    core.callback = lambda fn: fn  # type: ignore[attr-defined]
    _register("homeassistant.core", core)

    helpers = types.ModuleType("homeassistant.helpers")
    _register("homeassistant.helpers", helpers)

    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client.async_get_clientsession = lambda hass: None  # type: ignore[attr-defined]
    _register("homeassistant.helpers.aiohttp_client", aiohttp_client)

    selector = types.ModuleType("homeassistant.helpers.selector")
    selector.TextSelector = _TextSelector  # type: ignore[attr-defined]
    selector.TextSelectorConfig = _TextSelectorConfig  # type: ignore[attr-defined]
    selector.TextSelectorType = _TextSelectorType  # type: ignore[attr-defined]
    _register("homeassistant.helpers.selector", selector)

    return previous


def _load_modules() -> types.SimpleNamespace:
    previous = _install_stubs()
    try:
        pkg_name = "luvlink_diag_cf_test"
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(COMPONENT_DIR)]
        pkg.LuvLinkConfigEntry = Any  # type: ignore[attr-defined]
        sys.modules[pkg_name] = pkg

        loaded: dict[str, types.ModuleType] = {}
        for name in ("const", "api", "diagnostics", "config_flow"):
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
            diagnostics=loaded["diagnostics"],
            config_flow=loaded["config_flow"],
            TextSelector=sys.modules["homeassistant.helpers.selector"].TextSelector,
            TextSelectorType=sys.modules["homeassistant.helpers.selector"].TextSelectorType,
        )
    finally:
        for name, old_mod in previous.items():
            if old_mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = old_mod


mods = _load_modules()


@pytest.mark.asyncio
async def test_diagnostics_redacts_account_identifiers_and_personal_text():
    lamp = mods.api.LuvLinkLamp(
        id=1001,
        mac="AABBCCDDEEFF",
        name="Alice's Bedroom Lamp",
        group_id="grp_abc",
        user_id=98765,
        owned=True,
        is_online=True,
        color=170,
        sat=255,
        pattern=1,
        firmware_version="22250211",
        location="Amsterdam",
        wifi="AliceHomeWiFi",
        details=mods.api.LuvLinkLampDetails(brightness=200, fadeout_minutes=15),
    )
    group = mods.api.LuvLinkGroup(
        id=10,
        group_id="grp_abc",
        name="Alice & Bob Family",
        owned=True,
        owner_id=54321,
        lamps=[lamp],
        secret_colors=[
            mods.api.LuvLinkSecretColor(
                id=1,
                group_id="grp_abc",
                color=0,
                sat=255,
                description="Thinking of Alice!",
            )
        ],
        history=[
            mods.api.LuvLinkNotification(
                id=500,
                group_id="grp_abc",
                color=0,
                sat=255,
                description='"Thinking of Alice!" to Alice & Bob Family',
                sender_name="Bob",
                user_id_sent=67890,
                created_at=datetime(2026, 12, 18, 16, 0, 0, tzinfo=timezone.utc),
            )
        ],
    )

    coordinator = types.SimpleNamespace(
        data=types.SimpleNamespace(
            groups={"grp_abc": group},
            lamps={1001: lamp},
        ),
        is_lamp_online=lambda lamp_id: True,
    )
    entry = types.SimpleNamespace(
        data={
            "email": "alice@example.com",
            "token": "super-secret-jwt",
            "user_id": 98765,
        },
        options={"scan_interval": 30, "enable_websocket": True},
        runtime_data=coordinator,
    )

    result = await mods.diagnostics.async_get_config_entry_diagnostics(None, entry)

    assert result["entry_data"]["email"] == REDACTED
    assert result["entry_data"]["token"] == REDACTED
    assert result["entry_data"]["user_id"] == REDACTED

    group_out = result["groups"]["grp_abc"]
    assert group_out["name"] == REDACTED
    assert group_out["owner_id"] == REDACTED

    lamp_out = group_out["lamps"][0]
    assert lamp_out["name"] == REDACTED
    assert lamp_out["user_id"] == REDACTED
    assert lamp_out["mac"] == REDACTED
    assert lamp_out["wifi"] == REDACTED
    assert lamp_out["location"] == REDACTED
    assert lamp_out["is_online"] is True
    assert lamp_out["firmware_version"] == "22250211"
    assert lamp_out["details"]["brightness"] == 200

    assert group_out["secret_colors"][0]["description"] == REDACTED
    assert group_out["history"][0]["description"] == REDACTED
    assert group_out["history"][0]["sender_name"] == REDACTED
    assert group_out["history"][0]["user_id_sent"] == REDACTED

    serialized = json.dumps(result, default=str)
    for sensitive in (
        "alice@example.com",
        "super-secret-jwt",
        "98765",
        "54321",
        "67890",
        "AABBCCDDEEFF",
        "AliceHomeWiFi",
        "Amsterdam",
        "Alice",
        "Bob",
    ):
        assert sensitive not in serialized


def _get_field_validator(schema: Any, field_name: str) -> Any:
    for key, validator in schema.schema.items():
        if getattr(key, "schema", key) == field_name:
            return validator
    raise AssertionError(f"Field {field_name!r} not found in schema")


@pytest.mark.asyncio
async def test_config_flow_password_fields_use_password_text_selector():
    flow = mods.config_flow.LuvLinkConfigFlow()

    user_form = await flow.async_step_user()
    user_pw_validator = _get_field_validator(user_form["data_schema"], "password")
    assert isinstance(user_pw_validator, mods.TextSelector)
    assert user_pw_validator.config.type == mods.TextSelectorType.PASSWORD

    flow._get_reauth_entry = lambda: types.SimpleNamespace(
        data={"email": "alice@example.com"}
    )
    reauth_form = await flow.async_step_reauth_confirm()
    reauth_pw_validator = _get_field_validator(reauth_form["data_schema"], "password")
    assert isinstance(reauth_pw_validator, mods.TextSelector)
    assert reauth_pw_validator.config.type == mods.TextSelectorType.PASSWORD
