"""USB/TCP setup and options flows. Validation never opens the capture port."""

import glob
import os

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import selector

from .const import DEFAULTS, DOMAIN


def _serial_devices() -> list[str]:
    from serialx import list_serial_ports

    return sorted(set(glob.glob("/dev/serial/by-id/*")) | {port.device for port in list_serial_ports()})


def _select(field: str, values: list[str], *, custom_value: bool = False) -> selector.SelectSelector:
    config = {"options": values, "mode": selector.SelectSelectorMode.DROPDOWN}
    if custom_value:
        config["custom_value"] = True
    else:
        config["translation_key"] = field
    return selector.SelectSelector(selector.SelectSelectorConfig(**config))


def _integer(low: int, high: int) -> vol.All:
    return vol.All(vol.Coerce(int), vol.Range(min=low, max=high))


def _device(value: str) -> str:
    value = value.strip()
    if not value.startswith("/dev/") or "://" in value:
        raise vol.Invalid("Use a local /dev device path")
    return value


def _host(value: str) -> str:
    value = value.strip()
    if not value or any(char.isspace() or char in "/[]" for char in value):
        raise vol.Invalid("Use an address or hostname")
    return value


def _endpoint(data: dict) -> tuple:
    if data["connection"] == "usb":
        return "usb", os.path.realpath(data["device"])
    return "tcp", data["host"].rstrip(".").lower(), data["port"]


class _Settings:
    """Shared forms for first-time setup and changes to an existing entry."""

    connection = "usb"
    _capture_data: dict

    def _values(self) -> dict:
        return DEFAULTS.copy()

    async def _connection_form(self, step: str, user_input: dict | None) -> ConfigFlowResult:
        if user_input is not None:
            self.connection = user_input["connection"]
            return await self._details(None)
        return self.async_show_form(step_id=step, data_schema=vol.Schema({
            vol.Required("connection", default=self._values()["connection"]):
                _select("connection", ["usb", "tcp"]),
        }))

    async def async_step_usb(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Configure the local serial capture."""
        self.connection = "usb"
        return await self._details(user_input)

    async def async_step_tcp(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Configure transparent TCP capture."""
        self.connection = "tcp"
        return await self._details(user_input)

    async def _details(self, user_input: dict | None) -> ConfigFlowResult:
        errors = {}
        values = {**self._values(), **(user_input or {})}
        if user_input is not None:
            data = {**values, "connection": self.connection}
            advanced = data.pop("advanced", False)
            try:
                if self.connection == "usb":
                    data["device"] = _device(data["device"])
                else:
                    data["host"] = _host(data["host"])
            except vol.Invalid:
                errors["device" if self.connection == "usb" else "host"] = "invalid_endpoint"
            if not errors:
                entries = self.hass.config_entries.async_entries(DOMAIN)
                current = self.config_entry.entry_id if isinstance(self, config_entries.OptionsFlow) else None
                others = [{**DEFAULTS, **entry.data, **entry.options} for entry in entries
                          if entry.entry_id != current]
                endpoint, *occupied = await self.hass.async_add_executor_job(
                    lambda: [_endpoint(item) for item in (data, *others)]
                )
                if endpoint in occupied:
                    errors["base"] = "already_configured"
                else:
                    if advanced:
                        self._capture_data = data
                        return await self.async_step_advanced()
                    return self._finish(data)
        fields = {}
        if self.connection == "usb":
            devices = await self.hass.async_add_executor_job(_serial_devices)
            fields.update(
                device=_select("device", sorted(set(devices) | {values["device"]}), custom_value=True),
            )
        else:
            fields.update(host=str, port=_integer(1, 65535))
        fields["advanced"] = bool
        return self.async_show_form(step_id=self.connection, errors=errors,
                                    data_schema=vol.Schema({
                                        vol.Required(key, default=values.get(key, False)): validator
                                        for key, validator in fields.items()
                                    }))

    async def async_step_advanced(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Customize the saved preset or options before submitting the entry."""
        if user_input is not None:
            return self._finish({**self._capture_data, **user_input})
        fields = {}
        if self.connection == "usb":
            fields.update(
                baudrate=_integer(1200, 115200),
                parity=_select("parity", ["N", "E", "O"]),
                stopbits=_select("stopbits", ["1", "1.5", "2"]),
                databits=_integer(5, 8),
            )
        fields.update(
            slave=_integer(1, 247),
            mode=_select("mode", ["meter", "raw"]),
            byte_order=_select("byte_order", ["big", "little"]),
            word_order=_select("word_order", ["big", "little"]),
            debug=bool, discover=bool, unknown_limit=_integer(1, 100),
            stale_after=_integer(5, 86400),
        )
        return self.async_show_form(step_id="advanced",
                                    data_schema=vol.Schema({
                                        vol.Required(key, default=self._capture_data[key]): validator
                                        for key, validator in fields.items()
                                    }))


class ConfigFlow(_Settings, config_entries.ConfigFlow, domain=DOMAIN):
    """Create an integration entry for one capture endpoint."""

    VERSION = 1

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Select USB or TCP."""
        return await self._connection_form("user", user_input)

    def _finish(self, data: dict) -> ConfigFlowResult:
        return self.async_create_entry(title="SDM630 V3", data=data)

    @staticmethod
    def async_get_options_flow(config_entry: config_entries.ConfigEntry) -> config_entries.OptionsFlow:
        """Return the configuration editor."""
        return OptionsFlow()


class OptionsFlow(_Settings, config_entries.OptionsFlow):
    """Edit the existing entry in place."""

    def _values(self) -> dict:
        return {**DEFAULTS, **self.config_entry.data, **self.config_entry.options}

    async def async_step_init(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Select which capture connection to configure."""
        return await self._connection_form("init", user_input)

    def _finish(self, data: dict) -> ConfigFlowResult:
        return self.async_create_entry(title="", data=data)

