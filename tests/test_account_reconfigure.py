"""Offline checks for account reconfiguration without changing vehicle identities."""
from __future__ import annotations

import asyncio
import contextlib
import copy
import types
from unittest.mock import AsyncMock

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from mg_ismart_india_client import (
    MgIndiaApiError,
    MgIndiaClient,
    MgIndiaLoginRejected,
    MgIndiaMfaRequired,
    Vehicle,
)

import custom_components.mg_ismart_india as mod
from custom_components.mg_ismart_india import config_flow
from custom_components.mg_ismart_india.coordinator import (
    ACCOUNT_CHANGED,
    MgIndiaCoordinator,
)

OLD = "9876543210"
NEW = "9123456780"


def _entry(eid="a", phone=OLD, vin="VIN_A", state=ConfigEntryState.LOADED,
           disabled_by=None, password="old"):
    return types.SimpleNamespace(
        entry_id=eid,
        title="Car",
        unique_id=vin,
        data={
            "phone": phone,
            "password": password,
            "vin": vin,
            "vehicle_name": "Car",
            "pin_hash": "data-pin",
            "allow_controls": True,
            "server": "old",
        },
        options={
            "pin_hash": "options-pin",
            "allow_controls": True,
            "scan_interval_parked": 60,
            "scan_interval_active": 10,
            "server": "new",
        },
        state=state,
        disabled_by=disabled_by,
        async_on_unload=lambda cb: None,
        add_update_listener=lambda cb: None,
    )


class _Harness:
    def __init__(self, monkeypatch, entries, vehicles=None, accounts=None):
        self.entries = entries
        self.vehicles = [Vehicle("VIN_A", "Car")] if vehicles is None else vehicles
        self.updates, self.reloads, self.created, self.reads = [], [], [], []
        self.on_read = lambda: None
        self.accounts = accounts or {}
        self.kept = {e.entry_id: object() for e in entries}
        harness = self

        class FakeClient:
            def __init__(self, session, phone, password):
                self.phone, self.password = phone, password
                harness.created.append((phone, password))

            @contextlib.asynccontextmanager
            async def for_vehicle(self, vin, pin_hash=None, *, server=None):
                assert vin is None and pin_hash is None
                harness.reads.append((self.phone, server))
                yield self

            async def vehicles(self):
                harness.on_read()
                if isinstance(harness.vehicles, Exception):
                    raise harness.vehicles
                return harness.vehicles

        self.FakeClient = FakeClient

        def update_entry(entry, **changes):
            self.updates.append((entry.entry_id, changes))
            changed = any(getattr(entry, k) != v for k, v in changes.items())
            for name, value in changes.items():
                setattr(entry, name, value)
            return changed

        self.hass = types.SimpleNamespace(
            data={mod.DOMAIN: {"accounts": self.accounts, "kept": self.kept}},
            config_entries=types.SimpleNamespace(
                async_get_entry=lambda eid: next((e for e in entries if e.entry_id == eid), None),
                async_entries=lambda domain: list(entries),
                async_update_entry=update_entry,
                async_schedule_reload=self.reloads.append,
                flow=types.SimpleNamespace(async_progress_by_handler=lambda *a, **k: []),
            ),
        )
        monkeypatch.setattr(config_flow, "MgIndiaClient", FakeClient)
        monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
        monkeypatch.setattr(
            config_flow.MgIndiaConfigFlow, "async_show_form",
            config_entries.data_entry_flow.FlowHandler.async_show_form,
        )
        self.flow = config_flow.MgIndiaConfigFlow()
        self.flow.hass = self.hass
        self.flow.flow_id = "test"
        self.flow.handler = mod.DOMAIN
        self.flow.context = {"source": "reconfigure", "entry_id": "a"}

    def submit(self, phone=NEW, password="new"):
        return asyncio.run(self.flow.async_step_reconfigure({"phone": phone, "password": password}))


def test_form_suggests_phone_but_never_password(monkeypatch):
    h = _Harness(monkeypatch, [_entry(phone="+91 98765 43210")])
    form = asyncio.run(h.flow.async_step_reconfigure())
    assert (form["type"], form["step_id"]) == ("form", "reconfigure")
    assert form["data_schema"]({"password": "entered"})["phone"] == OLD
    password_field = next(v for k, v in form["data_schema"].schema.items() if k.schema == "password")
    assert password_field.config["type"] == "password"
    assert h.created == h.reads == h.updates == []


