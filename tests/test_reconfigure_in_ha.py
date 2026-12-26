"""The Reconfigure step in a real Home Assistant. Only the MG client is faked."""
from __future__ import annotations

import contextlib
import json
import pathlib

import pytest
import voluptuous as vol

pytest.importorskip("pytest_homeassistant_custom_component")

from aiohttp import ClientError
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from mg_ismart_india_client import (
    Capabilities,
    MgIndiaApiError,
    MgIndiaLoginRejected,
    MgIndiaMfaRequired,
    Snapshot,
    Status,
    Vehicle,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.mg_ismart_india as mod
from custom_components.mg_ismart_india import config_flow

OLD = "9876543210"
NEW = "9123456780"
STRINGS = json.loads(
    (pathlib.Path(mod.__file__).parent / "translations" / "en.json").read_text("utf-8")
)["config"]


@pytest.fixture(autouse=True)
def _no_running_home_assistant(enable_custom_integrations):
    """Replace the stand-in patches of conftest.py: here Home Assistant is real."""


class MG:
    """What the fake MG answers, and every client made to ask it."""

    def __init__(self):
        self.cars = ["VIN_A", "VIN_B", "VIN_C"]
        self.error = None
        self.errors_by_phone = {}
        self.on_read = None
        self.clients = []


@pytest.fixture
def mg(monkeypatch):
    server = MG()

    class Client:
        def __init__(self, session, phone, password, **kwargs):
            self.phone, self.password = phone, password
            self.vin = self.vehicle = None
            self.calls = 0
            server.clients.append(self)

        @contextlib.asynccontextmanager
        async def for_vehicle(self, vin, pin_hash=None, *, server=None):
            self.vin = vin
            yield self

        async def vehicles(self):
            self.calls += 1
            if server.on_read:
                await server.on_read()
            if self.phone in server.errors_by_phone:
                raise server.errors_by_phone[self.phone]
            if server.error:
                raise server.error
            cars = [Vehicle(vin, f"Car {vin[-1]}") for vin in server.cars]
            self.vehicle = next((c for c in cars if c.vin == self.vin), None)
            return cars

        async def snapshot(self):
            self.calls += 1
            caps = Capabilities(
                climate=True, door_lock=True, find_my_car=True, sunroof=True,
                window_param_ids=(9,),
            )
            return Snapshot(self.vehicle, caps, Status())

        def reset_login_rejection(self):
            pass

    monkeypatch.setattr(mod, "MgIndiaClient", Client)
    monkeypatch.setattr(config_flow, "MgIndiaClient", Client)
    return server


@pytest.fixture
def setups(monkeypatch):
    """The entry id of every setup, so reloads can be counted."""
    seen = []
    real = mod.async_setup_entry

    async def spy(hass, entry):
        seen.append(entry.entry_id)
        return await real(hass, entry)

    monkeypatch.setattr(mod, "async_setup_entry", spy)
    return seen


def _entry(vin="VIN_A", phone=OLD, password="old", data=None, **kwargs):
    return MockConfigEntry(
        domain=mod.DOMAIN,
        title=f"Car {vin[-1]}",
        unique_id=vin,
        data={
            "phone": phone, "password": password, "vin": vin,
            "vehicle_name": f"Car {vin[-1]}", "allow_controls": True,
            "pin_hash": "data-pin", **(data or {}),
        },
        options={
            "scan_interval_parked": 90, "scan_interval_active": 7,
            "pin_hash": "pin", "allow_controls": True,
        },
        **kwargs,
    )


async def _add(hass, *entries):
    for entry in entries:
        entry.add_to_hass(hass)
        # Setting up the first entry of a domain sets up all of them.
        if entry.state is ConfigEntryState.NOT_LOADED and not entry.disabled_by:
            assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _open(hass, entry):
    form = await entry.start_reconfigure_flow(hass)
    assert (form["type"], form["step_id"], form["errors"]) == ("form", "reconfigure", {})
    return form


async def _submit(hass, form, phone=NEW, password="new"):
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"phone": phone, "password": password}
    )
    await hass.async_block_till_done()
    if result["type"] == "abort":
        assert result["reason"] in STRINGS["abort"]
    else:
        assert all(key in STRINGS["error"] for key in result["errors"].values())
    return result


