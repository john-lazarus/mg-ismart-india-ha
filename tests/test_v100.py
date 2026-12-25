"""Offline checks for 1.0.0: the controls option, command errors and saved readings."""
from __future__ import annotations

import asyncio
import types
from datetime import timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from mg_ismart_india_client import (
    Capabilities,
    ChargeStatus,
    MgIndiaApiError,
    MgIndiaClient,
    MgIndiaCommandRefused,
    MgIndiaPinRequired,
    MgIndiaVehicleUnreachable,
    Status,
    Vehicle,
)

import custom_components.mg_ismart_india as mod
from custom_components.mg_ismart_india import config_flow
from custom_components.mg_ismart_india.coordinator import MgIndiaCoordinator
from custom_components.mg_ismart_india.diagnostics import (
    async_get_config_entry_diagnostics,
)

PHONE = "9876543210"


def _setup(monkeypatch, data, options=None):
    """Run entry setup; return the coordinator, the entry and the data writes."""
    writes = []

    async def first(self):
        pass

    async def ok(*a):
        return True

    def update_entry(entry, data):
        writes.append(data)
        entry.data = data

    monkeypatch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", first)
    monkeypatch.setattr(mod, "async_get_clientsession", lambda hass: None)
    hass = types.SimpleNamespace(
        data={},
        config_entries=types.SimpleNamespace(
            async_forward_entry_setups=ok, async_update_entry=update_entry
        ),
    )
    entry = types.SimpleNamespace(
        entry_id="a",
        data={"phone": PHONE, "password": "pw", "vin": "V", **data},
        options=options or {},
        async_on_unload=lambda cb: None,
        add_update_listener=lambda cb: None,
    )
    asyncio.run(mod.async_setup_entry(hass, entry))
    return hass.data["mg_ismart_india"]["a"]["coordinator"], entry, writes


@pytest.mark.parametrize(
    ("data", "options", "allowed"),
    [
        ({"pin_hash": "hash"}, {}, True),
        ({}, {"pin_hash": "hash"}, True),
        ({}, {}, False),
        ({"pin_hash": "hash"}, {"pin_hash": ""}, False),  # PIN cleared before upgrading
    ],
)
def test_upgrade_turns_controls_on_only_with_a_saved_pin(monkeypatch, data, options, allowed):
    coordinator, entry, writes = _setup(monkeypatch, data, options)
    assert coordinator.allow_controls is allowed
    assert entry.data["allow_controls"] is allowed and len(writes) == 1


@pytest.mark.parametrize(
    ("data", "options", "allowed"),
    [
        ({"allow_controls": True}, {"pin_hash": ""}, True),
        ({"allow_controls": True, "pin_hash": "hash"}, {"allow_controls": False}, False),
        ({"allow_controls": False}, {"pin_hash": "hash"}, False),
    ],
)
def test_the_later_choice_is_kept(monkeypatch, data, options, allowed):
    coordinator, _, writes = _setup(monkeypatch, data, options)
    assert coordinator.allow_controls is allowed and writes == []


@pytest.mark.parametrize(
    ("extra", "allowed"), [({}, False), ({"pin": "1234"}, False), ({"allow_controls": True}, True)]
)
def test_new_setup_leaves_controls_off_until_ticked(monkeypatch, extra, allowed):
    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def vehicles(self):
            return [Vehicle("V", "Car")]

    async def set_unique_id(self, uid):
        pass

    monkeypatch.setattr(config_flow, "MgIndiaClient", FakeClient)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    monkeypatch.setattr(config_flow.MgIndiaConfigFlow, "async_set_unique_id", set_unique_id)
    monkeypatch.setattr(
        config_flow.MgIndiaConfigFlow, "_abort_if_unique_id_configured", lambda self: None
    )
    flow = config_flow.MgIndiaConfigFlow()
    flow.hass, flow.flow_id, flow.handler, flow.context = None, "t", "mg_ismart_india", {}
    result = asyncio.run(flow.async_step_user({"phone": PHONE, "password": "pw", **extra}))
    assert result["data"]["allow_controls"] is allowed
    assert config_flow.options_from_user_input({"allow_controls": allowed}) == {
        "allow_controls": allowed
    }


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (
            MgIndiaPinRequired("Control PIN is not configured"),
            "MG's newer server couldn't do this. Add your PIN under Configure to use the older one.",
        ),
        (MgIndiaCommandRefused("Lock was refused", reason="Close the doors"), "Close the doors"),
        (MgIndiaCommandRefused("Lock was refused"), "Lock was refused"),
    ],
)
def test_command_errors_show_the_message(error, message):
    async def run():
        coordinator = MgIndiaCoordinator(
            None, MgIndiaClient(None, PHONE, "pw"), "V", None, 30, 5
        )
        coordinator.async_update_listeners = lambda: None

        async def fail():
            raise error

        with pytest.raises(HomeAssistantError) as info:
            await coordinator.async_run_command("Lock doors", fail)
        assert str(info.value) == coordinator.last_command_error == message

    asyncio.run(run())


