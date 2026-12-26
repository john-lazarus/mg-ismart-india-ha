"""Offline checks: login refusal, reauth, the single EV status poll, numeric diagnostics."""
from __future__ import annotations

import asyncio
import contextlib
import json
import types
from unittest.mock import AsyncMock

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from mg_ismart_india_client import (
    Capabilities,
    GpsPosition,
    MgIndiaApiError,
    MgIndiaClient,
    MgIndiaLoginRejected,
    MgIndiaMfaRequired,
    MgIndiaServerError,
    Snapshot,
    Status,
    Vehicle,
)

from custom_components.mg_ismart_india import async_setup_entry, config_flow
from custom_components.mg_ismart_india.coordinator import MgIndiaCoordinator
from custom_components.mg_ismart_india.diagnostics import (
    async_get_config_entry_diagnostics,
)

PHONE = "9876543210"


def test_only_a_login_refusal_asks_for_reauth():
    async def run():
        coord = MgIndiaCoordinator(None, MgIndiaClient(None, PHONE, "pw"), "V", None, 30, 5)
        for err, expected in (
            (MgIndiaLoginRejected("refused"), ConfigEntryAuthFailed),
            (MgIndiaMfaRequired("mfa on"), ConfigEntryAuthFailed),
            (MgIndiaServerError("Gateway error code 1234", code=1234), UpdateFailed),
            (MgIndiaApiError("Login failed: HTTP 503"), UpdateFailed),
            (TimeoutError(), UpdateFailed),
        ):
            async def fail(c, err=err):
                raise err

            coord._fetch = fail
            with pytest.raises(expected) as info:
                await coord._async_update_data()
            assert type(info.value) is expected and info.value.__cause__ is err

    asyncio.run(run())


def test_ev_status_is_polled_once_and_errors_are_not_reissued():
    async def run():
        coord = MgIndiaCoordinator(None, MgIndiaClient(None, PHONE, "pw"), "V", None, 30, 5)
        vehicle = types.SimpleNamespace(vin="V", is_electric=True)
        status = Status()
        c = types.SimpleNamespace(
            vin="V",
            vehicle=vehicle,
            refresh_capabilities=AsyncMock(return_value=Capabilities()),
            status=AsyncMock(return_value=status),
        )
        snap = await coord._fetch(c)
        assert snap.status is status and snap.vehicle is vehicle
        c.status.assert_awaited_once_with(include_charge=True)
        c.status = AsyncMock(side_effect=MgIndiaServerError("Status failed: result 9", code=9))
        with pytest.raises(MgIndiaServerError):
            await coord._fetch(c)
        assert c.status.await_count == 1

    asyncio.run(run())