def _registries(hass, entry):
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return (
        sorted((e.entity_id, e.unique_id, e.device_id) for e in entities),
        sorted(d.id for d in devices),
    )


def _snapshot(hass):
    return [(e.entry_id, dict(e.data), dict(e.options))
            for e in hass.config_entries.async_entries(mod.DOMAIN)]


async def test_switch_keeps_the_vehicle_and_turns_controls_off(hass, mg, setups):
    entry = _entry()
    await _add(hass, entry)
    identity = (entry.entry_id, entry.unique_id, entry.title)
    registries = _registries(hass, entry)
    assert registries[0] and len(registries[1]) == 1
    old_client = hass.data[mod.DOMAIN][entry.entry_id]["client"]
    old_calls, setups[:] = old_client.calls, []

    result = await _submit(hass, await _open(hass, entry), phone="+91 91234 56780")

    assert result["reason"] == "reconfigure_successful_controls_off"
    assert hass.config_entries.async_entries(mod.DOMAIN) == [entry]
    assert (entry.entry_id, entry.unique_id, entry.title) == identity
    assert _registries(hass, entry) == registries
    assert (entry.data["phone"], entry.data["password"]) == (NEW, "new")
    assert entry.data["allow_controls"] is False
    assert "pin_hash" not in entry.data
    assert dict(entry.options) == {
        "scan_interval_parked": 90, "scan_interval_active": 7, "allow_controls": False,
    }
    assert setups == [entry.entry_id] and entry.state is ConfigEntryState.LOADED
    runtime = hass.data[mod.DOMAIN][entry.entry_id]
    assert (runtime["client"].phone, runtime["client"].password) == (NEW, "new")
    await runtime["coordinator"].async_refresh()
    assert runtime["coordinator"].last_update_success
    assert old_client.calls == old_calls


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ({"allow_controls": False}, "reconfigure_successful"),
        # From before 1.0.0: no choice saved, so a saved PIN means controls were on.
        ({"allow_controls": None}, "reconfigure_successful_controls_off"),
    ],
)
async def test_closing_message_of_a_switch(hass, mg, data, reason):
    saved = {**_entry().data, **data}
    if saved["allow_controls"] is None:
        del saved["allow_controls"]
    entry = MockConfigEntry(
        domain=mod.DOMAIN, unique_id="VIN_A", data=saved, disabled_by=ConfigEntryDisabler.USER
    )
    await _add(hass, entry)
    assert (await _submit(hass, await _open(hass, entry)))["reason"] == reason
    assert entry.data["phone"] == NEW and entry.data["allow_controls"] is False


async def test_switch_reloads_an_entry_that_failed_to_set_up(hass, mg, setups):
    entry = _entry()
    entry.add_to_hass(hass)
    mg.error = MgIndiaApiError("offline")
    assert not await hass.config_entries.async_setup(entry.entry_id)
    mg.error, setups[:] = None, []
    await _submit(hass, await _open(hass, entry))
    assert setups == [entry.entry_id] and entry.state is ConfigEntryState.LOADED


async def test_password_change_updates_every_entry_of_the_account(hass, mg, setups):
    a, b = _entry(), _entry("VIN_B")
    await _add(hass, a, b)
    failed = _entry("VIN_C")
    failed.add_to_hass(hass)
    other = _entry("VIN_D", NEW, "other", disabled_by=ConfigEntryDisabler.USER)
    other.add_to_hass(hass)
    before = {e.entry_id: (dict(e.data), dict(e.options)) for e in (a, b, failed)}
    setups[:] = []

    result = await _submit(hass, await _open(hass, a), phone=OLD)

    assert result["reason"] == "reconfigure_successful"
    for e in (a, b, failed):
        data, options = before[e.entry_id]
        assert (dict(e.data), dict(e.options)) == ({**data, "password": "new"}, options)
    assert sorted(setups) == sorted(before)
    assert other.data["password"] == "other"
    assert hass.data[mod.DOMAIN][a.entry_id]["client"].password == "new"


