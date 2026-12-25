"""The all-electric Hector Tomahawk, which MG's list marks EV 0, gets the EV sensors."""
from __future__ import annotations

import asyncio
import types

from mg_ismart_india_client import Snapshot, Status, Vehicle

from custom_components.mg_ismart_india import sensor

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
