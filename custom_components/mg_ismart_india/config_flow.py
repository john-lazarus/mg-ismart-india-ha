from __future__ import annotations
import logging
from typing import Any
from aiohttp import ClientError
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

_LOGGER = logging.getLogger(__name__)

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
        self._reauth_phone: str | None = None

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

    def _show_account_form(self, phone: str, errors=None, *, step_id: str):
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PHONE, default=phone): str,
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors or {},
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None):
        """Change the account of this vehicle without replacing its config entry."""
        return await self._async_reconfigure_account(user_input, step_id="reconfigure")

    async def _async_reconfigure_account(
        self, user_input: dict[str, Any] | None, *, step_id: str
    ):
        """Validate and apply an account change from either entry point."""
        def show_form(phone: str, errors=None):
            return self._show_account_form(phone, errors, step_id=step_id)

        abort_prefix = "reauth" if step_id == "reauth_confirm" else "reconfigure"
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is None:
            return self.async_abort(reason=f"{abort_prefix}_entry_missing")
        old_phone = normalize_phone(entry.data[CONF_PHONE])
        if user_input is None:
            return show_form(old_phone)
        phone = user_input[CONF_PHONE].strip()
        password = user_input[CONF_PASSWORD]
        try:
            normalized = normalize_phone(phone)
        except MgIndiaApiError:
            normalized = ""
        # normalize_phone also keeps digits of other scripts.
        if not normalized or not normalized.isascii():
            return show_form(phone, {CONF_PHONE: "invalid_phone"})
        phone = normalized
        if not password:
            return show_form(phone, {"base": "invalid_auth"})
        switching = phone != old_phone
        if switching and self._account_password_conflicts(phone, password):
            return show_form(phone, {"base": "account_password_conflict"})

        # Preserve the entry's selected server, including an options override.
        server = {**entry.data, **entry.options}.get(CONF_SERVER, "auto")
        original = (entry.data[CONF_PHONE], entry.data[CONF_PASSWORD], entry.data[CONF_VIN])
        try:
            account = self.hass.data.get(DOMAIN, {}).get("accounts", {}).get(phone)
            # An already running destination account has one permitted session.
            # Reuse it under the per-vehicle lock if the supplied password agrees.
            # For a new account or password update, use a fresh client as in reauth.
            if switching and account:
                client = account["client"]
            else:
                client = MgIndiaClient(async_get_clientsession(self.hass), phone, password)
            async with client.for_vehicle(None, server=server):
                vehicles = await client.vehicles()
        except MgIndiaMfaRequired:
            return show_form(phone, {"base": "mfa_enabled"})
        except MgIndiaLoginRejected:
            return show_form(phone, {"base": "invalid_auth"})
        except (MgIndiaApiError, ClientError, TimeoutError):
            return show_form(phone, {"base": "cannot_connect"})
        except Exception:
            _LOGGER.exception("Unexpected error while changing the MG account")
            return show_form(phone, {"base": "unknown"})

        # The entry or credentials may have changed while the request awaited MG.
        current = self.hass.config_entries.async_get_entry(entry.entry_id)
        if current is None:
            return self.async_abort(reason=f"{abort_prefix}_entry_missing")
        if (
            (current.data[CONF_PHONE], current.data[CONF_PASSWORD], current.data[CONF_VIN])
            != original
            or {**current.data, **current.options}.get(CONF_SERVER, "auto") != server
        ):
            return self.async_abort(reason=f"{abort_prefix}_entry_changed")
        if current.data[CONF_VIN] not in {v.vin for v in vehicles}:
            return show_form(phone, {"base": "wrong_vehicle"})
        if switching and self._account_password_conflicts(phone, password):
            return show_form(phone, {"base": "account_password_conflict"})
        reason = "reconfigure_successful"
        if switching:
            settings = {**current.data, **current.options}
            # An entry not set up since 1.0.0 has controls on where a PIN is saved.
            if settings.get(CONF_ALLOW_CONTROLS, bool(settings.get(CONF_PIN_HASH))):
                reason = "reconfigure_successful_controls_off"
            self._apply_new_account(current, phone, password)
        else:
            # Passwords belong to accounts, not individual cars.
            self._apply_new_password(old_phone, password)
        return self.async_abort(reason=reason)

    def _account_password_conflicts(self, phone: str, password: str) -> bool:
        """Never silently change the password of the account the car is joining."""
        account = self.hass.data.get(DOMAIN, {}).get("accounts", {}).get(phone)
        if account is not None and account["client"].password != password:
            return True
        return any(
            normalize_phone(e.data[CONF_PHONE]) == phone
            and e.data[CONF_PASSWORD] != password
            for e in self.hass.config_entries.async_entries(DOMAIN)
        )

    def _apply_new_account(self, entry, phone: str, password: str) -> None:
        """Move this car only. Remote controls must be explicitly enabled again."""
        data = {
            **entry.data,
            CONF_PHONE: phone,
            CONF_PASSWORD: password,
            CONF_ALLOW_CONTROLS: False,
        }
        options = dict(entry.options)
        # Both data and options can contain a PIN or a control permission.
        data.pop(CONF_PIN_HASH, None)
        options.pop(CONF_PIN_HASH, None)
        if CONF_ALLOW_CONTROLS in options:
            options[CONF_ALLOW_CONTROLS] = False
        self.hass.data.get(DOMAIN, {}).get("kept", {}).pop(entry.entry_id, None)
        changed = self.hass.config_entries.async_update_entry(
            entry, data=data, options=options
        )
        # As in reauth, a loaded entry already has an update listener.
        if not entry.disabled_by and not (changed and entry.state is ConfigEntryState.LOADED):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None):
        errors = {}
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        if entry is None:
            return self.async_abort(reason="reauth_entry_missing")
        # The repair form may remain open while another flow changes this entry.
        # Do not interpret its old prefilled number as an intentional switch back.
        current_phone = normalize_phone(entry.data[CONF_PHONE])
        if self._reauth_phone is None:
            self._reauth_phone = current_phone
        elif self._reauth_phone != current_phone:
            return self.async_abort(reason="reauth_entry_changed")
        if user_input is not None:
            requested_phone = user_input.get(CONF_PHONE, current_phone).strip()
            try:
                normalized = normalize_phone(requested_phone)
            except MgIndiaApiError:
                normalized = ""
            if normalized != current_phone or not normalized.isascii():
                # Use the same vehicle, credentials, conflict, race and control
                # checks as Reconfigure. Keep the step id on retry so HA finishes
                # the existing reauth flow and removes its repair on success.
                return await self._async_reconfigure_account(
                    {**user_input, CONF_PHONE: requested_phone}, step_id="reauth_confirm"
                )
            password = user_input[CONF_PASSWORD]
            if not password:
                return self._show_account_form(
                    current_phone, {"base": "invalid_auth"}, step_id="reauth_confirm"
                )
            # Read once: Reconfigure can move the entry to another account while MG answers.
            phone = entry.data[CONF_PHONE]
            # A fresh client, so a refusal latched on the shared one cannot block the user's own sign-in.
            client = MgIndiaClient(async_get_clientsession(self.hass), phone, password)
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
                self._apply_new_password(phone, password)
                return self.async_abort(reason="reauth_successful")
        return self._show_account_form(
            current_phone, errors, step_id="reauth_confirm"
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
