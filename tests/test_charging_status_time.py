import asyncio
import types
from datetime import UTC, datetime

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory
from mg_ismart_india_client import Capabilities, Snapshot, Status, Vehicle

from custom_components.mg_ismart_india.sensor import async_setup_entry


def _setup_sensors(model, charge=None):
    async def run():
        coordinator = types.SimpleNamespace(
            data=Snapshot(
                Vehicle("V", model),
                Capabilities(),
                Status(charge=charge),
            )
        )
        hass = types.SimpleNamespace(
            data={
                "mg_ismart_india": {
                    "entry1": {"coordinator": coordinator}
                }
            }
        )
        entry = types.SimpleNamespace(entry_id="entry1")
        entities = []

        await async_setup_entry(hass, entry, entities.extend)
        return entities

    return asyncio.run(run())


def _charging_timestamp(entities):
    return next(
        entity for entity in entities
        if entity._attr_name == "Charging Status Time"
    )


def test_charging_status_time_is_utc_diagnostic():
    expected = datetime(2026, 12, 20, 3, 0, tzinfo=UTC)
    charge = types.SimpleNamespace(
        status_time=int(expected.timestamp())
    )
    sensor = _charging_timestamp(
        _setup_sensors("ZS EV ESSENCE", charge)
    )

    assert sensor.native_value == expected
    assert sensor.device_class == SensorDeviceClass.TIMESTAMP
    assert sensor.entity_category == EntityCategory.DIAGNOSTIC


@pytest.mark.parametrize(
    "charge", [None, types.SimpleNamespace(status_time=None)]
)
def test_missing_charging_status_time_returns_none(charge):
    sensor = _charging_timestamp(
        _setup_sensors("ZS EV ESSENCE", charge)
    )

    assert sensor.native_value is None


def test_non_ev_has_no_charging_status_time():
    entities = _setup_sensors("Car")
    assert all(
        entity._attr_name != "Charging Status Time"
        for entity in entities
    )