async def test_one_of_two_cars_moves(hass, mg, setups):
    a, b = _entry(), _entry("VIN_B")
    await _add(hass, a, b)
    shared = hass.data[mod.DOMAIN][b.entry_id]["client"]
    before, setups[:] = (dict(b.data), dict(b.options)), []

    await _submit(hass, await _open(hass, a))

    assert setups == [a.entry_id]
    assert (dict(b.data), dict(b.options)) == before
    other = hass.data[mod.DOMAIN][b.entry_id]
    assert other["client"] is shared and shared.password == "old"
    assert hass.data[mod.DOMAIN][a.entry_id]["client"] is not shared
    calls = shared.calls
    await other["coordinator"].async_refresh()
    assert other["coordinator"].last_update_success and shared.calls > calls


@pytest.mark.parametrize(
    ("error", "problem", "cars", "phone", "password"),
    [
        ("invalid_phone", None, None, "12345", "new"),
        ("invalid_phone", None, None, "१२३४५६७८९०", "new"),
        ("invalid_auth", None, None, NEW, ""),
        ("invalid_auth", MgIndiaLoginRejected("refused"), None, NEW, "bad"),
        ("mfa_enabled", MgIndiaMfaRequired("mfa"), None, NEW, "new"),
        ("cannot_connect", MgIndiaApiError("offline"), None, NEW, "new"),
        ("cannot_connect", ClientError(), None, NEW, "new"),
        ("cannot_connect", TimeoutError(), None, NEW, "new"),
        ("unknown", RuntimeError("boom"), None, NEW, "new"),
        ("wrong_vehicle", None, ["OTHER"], NEW, "new"),
        ("account_password_conflict", None, None, NEW, "different"),
    ],
)
async def test_every_error_saves_nothing_and_the_flow_can_finish(
    hass, mg, setups, caplog, error, problem, cars, phone, password
):
    entry = _entry()
    await _add(hass, entry)
    if error == "account_password_conflict":
        await _add(hass, _entry("VIN_B", NEW, "new"))
    form = await _open(hass, entry)
    before, good_cars, setups[:] = _snapshot(hass), mg.cars, []
    mg.error, mg.cars = problem, cars or good_cars

    result = await _submit(hass, form, phone, password)

    field = "phone" if error == "invalid_phone" else "base"
    assert (result["type"], result["errors"]) == ("form", {field: error})
    assert result["data_schema"]({"password": "x"})["phone"] == phone
    password_key = next(k for k in result["data_schema"].schema if k == "password")
    assert password_key.default is vol.UNDEFINED and not password_key.description
    assert _snapshot(hass) == before and setups == []
    logged = [r for r in caplog.records if r.name == config_flow.__name__]
    if error == "unknown":
        assert [r.getMessage() for r in logged] == ["Unexpected error while changing the MG account"]
        assert logged[0].exc_info
    else:
        assert not logged

    mg.error, mg.cars = None, good_cars
    result = await _submit(hass, result)
    assert result["reason"] == "reconfigure_successful_controls_off"
    assert entry.data["phone"] == NEW


async def test_password_conflict_that_appears_while_mg_answers(hass, mg):
    entry = _entry()
    await _add(hass, entry)
    form = await _open(hass, entry)

    async def join():
        mg.on_read = None
        _entry("VIN_B", NEW, "different", disabled_by=ConfigEntryDisabler.USER).add_to_hass(hass)

    mg.on_read = join
    result = await _submit(hass, form)
    assert result["errors"] == {"base": "account_password_conflict"}
    assert entry.data["phone"] == OLD


