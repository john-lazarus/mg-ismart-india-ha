"""Offline checks for 1.1.0: the MG server setting and the removed Handbrake sensor."""
from __future__ import annotations

import asyncio
import contextlib
import json
import types
from pathlib import Path

import pytest
from aiohttp import ClientConnectionError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from mg_ismart_india_client import (
    Capabilities,
    MgIndiaClient,
    Snapshot,
    Status,
    Vehicle,
    newserver,
)
from mg_ismart_india_client import client as client_module

import custom_components.mg_ismart_india as mod
from custom_components.mg_ismart_india import binary_sensor, config_flow
from custom_components.mg_ismart_india.coordinator import MgIndiaCoordinator
from custom_components.mg_ismart_india.diagnostics import (
    async_get_config_entry_diagnostics,
)

PHONE = "9876543210"
CHOICES = ["auto", "new", "old"]


def _fill(form, given):
    return form["data_schema"](given)


@pytest.mark.parametrize("cars", [1, 2])
@pytest.mark.parametrize("choice", [None, *CHOICES])
def test_setup_logs_in_with_and_saves_the_choice(monkeypatch, choice, cars):
    used = []

    class FakeClient:
        def __init__(self, session, phone, password, *, server):
            used.append(server)

        async def vehicles(self):
            return [Vehicle(f"V{i}", "Car") for i in range(cars)]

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

    async def run():
        form = await flow.async_step_user()
        given = {"phone": PHONE, "password": "pw"}
        assert _fill(form, given)["server"] == "auto"
        if choice:
            given["server"] = choice
        result = await flow.async_step_user(_fill(form, given))
        if cars > 1:
            result = await flow.async_step_vehicle({"vin": "V1"})
        return result

    result = asyncio.run(run())
    assert used == [choice or "auto"]
    assert result["data"]["server"] == (choice or "auto")


def _options_flow(monkeypatch, entry, hass=None):
    monkeypatch.setattr(
        config_flow.MgIndiaOptionsFlow, "config_entry", property(lambda self: entry)
    )
    flow = config_flow.MgIndiaOptionsFlow()
    flow.hass = hass
    return flow


@pytest.mark.parametrize(
    ("data", "options", "selected"),
    [({}, {}, "auto"), ({"server": "old"}, {}, "old"), ({"server": "old"}, {"server": "new"}, "new")],
)
def test_configure_shows_the_current_choice(monkeypatch, data, options, selected):
    entry = types.SimpleNamespace(data=data, options=options)
    form = asyncio.run(_options_flow(monkeypatch, entry).async_step_init())
    assert _fill(form, {})["server"] == selected


@pytest.mark.parametrize(
    ("state", "choice", "reloads"),
    [
        (ConfigEntryState.LOADED, "old", []),  # the update listener reloads it
        (ConfigEntryState.SETUP_ERROR, "old", ["a"]),
        (ConfigEntryState.SETUP_ERROR, "auto", []),
    ],
)
def test_a_new_choice_reaches_an_entry_that_failed_to_set_up(monkeypatch, state, choice, reloads):
    done = []
    entry = types.SimpleNamespace(entry_id="a", data={}, options={}, state=state)
    hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(
            async_update_entry=lambda e, options: setattr(e, "options", options),
            async_schedule_reload=done.append,
        )
    )
    flow = _options_flow(monkeypatch, entry, hass)
    result = asyncio.run(flow.async_step_init({"server": choice}))
    assert result["data"]["server"] == choice and done == reloads
    if reloads:
        assert entry.options["server"] == choice


def _entry(eid, vin, **data):
    return types.SimpleNamespace(
        entry_id=eid,
        title="Car",
        data={"phone": PHONE, "password": "pw", "vin": vin, "allow_controls": True, **data},
        options={},
        async_on_unload=lambda cb: None,
        add_update_listener=lambda cb: None,
    )


