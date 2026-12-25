"""The all-electric Hector Tomahawk, which MG's list marks EV 0, gets the EV sensors."""
from __future__ import annotations

import asyncio
import types

import pytest
from mg_ismart_india_client import MgIndiaClient, Snapshot, Status, Vehicle

from custom_components.mg_ismart_india import button, cover, sensor

# Flags from an owner's car; ENGINE is set per case.
FLAGS = {
    "EV": "0", "BType": "0", "ENERGY": "1", "BATTERY": "1", "S35": "1", "S61": "1",
    "T11": "1", "BOOT": "1", "WINDOW": "1111", "DOOR": "1111", "J17": "1",
}


def _sensor_names(engine):
    config = [{"itemCode": k, "itemValue": v} for k, v in {**FLAGS, "ENGINE": engine}.items()]
    vehicle = Vehicle(
        "V",
        "TOMAHAWK",
        model="TOMAHAWK",
        series="F520SR MY26",
        model_year="2026",
        raw={"vehicleModelConfiguration": config},
    )
    coordinator = types.SimpleNamespace(data=Snapshot(vehicle, None, Status()))
    hass = types.SimpleNamespace(data={"mg_ismart_india": {"a": {"coordinator": coordinator}}})
    added = []
    entry = types.SimpleNamespace(entry_id="a")
    asyncio.run(sensor.async_setup_entry(hass, entry, added.extend))
    return {e._attr_name for e in added}


def test_tomahawk_ev_shows_battery_and_charging_instead_of_fuel_level():
    charging = {s[1] for s in sensor.CHARGE_SENSORS}
    electric = _sensor_names("0")
    assert "Battery" in charging and charging <= electric and "Fuel Level" not in electric
    with_engine = _sensor_names("1")
    assert "Fuel Level" in with_engine and not charging & with_engine


@pytest.mark.parametrize(
    "model, series, expected",
    [
        ("TOMAHAWK", "F520SR MY26", {"Windows", "Sunroof", "Release Tailgate"}),
        ("Comet EV", "E230", set()),
        ("ASTOR", "ASTOR", set()),
    ],
)
def test_controls_from_the_vehicle_list(model, series, expected):
    flags = {**FLAGS, "ENGINE": "0"}
    config = [{"itemCode": k, "itemValue": v} for k, v in flags.items()]
    raw = {"vehicleModelConfiguration": config}
    car = Vehicle("V", model, model=model, series=series, raw=raw)
    client = MgIndiaClient(None, "9999999999", "x")
    client.vin, client._new_cars = "V", {"V": car}

    async def on_new_server():
        return True

    client._on_new_server = on_new_server
    capabilities = asyncio.run(client.refresh_capabilities())
    coordinator = types.SimpleNamespace(
        data=Snapshot(car, capabilities, Status()),
        allow_controls=False,
        last_update_success=True,
    )
    runtime = {"coordinator": coordinator, "client": client}
    hass = types.SimpleNamespace(data={"mg_ismart_india": {"a": runtime}})
    added = []
    for platform in (cover, button):
        entry = types.SimpleNamespace(entry_id="a")
        asyncio.run(platform.async_setup_entry(hass, entry, added.extend))
    controls = [
        e for e in added if e._attr_name in {"Windows", "Sunroof", "Release Tailgate"}
    ]
    assert {e._attr_name for e in controls} == expected
    assert not any(e.available for e in controls)
    coordinator.allow_controls = True
    assert all(e.available for e in controls)
