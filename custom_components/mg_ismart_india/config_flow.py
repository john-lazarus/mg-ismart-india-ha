from __future__ import annotations
from typing import Any
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from mg_ismart_india_client import (
    MgIndiaApiError,
    MgIndiaClient,
    MgIndiaLoginRejected,
    MgIndiaMfaRequired,
    hash_control_pin,
)
from mg_ismart_india_client.crypto import normalize_phone
from .const import (
    CONF_ALLOW_CONTROLS,
    CONF_PASSWORD,
    CONF_PHONE,
    CONF_PIN_HASH,
    CONF_SCAN_INTERVAL_ACTIVE,
    CONF_SCAN_INTERVAL_PARKED,
    CONF_SERVER,
    CONF_VEHICLE_NAME,
    CONF_VIN,
    DEFAULT_SCAN_INTERVAL_ACTIVE,
    DEFAULT_SCAN_INTERVAL_PARKED,
    DOMAIN,
    SERVERS,
)

SERVER_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=SERVERS, translation_key=CONF_SERVER, mode=SelectSelectorMode.DROPDOWN
    )
)


def options_from_user_input(user_input: dict[str, Any]) -> dict[str, Any]:
    out = {
        k: user_input[k]
        for k in (
            CONF_ALLOW_CONTROLS,
            CONF_SCAN_INTERVAL_PARKED,
            CONF_SCAN_INTERVAL_ACTIVE,
            CONF_SERVER,
        )
        if k in user_input
    }
    if user_input.get("clear_pin"):
        out[CONF_PIN_HASH] = ""
    elif user_input.get("pin"):
        out[CONF_PIN_HASH] = hash_control_pin(user_input["pin"].strip())
    return out


class MgIndiaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    def async_get_options_flow(config_entry):
        return MgIndiaOptionsFlow()

    def __init__(self):
        self._base = {}
        self._vehicles = []

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        errors = {}
        if user_input:
            base = {
                CONF_PHONE: user_input[CONF_PHONE],
                CONF_PASSWORD: user_input[CONF_PASSWORD],
                CONF_ALLOW_CONTROLS: user_input.get(CONF_ALLOW_CONTROLS, False),
                CONF_SERVER: user_input.get(CONF_SERVER, "auto"),
            }
            pin = (user_input.get("pin") or "").strip()
            if pin:
                try:
                    base[CONF_PIN_HASH] = hash_control_pin(pin)
                except MgIndiaApiError:
                    errors["pin"] = "invalid_pin"
        if user_input and not errors:
            try:
                client = MgIndiaClient(
                    async_get_clientsession(self.hass),
                    user_input[CONF_PHONE],
                    user_input[CONF_PASSWORD],
                    server=base[CONF_SERVER],
                )
                vehicles = await client.vehicles()
                if not vehicles:
                    raise MgIndiaApiError("No vehicles returned")
                self._base = base
                self._vehicles = vehicles
                if len(vehicles) == 1:
                    v = vehicles[0]
                    data = {**self._base, CONF_VIN: v.vin, CONF_VEHICLE_NAME: v.name}
                    await self.async_set_unique_id(v.vin)
                    self._abort_if_unique_id_configured()
                    return self.async_create_entry(title=v.name, data=data)
                return await self.async_step_vehicle()
            except MgIndiaMfaRequired:
                errors["base"] = "mfa_enabled"
            except Exception:
                errors["base"] = "cannot_connect"
        schema = vol.Schema(
            {
                vol.Required(CONF_PHONE): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Optional(CONF_ALLOW_CONTROLS, default=False): bool,
                vol.Optional("pin"): str,
                vol.Optional(CONF_SERVER, default="auto"): SERVER_SELECTOR,
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_vehicle(self, user_input=None):
        if user_input:
            v = next(x for x in self._vehicles if x.vin == user_input[CONF_VIN])
            await self.async_set_unique_id(v.vin)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=v.name,
                data={**self._base, CONF_VIN: v.vin, CONF_VEHICLE_NAME: v.name},
            )
        return self.async_show_form(
            step_id="vehicle",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_VIN): vol.In(
                        {v.vin: f"{v.name} ({v.vin[-6:]})" for v in self._vehicles}
                    )
                }
            ),
        )

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None):
        errors = {}
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is None:
            return self.async_abort(reason="reauth_entry_missing")
        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            # A fresh client, so a refusal latched on the shared one cannot block the user's own sign-in.
            client = MgIndiaClient(
                async_get_clientsession(self.hass), entry.data[CONF_PHONE], password
            )
            server = {**entry.data, **entry.options}.get(CONF_SERVER, "auto")
            try:
                # No VIN bound, so a car missing from the list reads as the wrong account.
                async with client.for_vehicle(None, server=server):
                    vehicles = await client.vehicles()
            except MgIndiaMfaRequired:
                errors["base"] = "mfa_enabled"
            except MgIndiaLoginRejected:
                errors["base"] = "invalid_auth"
            except Exception:
                errors["base"] = "cannot_connect"
            else:
                if entry.data[CONF_VIN] not in {v.vin for v in vehicles}:
                    return self.async_abort(reason="wrong_vehicle")
                self._apply_new_password(entry.data[CONF_PHONE], password)
                return self.async_abort(reason="reauth_successful")
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
        )

    def _apply_new_password(self, phone: str, password: str) -> None:
        """Give every entry of this MG account the confirmed password; reload each enabled one once."""
        phone = normalize_phone(phone)
        account = self.hass.data.get(DOMAIN, {}).get("accounts", {}).get(phone)
        if account is not None:
            account["client"].password = password
            account["client"].reset_login_rejection()
        for e in self.hass.config_entries.async_entries(DOMAIN):
            if normalize_phone(e.data[CONF_PHONE]) != phone:
                continue
            # The user confirmed the password, so no earlier refusal carries over.
            self.hass.data.get(DOMAIN, {}).get("kept", {}).pop(e.entry_id, None)
            changed = self.hass.config_entries.async_update_entry(
                e, data={**e.data, CONF_PASSWORD: password}
            )
            # A loaded entry whose data changed is reloaded by its own update listener.
            if not e.disabled_by and not (changed and e.state is ConfigEntryState.LOADED):
                self.hass.config_entries.async_schedule_reload(e.entry_id)