def test_two_cars_and_a_change_under_configure(monkeypatch):
    seen = []

    async def fetch(self, c):
        seen.append((c.vin, c.server))
        return Snapshot(Vehicle(c.vin, "Car"), Capabilities(), Status())

    async def first(self):
        await self._async_update_data()

    async def ok(*a):
        return True

    monkeypatch.setattr(MgIndiaCoordinator, "_fetch", fetch)
    monkeypatch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", first)
    monkeypatch.setattr(mod, "async_get_clientsession", lambda hass: None)
    hass = types.SimpleNamespace(
        data={},
        config_entries=types.SimpleNamespace(
            async_forward_entry_setups=ok, async_unload_platforms=ok
        ),
    )
    # "a" was added before 1.1.0, so it has no setting and none is written.
    a, b = _entry("a", "VIN_A"), _entry("b", "VIN_B", server="old")

    async def run():
        await mod.async_setup_entry(hass, a)
        await mod.async_setup_entry(hass, b)
        client = hass.data["mg_ismart_india"]["a"]["client"]
        assert client is hass.data["mg_ismart_india"]["b"]["client"]
        assert "server" not in a.data and not a.options

        coordinator = hass.data["mg_ismart_india"]["b"]["coordinator"]
        coordinator.async_update_listeners = lambda: None

        async def command():
            seen.append(("command", client.server))

        async def refresh():
            pass

        coordinator.async_request_refresh = refresh
        await coordinator.async_run_command("Lock doors", command)
        assert client.server == "auto"

        b.options = {"server": "new"}
        await mod.async_unload_entry(hass, b)  # what the update listener's reload does
        await mod.async_setup_entry(hass, b)

    asyncio.run(run())
    assert seen == [("VIN_A", "auto"), ("VIN_B", "old"), ("command", "old"), ("VIN_B", "new")]


@pytest.mark.parametrize(
    ("server", "hosts"),
    [("new", {"gateway.mgindia.co.in"}), ("old", {"iov-tap.mgindia.co.in"})],
)
def test_the_other_server_is_not_contacted(monkeypatch, server, hosts):
    contacted = set()

    class Session:
        def _fail(self, url):
            contacted.add(url.split("/")[2])
            raise ClientConnectionError("offline")

        def request(self, method, url, **k):
            self._fail(url)

        def post(self, url, **k):
            self._fail(url)

        def get(self, url, **k):
            self._fail(url)

    monkeypatch.setattr(client_module, "STATUS_DELAY", 0)
    coordinator = MgIndiaCoordinator(
        None, MgIndiaClient(Session(), PHONE, "password"), "V", None, 30, 5, server=server
    )
    with pytest.raises(UpdateFailed):
        asyncio.run(coordinator._async_update_data())
    assert contacted == hosts


@pytest.mark.parametrize(
    ("server", "message"),
    [
        ("old", "MG's older server needs your PIN. Add it under Configure."),
        (
            "auto",
            "MG's newer server couldn't do this. Add your PIN under Configure to use the older one.",
        ),
    ],
)
def test_pin_message(server, message):
    client = MgIndiaClient(None, PHONE, "pw")
    if server == "auto":
        # The newer server does not have the car, so the command goes to the older one.
        client._old_until["V"] = float("inf")
    coordinator = MgIndiaCoordinator(None, client, "V", None, 30, 5, server=server)
    coordinator.async_update_listeners = lambda: None

    async def run():
        with pytest.raises(HomeAssistantError) as info:
            await coordinator.async_run_command(
                "Lock doors", lambda: client.control_door_lock(True)
            )
        assert str(info.value) == message

    asyncio.run(run())


@pytest.mark.parametrize("choice", CHOICES)
def test_reauth_uses_the_choice(monkeypatch, choice):
    used = []

    class FakeClient:
        def __init__(self, *a):
            pass

        @contextlib.asynccontextmanager
        async def for_vehicle(self, vin, pin_hash=None, *, server=None):
            used.append(server)
            yield self

        async def vehicles(self):
            return []

    entry = types.SimpleNamespace(data={"phone": PHONE, "vin": "V"}, options={"server": choice})
    monkeypatch.setattr(config_flow, "MgIndiaClient", FakeClient)
    monkeypatch.setattr(config_flow, "async_get_clientsession", lambda hass: None)
    flow = config_flow.MgIndiaConfigFlow()
    flow.hass = types.SimpleNamespace(
        config_entries=types.SimpleNamespace(async_get_entry=lambda eid: entry)
    )
    flow.flow_id, flow.handler, flow.context = "t", "mg_ismart_india", {"entry_id": "a"}
    result = asyncio.run(flow.async_step_reauth_confirm({"password": "new"}))
    assert result["reason"] == "wrong_vehicle" and used == [choice]


@pytest.mark.parametrize("reading", [None, "new", "old"])
def test_diagnostics_show_the_setting_and_the_reading_server(reading):
    snap = Snapshot(Vehicle("V", "Car"), Capabilities(), Status(server=reading))
    hass = types.SimpleNamespace(
        data={"mg_ismart_india": {"a": {"coordinator": types.SimpleNamespace(data=snap)}}}
    )
    entry = types.SimpleNamespace(entry_id="a", data={"server": "auto"}, options={"server": "old"})
    diag = asyncio.run(async_get_config_entry_diagnostics(hass, entry))
    assert (diag["server"], diag["last_reading_server"]) == ("old", reading)


