"""Car On, Distance Today and the sunroof refresh."""
from __future__ import annotations

import asyncio
import types
from dataclasses import replace
from datetime import timedelta

import pytest
from mg_ismart_india_client import MgIndiaCommandIndeterminate, Snapshot, Status, Vehicle
from mg_ismart_india_client.newserver import old_charge

from custom_components.mg_ismart_india import binary_sensor, coordinator as co, cover, sensor

# A real reading of a parked Tomahawk.
CHARGE = {
    "powerLevelPrc": 0, "realtimePower": 591, "chargingState": 0, "chargingGunState": 0,
    "chargingVoltage": 1704, "chargingCurrent": 20000, "chargingType": 81,
    "fuelRangeElec": 4210, "mileage": 2504, "mileageOfDay": 598, "chargingTimeLevelPrc": 8191,
}


def _status():
    return Status(charge=old_charge({"statusTime": 1, "chargingStatus": CHARGE}))


@pytest.mark.parametrize(
    "power, engine, expected",
    [(0, 0, False), (2, 0, True), (0, 1, True), (None, None, None), (None, 0, False)],
)
def test_car_on(power, engine, expected):
    status = Status(power_mode_raw=power, engine_status_raw=engine)
    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, status))
    entity = binary_sensor.MgCarOn(c)
    assert entity.is_on is expected
    assert entity.extra_state_attributes == {"power_mode": power, "engine_status": engine}


@pytest.mark.parametrize("power, minutes", [(2, 2), (0, 30)])
def test_a_car_that_is_on_keeps_the_fast_polling_without_speed(power, minutes):
    c = object.__new__(co.MgIndiaCoordinator)
    c.vin, c.pin_hash, c.server, c.parked_min, c.active_min = "V", None, "auto", 30, 2
    c.account_is_current, c.server_setting = lambda: True, lambda: "auto"
    snap = Snapshot(Vehicle("V", "x"), None, Status(power_mode_raw=power, engine_status_raw=0))

    class Client:
        def for_vehicle(self, *args, **kwargs):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    async def fetch(client):
        return snap

    c.client, c._fetch = Client(), fetch
    intervals = []
    cls = type("C", (co.MgIndiaCoordinator,), {"update_interval": property(
        lambda self: intervals[-1], lambda self, value: intervals.append(value))})
    c.__class__ = cls
    assert asyncio.run(c._async_update_data()) is snap
    assert intervals == [timedelta(minutes=minutes)]


def test_distance_today():
    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, _status()))
    assert sensor.MgDistanceTodaySensor(c).native_value == 59.8
    c.data = Snapshot(Vehicle("V", "x"), None, Status())
    assert sensor.MgDistanceTodaySensor(c).native_value is None


@pytest.mark.parametrize("method", ["async_open_cover", "async_close_cover"])
def test_sunroof_refreshes_after_an_unclear_answer(method):
    seen = {}

    async def run(name, operation, refresh_if_indeterminate=False):
        seen.update(name=name, refresh=refresh_if_indeterminate)
        raise MgIndiaCommandIndeterminate("unclear")

    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, Status()), async_run_command=run)
    with pytest.raises(MgIndiaCommandIndeterminate):
        asyncio.run(getattr(cover.MgSunroof(c, None), method)())
    assert "sunroof" in seen["name"] and seen["refresh"] is True


def test_car_on_is_unknown_in_a_saved_reading():
    # MG's saved reading has no power mode, so it is the one of the last live reading.
    live = Status(power_mode_raw=2, engine_status_raw=0)
    saved = co._fill_saved(Status(engine_status_raw=0, is_saved=True), live, False)
    assert saved.power_mode_raw == 2
    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, saved))
    assert binary_sensor.MgCarOn(c).is_on is None


@pytest.mark.parametrize(
    "power, charging, shown",
    [(2, False, 0), (2, True, 6.336), (0, False, 6.336), (None, False, 6.336)],
    ids=["driving", "charging", "parked", "unknown"],
)
def test_charging_power_is_0_while_driving(power, charging, shown):
    charge = replace(_status().charge, is_charging=charging, charging_voltage=120, charging_current=52.8)
    status = Status(charge=charge, power_mode_raw=power)
    c = types.SimpleNamespace(data=Snapshot(Vehicle("V", "x"), None, status))
    spec = next(s for s in sensor.CHARGE_SENSORS if s[0] == "charging_power")
    assert sensor.MgChargeSensor(c, *spec).native_value == pytest.approx(shown)