class MgIndiaOptionsFlow(config_entries.OptionsFlow):
    def _reload_failed_entry(self, options: dict[str, Any]) -> None:
        """An entry that failed to set up has no update listener to apply a new server."""
        entry = self.config_entry
        old = {**entry.data, **entry.options}.get(CONF_SERVER, "auto")
        if entry.state is ConfigEntryState.LOADED or options.get(CONF_SERVER, old) == old:
            return
        # Saved first, so that the reload reads the new choice.
        self.hass.config_entries.async_update_entry(entry, options=options)
        self.hass.config_entries.async_schedule_reload(entry.entry_id)

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        errors = {}
        if user_input is not None:
            try:
                options = {**self.config_entry.options}
                options.update(options_from_user_input(user_input))
                self._reload_failed_entry(options)
                return self.async_create_entry(title="", data=options)
            except MgIndiaApiError:
                errors["pin"] = "invalid_pin"
        opts = {**self.config_entry.data, **self.config_entry.options}
        has_pin = bool(opts.get(CONF_PIN_HASH))
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_ALLOW_CONTROLS,
                        # An entry not set up since 1.0.0 has no choice saved yet.
                        default=opts.get(CONF_ALLOW_CONTROLS, has_pin),
                    ): bool,
                    vol.Optional("pin"): str,
                    vol.Optional("clear_pin", default=False): bool,
                    vol.Optional(
                        CONF_SERVER, default=opts.get(CONF_SERVER, "auto")
                    ): SERVER_SELECTOR,
                    vol.Optional(
                        CONF_SCAN_INTERVAL_PARKED,
                        default=opts.get(
                            CONF_SCAN_INTERVAL_PARKED, DEFAULT_SCAN_INTERVAL_PARKED
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=5, max=1440)),
                    vol.Optional(
                        CONF_SCAN_INTERVAL_ACTIVE,
                        default=opts.get(
                            CONF_SCAN_INTERVAL_ACTIVE, DEFAULT_SCAN_INTERVAL_ACTIVE
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
                }
            ),
            errors=errors,
            description_placeholders={
                "pin_status": "configured" if has_pin else "not configured"
            },
        )