def test_the_handbrake_entry_is_removed_and_others_are_kept(monkeypatch):
    entries = {
        ("binary_sensor", "mg_ismart_india", f"mg_ismart_india_{vin}_{key}"): f"binary_sensor.{vin}_{key}"
        for vin in ("V", "OTHER")
        for key in ("handbrake", "boot_open")
    }

    def remove(entity_id):
        del entries[next(k for k, v in entries.items() if v == entity_id)]

    registry = types.SimpleNamespace(
        async_get_entity_id=lambda *key: entries.get(key), async_remove=remove
    )
    monkeypatch.setattr(binary_sensor.er, "async_get", lambda hass: registry)
    coordinator = types.SimpleNamespace(
        data=Snapshot(Vehicle("V", "Car"), Capabilities(), Status())
    )
    hass = types.SimpleNamespace(data={"mg_ismart_india": {"a": {"coordinator": coordinator}}})
    added = []
    for _ in range(2):  # the second setup has nothing left to remove
        asyncio.run(
            binary_sensor.async_setup_entry(
                hass, types.SimpleNamespace(entry_id="a"), added.extend
            )
        )
    assert sorted(entries.values()) == [
        "binary_sensor.OTHER_boot_open",
        "binary_sensor.OTHER_handbrake",
        "binary_sensor.V_boot_open",
    ]
    ids = {e.unique_id for e in added}
    assert "mg_ismart_india_V_boot_open" in ids and "mg_ismart_india_V_handbrake" not in ids


def test_labels_come_from_the_translations():
    text = json.loads(
        (Path(mod.__file__).parent / "translations" / "en.json").read_text()
    )
    assert list(text["selector"]["server"]["options"]) == CHOICES
    for step in (text["config"]["step"]["user"], text["options"]["step"]["init"]):
        assert step["data"]["server"] == "MG server"
        assert step["data_description"]["server"]


def _servers(monkeypatch, refusal=None):
    """Count requests per server. The older one is offline, as is the newer one
    unless it is given a login refusal to answer with."""
    count = {"new": 0, "old": 0}

    async def newer(session, method, path, *a, **k):
        count["new"] += 1
        if refusal:
            return newserver.Reply(500, refusal)
        raise newserver.UseOldServer("offline")  # what a network failure raises

    class Older:
        def _fail(self, *a, **k):
            count["old"] += 1
            raise ClientConnectionError("offline")

        request = post = get = _fail

    async def ok(*a):
        return True

    async def nothing(self):
        pass

    monkeypatch.setattr(newserver, "call", newer)
    monkeypatch.setattr(client_module, "STATUS_DELAY", 0)
    monkeypatch.setattr(mod, "async_get_clientsession", lambda hass: Older())
    monkeypatch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", nothing)
    monkeypatch.setattr(MgIndiaCoordinator, "async_request_refresh", nothing)
    monkeypatch.setattr(MgIndiaCoordinator, "async_update_listeners", lambda self: None)
    hass = types.SimpleNamespace(
        data={},
        config_entries=types.SimpleNamespace(
            async_forward_entry_setups=ok, async_unload_platforms=ok
        ),
    )
    return count, hass


@pytest.mark.parametrize("kind", ["command", "poll"])
@pytest.mark.parametrize(
    ("start", "chosen", "reloads_first"),
    [
        ("auto", "new", 0),
        ("new", "old", 0),
        ("old", "new", 0),
        ("auto", "old", 1),  # an earlier reload that kept the setting
    ],
)
def test_nothing_waiting_is_sent_after_the_setting_changes(
    monkeypatch, kind, start, chosen, reloads_first
):
    count, hass = _servers(monkeypatch)
    a = _entry("a", "VIN_A", password="password", pin_hash="0" * 32, server=start)

    async def run():
        await mod.async_setup_entry(hass, a)
        coordinator = hass.data["mg_ismart_india"]["a"]["coordinator"]
        client = coordinator.client
        async with client.for_vehicle("VIN_B"):  # the other car is being read
            task = asyncio.create_task(
                coordinator.async_run_command(
                    "Unlock doors", lambda: client.control_door_lock(False)
                )
                if kind == "command"
                else coordinator._async_update_data()
            )
            await asyncio.sleep(0)
            for _ in range(reloads_first):
                await mod.async_unload_entry(hass, a)
                await mod.async_setup_entry(hass, a)
            a.options = {"server": chosen}
            await mod.async_unload_entry(hass, a)
            await mod.async_setup_entry(hass, a)
        with pytest.raises(HomeAssistantError, match="setting changed"):
            await task

    asyncio.run(run())
    assert count == {"new": 0, "old": 0}