def test_setup_login_refusal_reaches_reauth_without_a_timed_retry(monkeypatch):
    import custom_components.mg_ismart_india as mod

    async def refused(self):
        raise ConfigEntryAuthFailed

    scheduled = []
    monkeypatch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", refused)
    monkeypatch.setattr(mod, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(mod, "async_call_later", lambda *a: scheduled.append(a))
    hass = types.SimpleNamespace(data={})
    e = types.SimpleNamespace(
        entry_id="a",
        title="Car",
        data={"phone": PHONE, "password": "pw", "vin": "V", "pin_hash": None, "allow_controls": False},
        options={},
    )
    with pytest.raises(ConfigEntryAuthFailed):
        asyncio.run(async_setup_entry(hass, e))
    assert hass.data["mg_ismart_india"]["accounts"] == {} and scheduled == []


def _entry(eid, phone, vin, state=ConfigEntryState.LOADED, disabled_by=None):
    return types.SimpleNamespace(
        entry_id=eid,
        title="Car",
        data={
            "phone": phone,
            "password": "old",
            "vin": vin,
            "pin_hash": f"pin-{eid}",
            "vehicle_name": "Car",
        },
        options={"scan_interval_parked": 60},
        state=state,
        disabled_by=disabled_by,
    )


def _reauth(monkeypatch, entries, target, vehicles, password):
    updates, reloads, logins = [], [], []

    class FakeClient:
        def __init__(self, session, phone, pw):
            logins.append((phone, pw))

        @contextlib.asynccontextmanager
        async def for_vehicle(self, vin, pin_hash=None, *, server=None):
            assert (vin, server) == (None, "auto")
            yield self

        async def vehicles(self):
            if isinstance(vehicles, Exception):
                raise vehicles
            return vehicles

    def update_entry(entry, data):
        changed = data != entry.data
        updates.append(entry.entry_id)
        entry.data = data
        return changed

    shared = MgIndiaClient(None, PHONE, "old")
    shared._login_rejected = {"old": (PHONE, "old", MgIndiaLoginRejected, ("refused",))}
    hass = types.SimpleNamespace(
        data={"mg_ismart_india": {"accounts": {PHONE: {"client": shared, "entries": set()}}}},
        config_entries=types.SimpleNamespace(
            async_get_entry=lambda eid: next((e for e in entries if e.entry_id == eid), None),
            async_entries=lambda domain: list(entries),
            async_update_entry=update_entry,
            async_schedule_reload=reloads.append,
            flow=types.SimpleNamespace(async_progress_by_handler=lambda *a, **k: []),
        ),
    )
    # HA >= 2025.1 adds the entry title to reauth forms through its own lookup, which the
    # fake hass does not provide; use the base form builder (2024.8 has no such wrapper).
    monkeypatch.setattr(
        config_flow.MgIndiaConfigFlow,
        "async_show_form",
        config_entries.data_entry_flow.FlowHandler.async_show_form,
    )
    monkeypatch.setattr(config_flow, "MgIndiaClient", FakeClient)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    flow = config_flow.MgIndiaConfigFlow()
    flow.hass = hass
    flow.flow_id = "test"
    flow.handler = config_flow.DOMAIN
    flow.context = {"source": "reauth", "entry_id": target}
    first = asyncio.run(flow.async_step_reauth({}))
    assert (first["type"], first["step_id"]) == ("form", "reauth_confirm")
    field = next(v for k, v in first["data_schema"].schema.items() if k.schema == "password")
    assert first["data_schema"]({"password": "entered"})["phone"] == PHONE
    assert field.config["type"] == "password"
    result = asyncio.run(flow.async_step_reauth_confirm({"password": password}))
    return result, updates, reloads, logins, shared


def test_reauth_updates_the_whole_account_once_and_nothing_else(monkeypatch):
    target = _entry("a", "+91 98765 43210", "VIN_A", state=ConfigEntryState.SETUP_ERROR)
    sibling = _entry("b", PHONE, "VIN_B")
    disabled = _entry("c", PHONE, "VIN_C", state=ConfigEntryState.NOT_LOADED, disabled_by="user")
    other = _entry("d", "9123456780", "VIN_D")
    before = {e.entry_id: (dict(e.data), dict(e.options)) for e in (target, sibling, disabled, other)}
    result, updates, reloads, logins, shared = _reauth(
        monkeypatch,
        [target, sibling, disabled, other],
        "a",
        [Vehicle("VIN_A", "Car"), Vehicle("VIN_B", "Car")],
        "new",
    )
    assert (result["type"], result["reason"]) == ("abort", "reauth_successful")
    assert logins == [("+91 98765 43210", "new")]
    for e in (target, sibling, disabled):
        assert e.data == {**before[e.entry_id][0], "password": "new"}
        assert e.options == before[e.entry_id][1]
    assert (other.data, other.options) == before["d"] and "d" not in updates
    assert reloads == ["a"]  # b reloads through its update listener; c stays disabled
    assert shared.password == "new" and not shared._login_rejected


def test_reauth_for_an_account_without_this_vehicle_changes_nothing(monkeypatch):
    target = _entry("a", PHONE, "VIN_A", state=ConfigEntryState.SETUP_ERROR)
    sibling = _entry("b", PHONE, "VIN_B")
    result, updates, reloads, logins, shared = _reauth(
        monkeypatch, [target, sibling], "a", [Vehicle("VIN_X", "Car")], "new"
    )
    assert (result["type"], result["reason"]) == ("abort", "wrong_vehicle")
    assert updates == [] and reloads == []
    assert target.data["password"] == sibling.data["password"] == "old"
    assert shared.password == "old" and shared._login_rejected


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (MgIndiaLoginRejected("refused"), "invalid_auth"),
        (MgIndiaMfaRequired("mfa on"), "mfa_enabled"),
        (MgIndiaApiError("Login failed: HTTP 503"), "cannot_connect"),
    ],
)
def test_reauth_errors_keep_the_form_and_write_nothing(monkeypatch, error, key):
    target = _entry("a", PHONE, "VIN_A", state=ConfigEntryState.SETUP_ERROR)
    result, updates, reloads, logins, shared = _reauth(monkeypatch, [target], "a", error, "new")
    assert (result["type"], result["step_id"], result["errors"]) == (
        "form",
        "reauth_confirm",
        {"base": key},
    )
    assert updates == [] and reloads == [] and len(logins) == 1
    assert shared._login_rejected


