import asyncio
import types

import pytest
from homeassistant.exceptions import HomeAssistantError
from mg_ismart_india_client import Capabilities, MgIndiaClient, Snapshot, Status, Vehicle
from mg_ismart_india_client import newserver

from custom_components.mg_ismart_india import select
from custom_components.mg_ismart_india.const import DOMAIN
from custom_components.mg_ismart_india.coordinator import MgIndiaCoordinator

ON = {"power_mode_raw": 2, "engine_status_raw": 0}
OFF = {"power_mode_raw": 0, "engine_status_raw": 0}


def make(caps=None, **status):
    calls, runs = [], []

    async def run_command(name, op, **kw):
        runs.append((name, kw))
        return await op()

    async def control(seat, level):
        calls.append((seat, level))

    caps = Capabilities(ventilated_seats=True) if caps is None else caps
    coordinator = types.SimpleNamespace(
        data=Snapshot(Vehicle("VIN12345678901234", "Car"), caps, Status(**status)),
        async_run_command=run_command,
        allow_controls=True,
        command_in_progress=False,
        last_update_success=True,
        last_update=1,
    )
    client = types.SimpleNamespace(control_ventilated_seat=control)
    entities = []
    hass = types.SimpleNamespace(
        data={DOMAIN: {"e": {"coordinator": coordinator, "client": client}}}
    )
    entry = types.SimpleNamespace(entry_id="e")
    asyncio.run(select.async_setup_entry(hass, entry, entities.extend))
    return coordinator, entities, calls, runs


def test_only_cars_with_ventilated_seats_get_the_selects():
    names = [e._attr_name for e in make()[1]]
    assert names == ["Driver Seat Ventilation", "Passenger Seat Ventilation"]
    assert make(Capabilities())[1] == []
    assert make(types.SimpleNamespace(heated_seats=False))[1] == []  # an older client


@pytest.mark.parametrize(
    "status, shown",
    [
        ({**ON, "front_left_seat_vent_level": 3, "front_right_seat_vent_level": 2}, ["3", "2"]),
        ({**ON, "front_left_seat_vent_level": 0, "front_right_seat_vent_level": 1}, ["Off", "1"]),
        (OFF, ["Off", "Off"]),
        (ON, [None, None]),
        ({}, [None, None]),
        ({**ON, "front_left_seat_vent_level": 7}, [None, None]),
        ({**ON, "front_left_seat_vent_level": 3, "is_saved": True}, [None, None]),
    ],
)
def test_shown_speed(status, shown):
    assert [e.current_option for e in make(**status)[1]] == shown


def test_every_speed_is_sent_to_the_chosen_seat():
    _, seats, calls, runs = make(**OFF)
    for seat in seats:
        for option in seat._attr_options:
            asyncio.run(seat.async_select_option(option))
    assert calls == [(s, level) for s in ("driver", "passenger") for level in range(4)]
    assert all(kw == {"refresh_if_indeterminate": True} for _, kw in runs)


def test_needs_remote_controls_and_no_running_command():
    coordinator, (seat, _), *_ = make(**OFF)
    assert seat.available
    coordinator.command_in_progress = True
    assert not seat.available
    coordinator.command_in_progress, coordinator.allow_controls = False, False
    assert not seat.available


@pytest.mark.parametrize(
    "reason",
    [
        "Please confirm that the vehicle has been turned off and the power is turned off, "
        "otherwise the command cannot be executed successfully.(1)",
        "Please confirm that the vehicle has been turned off and locked, "
        "otherwise the command cannot be executed successfully.(2)",
    ],
)
def test_the_user_sees_why_mg_refused(reason):
    """MG checks the car itself: it must be off and locked. Its answer is shown as it is."""
    sent = []

    async def run():
        client = MgIndiaClient(None, "9876543210", "pw", server="new")
        client._new_token = "token"

        async def send(method, path, **kw):
            if path == "/vehicle/list":
                return newserver.Reply(0, data={"vinList": [{"vin": "VIN12345678901234"}]})
            sent.append((method, path, kw["body"]["rvcReqType"]))
            return newserver.Reply(newserver.CODE_REFUSED, reason)

        client._new_send = send
        coordinator = MgIndiaCoordinator(
            None, client, "VIN12345678901234", None, 30, 5, allow_controls=True, server="new"
        )
        coordinator.async_update_listeners = lambda: None
        coordinator.data = Snapshot(
            Vehicle("VIN12345678901234", "Car"), Capabilities(ventilated_seats=True), Status(**ON)
        )
        seat = select.MgSeatVentilation(coordinator, client, "driver")
        with pytest.raises(HomeAssistantError) as err:
            await seat.async_select_option("3")
        assert str(err.value) == reason
        assert coordinator.last_command_error == reason
        assert coordinator.last_command_status == "failed"
        assert seat.available and not coordinator.command_in_progress

    asyncio.run(run())
    assert sent == [("POST", "/vehicle/control", "22")]


def test_the_new_speed_shows_until_the_car_is_read_again():
    coordinator, (driver, passenger), *_ = make(
        **ON, front_left_seat_vent_level=3, front_right_seat_vent_level=2
    )
    asyncio.run(driver.async_select_option("1"))
    assert (driver.current_option, passenger.current_option) == ("1", "2")
    coordinator.last_update = 2  # a new reading: what the car says counts again
    assert driver.current_option == "3"


def test_a_failed_change_keeps_the_speed():
    coordinator, (driver, _), *_ = make(**ON, front_left_seat_vent_level=3)

    async def fails(*_):
        raise HomeAssistantError("refused")

    driver.client.control_ventilated_seat = fails
    with pytest.raises(HomeAssistantError):
        asyncio.run(driver.async_select_option("1"))
    assert driver.current_option == "3"