@pytest.mark.parametrize("server", CHOICES)
def test_a_waiting_command_is_sent_when_the_setting_is_unchanged(monkeypatch, server):
    count, hass = _servers(monkeypatch)
    a = _entry("a", "VIN_A", password="password", pin_hash="0" * 32, server=server)

    async def run():
        await mod.async_setup_entry(hass, a)
        coordinator = hass.data["mg_ismart_india"]["a"]["coordinator"]
        client = coordinator.client
        async with client.for_vehicle("VIN_B"):
            task = asyncio.create_task(
                coordinator.async_run_command(
                    "Unlock doors", lambda: client.control_door_lock(False)
                )
            )
            await asyncio.sleep(0)
            await mod.async_unload_entry(hass, a)
            await mod.async_setup_entry(hass, a)
        with pytest.raises(Exception) as info:  # both servers are offline
            await task
        assert "setting changed" not in str(info.value)

    asyncio.run(run())
    assert (count["new"] > 0, count["old"] > 0) == (server != "old", server != "new")


async def _set_up(hass, entry, loaded):
    """Set up an entry on a newer server that refuses the login."""

    async def first(self):
        if not loaded:
            await self._async_update_data()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MgIndiaCoordinator, "async_config_entry_first_refresh", first)
        if not loaded:
            with pytest.raises(ConfigEntryAuthFailed):
                await mod.async_setup_entry(hass, entry)
            return
        await mod.async_setup_entry(hass, entry)
    with pytest.raises(ConfigEntryAuthFailed):
        await hass.data["mg_ismart_india"]["a"]["coordinator"]._async_update_data()


async def _set_up_again(hass, entry, loaded):
    if loaded:
        await mod.async_unload_entry(hass, entry)
    await mod.async_setup_entry(hass, entry)
    coordinator = hass.data["mg_ismart_india"]["a"]["coordinator"]
    with pytest.raises((ConfigEntryAuthFailed, UpdateFailed)):
        await coordinator._async_update_data()


@pytest.mark.parametrize("loaded", [True, False])
@pytest.mark.parametrize("message", ["Something new", "Incorrect password"])
def test_a_refused_login_is_not_sent_again_after_a_change(monkeypatch, message, loaded):
    count, hass = _servers(monkeypatch, refusal=message)
    a = _entry("a", "VIN_A", password="password", server="new")

    async def run():
        await _set_up(hass, a, loaded)
        assert count == {"new": 1, "old": 0}
        a.options = {"server": "auto"}
        await _set_up_again(hass, a, loaded)

    asyncio.run(run())
    assert count["new"] == 1
    # An unrecognised reason leaves the decision to the older server.
    assert (count["old"] > 0) == (message == "Something new")


@pytest.mark.parametrize("loaded", [True, False])
@pytest.mark.parametrize("then", ["reload", "reauth", "removed"])
def test_an_unchanged_setting_starts_over_as_before(monkeypatch, then, loaded):
    count, hass = _servers(monkeypatch, refusal="Incorrect password")
    a = _entry("a", "VIN_A", password="password", server="auto")
    a.state, a.disabled_by = ConfigEntryState.SETUP_ERROR, None

    async def run():
        await _set_up(hass, a, loaded)
        if then == "reauth":
            if loaded:
                await mod.async_unload_entry(hass, a)
            flow = config_flow.MgIndiaConfigFlow()
            flow.hass = types.SimpleNamespace(
                data=hass.data,
                config_entries=types.SimpleNamespace(
                    async_entries=lambda domain: [a],
                    async_update_entry=lambda e, data: False,
                    async_schedule_reload=lambda eid: None,
                ),
            )
            # The setting changes too, and still the confirmed password is tried.
            flow._apply_new_password(PHONE, "password")
            a.options = {"server": "new"}
            await _set_up_again(hass, a, False)
        elif then == "removed":
            if loaded:
                await mod.async_unload_entry(hass, a)
            await mod.async_remove_entry(hass, a)
            assert hass.data["mg_ismart_india"]["kept"] == {}
            a.options = {"server": "new"}
            await _set_up_again(hass, a, False)
        else:
            await _set_up_again(hass, a, loaded)

    asyncio.run(run())
    assert count == {"new": 2, "old": 0}