def _charge(soc):
    return ChargeStatus(
        **{
            name: None
            for name in ChargeStatus.__dataclass_fields__
            if name not in ("is_charging", "soc")
        },
        is_charging=True,
        soc=soc,
    )


def _coordinator(replies, saved):
    """A coordinator whose live and saved reads return (or raise) the given values."""
    client = MgIndiaClient(None, PHONE, "pw")

    async def saved_status():
        if isinstance(saved, Exception):
            raise saved
        return saved

    client.saved_status = saved_status
    coordinator = MgIndiaCoordinator(None, client, "V", None, 30, 5)
    vehicle = Vehicle("V", "ZS EV")

    async def fetch(c):
        c.vehicle = vehicle
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return mod.coordinator.Snapshot(vehicle, Capabilities(), reply)

    coordinator._fetch = fetch
    return coordinator


def test_unanswered_car_shows_the_saved_reading_over_the_last_live_one():
    async def run():
        assert Vehicle("V", "ZS EV").is_electric
        live = Status(
            status_time=1000,
            locked=False,
            range_km=200,
            fuel_level=80,
            climate_running=True,
            charge=_charge(80.0),
        )
        saved = Status(locked=True, fuel_level=60, is_saved=True)
        coordinator = _coordinator([live, MgIndiaVehicleUnreachable("asleep")], saved)
        coordinator.data = await coordinator._async_update_data()
        updated = coordinator.last_update
        assert coordinator.update_interval == timedelta(minutes=5)
        coordinator.data = await coordinator._async_update_data()
        status = coordinator.data.status
        assert status.is_saved and status.locked is True
        assert (status.range_km, status.status_time) == (200, 1000)
        assert coordinator.data.battery_soc == 60 and status.charge.is_charging
        assert coordinator.last_update == updated
        assert coordinator.update_interval == timedelta(minutes=30)
        hass = types.SimpleNamespace(
            data={"mg_ismart_india": {"a": {"coordinator": coordinator}}}
        )
        entry = types.SimpleNamespace(entry_id="a", data={}, options={})
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["showing_saved_reading"] is True

    asyncio.run(run())


def test_unanswered_car_with_no_earlier_reading():
    async def run():
        saved = Status(locked=True, is_saved=True)
        coordinator = _coordinator([MgIndiaVehicleUnreachable("asleep")], saved)
        snap = await coordinator._async_update_data()
        assert snap.status is saved and coordinator.last_update is None

        unreachable = MgIndiaVehicleUnreachable("asleep")
        coordinator = _coordinator([unreachable], MgIndiaApiError("no saved reading"))
        with pytest.raises(UpdateFailed) as info:
            await coordinator._async_update_data()
        assert info.value.__cause__ is unreachable

    asyncio.run(run())


def test_saved_reading_is_not_used_after_a_command_until_a_live_one():
    async def run():
        asleep = MgIndiaVehicleUnreachable("asleep")
        saved = Status(locked=True, is_saved=True)
        coordinator = _coordinator(
            [Status(locked=True), asleep, Status(locked=False), asleep], saved
        )
        coordinator.async_update_listeners = lambda: None

        async def done():
            pass

        coordinator.async_request_refresh = done
        await coordinator._async_update_data()
        await coordinator.async_run_command("Unlock doors", done)
        with pytest.raises(UpdateFailed):
            await coordinator._async_update_data()
        await coordinator._async_update_data()
        assert (await coordinator._async_update_data()).status.is_saved

    asyncio.run(run())


def test_a_pin_cleared_in_the_options_does_not_count(monkeypatch):
    entry = types.SimpleNamespace(
        entry_id="a", data={"pin_hash": "hash"}, options={"pin_hash": ""}
    )
    monkeypatch.setattr(
        config_flow.MgIndiaOptionsFlow, "config_entry", property(lambda self: entry)
    )
    form = asyncio.run(config_flow.MgIndiaOptionsFlow().async_step_init())
    assert form["data_schema"]({})["allow_controls"] is False
    assert form["description_placeholders"] == {"pin_status": "not configured"}
    hass = types.SimpleNamespace(data={})
    diag = asyncio.run(async_get_config_entry_diagnostics(hass, entry))
    assert diag["control_pin_configured"] is False