async def test_entry_changed_while_mg_answers(hass, mg):
    entry = _entry()
    await _add(hass, entry)
    form = await _open(hass, entry)

    async def change():
        mg.on_read = None
        hass.config_entries.async_update_entry(entry, options={"server": "old"})

    mg.on_read = change
    assert (await _submit(hass, form))["reason"] == "reconfigure_entry_changed"
    assert entry.data["phone"] == OLD


async def test_entry_removed_while_mg_answers(hass, mg):
    entry = _entry()
    await _add(hass, entry)
    form = await _open(hass, entry)

    async def remove():
        mg.on_read = None
        await hass.config_entries.async_remove(entry.entry_id)

    mg.on_read = remove
    assert (await _submit(hass, form))["reason"] == "reconfigure_entry_missing"
    assert hass.config_entries.async_entries(mod.DOMAIN) == []


async def test_entry_already_gone_when_the_step_runs(hass, mg):
    flow = config_flow.MgIndiaConfigFlow()
    flow.hass, flow.context = hass, {"source": "reconfigure", "entry_id": "gone"}
    result = await flow.async_step_reconfigure()
    assert result["reason"] == "reconfigure_entry_missing" in STRINGS["abort"]


async def test_mfa_repair_can_switch_account_without_disabling_mfa(hass, mg, setups):
    """Reproduce the real recovery card after enabling MFA on the existing account."""
    entry = _entry()
    await _add(hass, entry)
    identity = (entry.entry_id, entry.unique_id, entry.title)
    registries = _registries(hass, entry)
    before = _snapshot(hass)

    # A fresh login now needs MFA; HA automatically starts the repair flow.
    mg.errors_by_phone[OLD] = MgIndiaMfaRequired("MFA enabled")
    assert not await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    progress = hass.config_entries.flow.async_progress_by_handler(
        mod.DOMAIN, match_context={"entry_id": entry.entry_id, "source": "reauth"}
    )
    assert len(progress) == 1
    form = progress[0]
    assert form["step_id"] == "reauth_confirm"
    # async_progress returns metadata; configure(None) returns the form itself.
    form = await hass.config_entries.flow.async_configure(form["flow_id"])
    assert form["data_schema"]({"password": "entered"})["phone"] == OLD
    password_key = next(k for k in form["data_schema"].schema if k == "password")
    assert password_key.default is vol.UNDEFINED
    issue_id = f"config_entry_reauth_{mod.DOMAIN}_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue("homeassistant", issue_id) is not None
    setups[:] = []

    result = await _submit(hass, form, phone=OLD, password="old")
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "mfa_enabled"}
    assert _snapshot(hass) == before and setups == []

    result = await _submit(hass, result, phone="+91 91234 56780")
    assert result["reason"] == "reconfigure_successful_controls_off"
    assert hass.config_entries.async_entries(mod.DOMAIN) == [entry]
    assert (entry.entry_id, entry.unique_id, entry.title) == identity
    assert _registries(hass, entry) == registries
    assert (entry.data["phone"], entry.data["password"]) == (NEW, "new")
    assert entry.data["allow_controls"] is False
    assert "pin_hash" not in entry.data and "pin_hash" not in entry.options
    assert dict(entry.options) == {
        "scan_interval_parked": 90, "scan_interval_active": 7, "allow_controls": False,
    }
    assert setups == [entry.entry_id] and entry.state is ConfigEntryState.LOADED
    assert not hass.config_entries.flow.async_progress_by_handler(
        mod.DOMAIN, match_context={"entry_id": entry.entry_id, "source": "reauth"}
    )
    assert ir.async_get(hass).async_get_issue("homeassistant", issue_id) is None
    assert OLD in mg.errors_by_phone  # In particular, the old account still requires MFA.
    runtime = hass.data[mod.DOMAIN][entry.entry_id]
    assert runtime["client"].phone == NEW
    await runtime["coordinator"].async_refresh()
    assert runtime["coordinator"].last_update_success