@pytest.mark.parametrize(
    ("state", "disabled_by", "reloads"),
    [(ConfigEntryState.LOADED, None, []), (ConfigEntryState.SETUP_ERROR, None, ["a"]),
     (ConfigEntryState.NOT_LOADED, "user", [])],
)
def test_switch_only_this_vehicle_preserves_identity_and_settings(monkeypatch, state, disabled_by, reloads):
    a = _entry(state=state, disabled_by=disabled_by)
    b = _entry("b", OLD, "VIN_B")
    c = _entry("c", NEW, "VIN_C", password="new")
    before = copy.deepcopy([(e.data, e.options) for e in (a, b, c)])
    old_client = MgIndiaClient(None, OLD, "old")
    h = _Harness(monkeypatch, [a, b, c], accounts={OLD: {"client": old_client, "entries": {"a", "b"}}})
    result = h.submit()
    assert (result["type"], result["reason"]) == ("abort", "reconfigure_successful_controls_off")
    assert h.created == [(NEW, "new")] and h.reads == [(NEW, "new")]
    assert (a.entry_id, a.unique_id, a.title) == ("a", "VIN_A", "Car")
    assert a.data == {**{k: v for k, v in before[0][0].items() if k != "pin_hash"},
                      "phone": NEW, "password": "new", "allow_controls": False}
    assert a.options == {**{k: v for k, v in before[0][1].items() if k != "pin_hash"},
                         "allow_controls": False}
    assert (b.data, b.options) == before[1] and (c.data, c.options) == before[2]
    assert old_client.password == "old"
    assert set(h.kept) == {"b", "c"}
    assert [eid for eid, _ in h.updates] == ["a"] and h.reloads == reloads


@pytest.mark.parametrize(
    ("response", "error"),
    [(MgIndiaLoginRejected("refused"), "invalid_auth"),
     (MgIndiaMfaRequired("mfa"), "mfa_enabled"),
     (MgIndiaApiError("offline"), "cannot_connect"),
     (TimeoutError(), "cannot_connect"),
     ([Vehicle("OTHER", "Another car")], "wrong_vehicle"),
     ([], "wrong_vehicle")],
)
def test_bad_credentials_or_wrong_vehicle_write_nothing(monkeypatch, response, error):
    a = _entry()
    before = copy.deepcopy((a.data, a.options))
    h = _Harness(monkeypatch, [a], response)
    result = h.submit()
    assert (result["type"], result["step_id"], result["errors"]) == (
        "form", "reconfigure", {"base": error}
    )
    assert (a.data, a.options) == before
    assert h.updates == h.reloads == [] and "a" in h.kept
    assert result["data_schema"]({"password": "entered"})["phone"] == NEW


@pytest.mark.parametrize("phone", ["123", "+91 12345", "not-a-number", "१२३४५६७८९०"])
def test_invalid_phone_does_not_sign_in(monkeypatch, phone):
    h = _Harness(monkeypatch, [_entry()])
    assert h.submit(phone=phone)["errors"] == {"phone": "invalid_phone"}
    assert h.created == h.reads == h.updates == h.reloads == []


def test_existing_destination_uses_its_shared_client(monkeypatch):
    a, b = _entry(), _entry("b", NEW, "VIN_B", password="new")
    h = _Harness(monkeypatch, [a, b])
    shared = h.FakeClient(None, NEW, "new")
    h.created.clear()
    h.accounts[NEW] = {"client": shared, "entries": {"b"}}
    assert h.submit()["reason"] == "reconfigure_successful_controls_off"
    assert h.created == [] and h.reads == [(NEW, "new")]
    assert [eid for eid, _ in h.updates] == ["a"]
    assert h.accounts[NEW]["client"] is shared and b.data["password"] == "new"


def test_destination_password_conflict_does_not_attempt_login(monkeypatch):
    a, b = _entry(), _entry("b", NEW, "VIN_B", password="different")
    h = _Harness(monkeypatch, [a, b])
    assert h.submit()["errors"] == {"base": "account_password_conflict"}
    assert h.created == h.reads == h.updates == h.reloads == []