def test_same_password_after_a_provider_limit_reloads_each_entry_once(monkeypatch):
    target = _entry("a", PHONE, "VIN_A")  # loaded; the refusal stopped its polling
    sibling = _entry("b", PHONE, "VIN_B", state=ConfigEntryState.SETUP_ERROR)
    result, updates, reloads, logins, shared = _reauth(
        monkeypatch, [target, sibling], "a", [Vehicle("VIN_A", "Car")], "old"
    )
    assert (result["type"], result["reason"]) == ("abort", "reauth_successful")
    assert logins == [(PHONE, "old")]  # one sign-in, on the user's submit only
    assert sorted(reloads) == ["a", "b"]
    assert shared.password == "old" and not shared._login_rejected


def test_reauth_for_a_deleted_entry_aborts_without_signing_in(monkeypatch):
    monkeypatch.setattr(config_flow, "MgIndiaClient", lambda *a: pytest.fail("signed in"))
    flow = config_flow.MgIndiaConfigFlow()
    flow.hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(
            async_get_entry=lambda eid: None,
            flow=types.SimpleNamespace(async_progress_by_handler=lambda *a, **k: []),
        )
    )
    flow.flow_id, flow.handler = "test", config_flow.DOMAIN
    flow.context = {"source": "reauth", "entry_id": "gone"}
    result = asyncio.run(flow.async_step_reauth_confirm({"password": "new"}))
    assert (result["type"], result["reason"]) == ("abort", "reauth_entry_missing")


def test_diagnostics_adds_only_numeric_allowlisted_values():
    async def run():
        vin = "VIN12345678901234"
        status = Status(
            raw={
                "basicVehicleStatus": {
                    "frontLeftTyrePressure": 60,
                    "frontRrightTyrePressure": 61,
                    "rearLeftTyrePressure": 62,
                    "rearRightTyrePressure": "junk-text",
                    "vin": vin,
                }
            },
            front_left_tyre_psi=33.0,
            front_right_tyre_psi=33.5,
            rear_left_tyre_psi=34.1,
            rear_right_tyre_psi=None,
            gps=GpsPosition(latitude=12.9716, longitude=77.5946),
            charge=types.SimpleNamespace(
                soc=80.5,
                charging_voltage=230.0,
                charging_current=float("nan"),
                battery_energy_kwh=40,
                charging_pile_id="PILE-SECRET",
            ),
            vehicle_alerts=((3, 1), (3, 1), (200, 0)),
        )
        snap = Snapshot(
            Vehicle(vin, "Car", model="ZS EV", series="EQ100", raw={"token": "RAW-SECRET"}),
            Capabilities(),
            status,
        )
        entry = types.SimpleNamespace(
            entry_id="e1",
            data={"phone": PHONE, "password": "secret", "pin_hash": "hash", "vin": vin},
            options={},
        )
        hass = types.SimpleNamespace(
            data={"mg_ismart_india": {"e1": {"coordinator": types.SimpleNamespace(data=snap)}}}
        )
        diag = await async_get_config_entry_diagnostics(hass, entry)
        out = diag["snapshot"]
        assert out["vehicle"]["series"] == "EQ100"
        assert out["status"] == {
            "tyres": {
                "raw": {"front_left": 60, "front_right": 61, "rear_left": 62, "rear_right": None},
                "psi": {"front_left": 33.0, "front_right": 33.5, "rear_left": 34.1, "rear_right": None},
            },
            "vehicle_alerts": [[3, 1], [3, 1], [200, 0]],
            "charge": {
                "soc": 80.5,
                "charging_voltage": 230.0,
                "charging_current": None,
                "battery_energy_kwh": 40,
            },
        }
        text = json.dumps(diag, allow_nan=False)
        for leak in (vin, PHONE, "secret", "hash", "junk-text", "PILE-SECRET", "RAW-SECRET", "12.9716", "77.5946"):
            assert leak not in text
        empty = await async_get_config_entry_diagnostics(types.SimpleNamespace(data={}), entry)
        assert empty["snapshot"] == {"vehicle": None, "capabilities": None, "status": None}
        json.dumps(empty, allow_nan=False)

    asyncio.run(run())