def test_same_phone_password_update_uses_account_reauth_semantics(monkeypatch):
    a = _entry(phone="+91 98765 43210")
    b = _entry("b", OLD, "VIN_B", state=ConfigEntryState.SETUP_ERROR)
    c = _entry("c", NEW, "VIN_C")
    before = copy.deepcopy([(e.data, e.options) for e in (a, b, c)])
    shared = MgIndiaClient(None, OLD, "old")
    h = _Harness(monkeypatch, [a, b, c], accounts={OLD: {"client": shared, "entries": {"a"}}})
    assert h.submit(phone=OLD)["reason"] == "reconfigure_successful"
    assert a.data == {**before[0][0], "password": "new"}
    assert b.data == {**before[1][0], "password": "new"}
    assert (c.data, c.options) == before[2]
    assert a.options == before[0][1] and b.options == before[1][1]
    assert shared.password == "new" and h.reloads == ["b"]
    assert h.created == [(OLD, "new")]


def test_entry_removed_or_changed_while_validating(monkeypatch):
    a = _entry()
    h = _Harness(monkeypatch, [a])
    h.on_read = lambda: h.entries.clear()
    assert h.submit()["reason"] == "reconfigure_entry_missing"
    assert h.updates == [] and h.reloads == []
    assert h.submit()["reason"] == "reconfigure_entry_missing"
    assert len(h.created) == 1
    h.entries.append(a)
    h.on_read = lambda: a.options.update(server="old")
    assert h.submit()["reason"] == "reconfigure_entry_changed"
    assert a.data["phone"] == OLD and h.updates == h.reloads == []


def _runtime(monkeypatch):
    async def ok(*args):
        return True

    async def nothing(self):
        pass

    monkeypatch.setattr(mod, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", nothing)
    return types.SimpleNamespace(
        data={},
        config_entries=types.SimpleNamespace(async_forward_entry_setups=ok, async_unload_platforms=ok),
    )


@pytest.mark.parametrize("loaded", [True, False])
def test_cached_client_never_crosses_accounts_even_if_server_changes(monkeypatch, loaded):
    hass = _runtime(monkeypatch)
    a = _entry()

    async def run():
        if loaded:
            await mod.async_setup_entry(hass, a)
            old = hass.data[mod.DOMAIN]["a"]["client"]
            await mod.async_unload_entry(hass, a)
        else:
            async def refuse(self):
                raise ConfigEntryAuthFailed
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", refuse)
                with pytest.raises(ConfigEntryAuthFailed):
                    await mod.async_setup_entry(hass, a)
            old = hass.data[mod.DOMAIN]["kept"]["a"][0]
        a.data.update(phone=NEW, password="new")
        a.options.update(server="old")
        await mod.async_setup_entry(hass, a)
        new = hass.data[mod.DOMAIN]["a"]["client"]
        assert new is not old and new.phone == NEW and new.password == "new"
        assert OLD not in hass.data[mod.DOMAIN]["accounts"]

    asyncio.run(run())


def test_reload_moves_membership_without_disturbing_existing_clients(monkeypatch):
    hass = _runtime(monkeypatch)
    a, b, c = _entry(), _entry("b", OLD, "VIN_B"), _entry("c", NEW, "VIN_C", password="new")

    async def run():
        for entry in (a, b, c):
            await mod.async_setup_entry(hass, entry)
        runtime = hass.data[mod.DOMAIN]
        old, new = runtime["b"]["client"], runtime["c"]["client"]
        assert runtime["a"]["client"] is old and old is not new
        a.data.update(phone=NEW, password="new")
        await mod.async_unload_entry(hass, a)
        await mod.async_setup_entry(hass, a)
        assert runtime["a"]["client"] is new
        assert runtime["b"]["client"] is old and runtime["c"]["client"] is new
        assert runtime["accounts"][OLD]["entries"] == {"b"}
        assert runtime["accounts"][NEW]["entries"] == {"a", "c"}

    asyncio.run(run())


@pytest.mark.parametrize("kind", ["poll", "command"])
def test_waiting_old_account_operation_is_not_sent(monkeypatch, kind):
    hass = _runtime(monkeypatch)
    a = _entry()

    async def run():
        await mod.async_setup_entry(hass, a)
        coordinator = hass.data[mod.DOMAIN]["a"]["coordinator"]
        coordinator.async_update_listeners = lambda: None
        operation = AsyncMock()
        coordinator._fetch = operation
        coordinator.async_request_refresh = AsyncMock()
        async with coordinator.client.for_vehicle("VIN_B"):
            task = asyncio.create_task(
                coordinator._async_update_data() if kind == "poll"
                else coordinator.async_run_command("Lock doors", operation)
            )
            await asyncio.sleep(0)
            a.data.update(phone=NEW, password="new")
        with pytest.raises(UpdateFailed if kind == "poll" else HomeAssistantError, match=ACCOUNT_CHANGED):
            await task
        operation.assert_not_awaited()

    asyncio.run(run())
