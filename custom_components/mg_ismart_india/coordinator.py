from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
import logging
from typing import TypeVar

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from aiohttp import ClientError
from mg_ismart_india_client import (
    MgIndiaApiError,
    MgIndiaClient,
    MgIndiaCommandIndeterminate,
    MgIndiaCommandRefused,
    MgIndiaLoginRejected,
    MgIndiaPinRequired,
    MgIndiaVehicleUnreachable,
    Snapshot,
    Status,
)

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
_T = TypeVar("_T")

ACCOUNT_CHANGED = "The MG account changed, so nothing was sent. Try again."
SERVER_CHANGED = "The MG server setting changed, so nothing was sent. Try again."
PIN_REQUIRED = (
    "MG's newer server couldn't do this. "
    "Add your PIN under Configure to use the older one."
)
PIN_REQUIRED_OLD = "MG's older server needs your PIN. Add it under Configure."


def _fill_saved(saved: Status, live: Status | None, electric: bool) -> Status:
    """A saved reading, with what it lacks taken from the last live one."""
    if live is None:
        return saved
    kept = {
        f.name: getattr(live, f.name)
        for f in fields(saved)
        if getattr(saved, f.name) in (None, ())
    }
    if saved.gps and not saved.gps.has_fix:
        kept["gps"] = live.gps
    if electric:
        # A 0 means the battery level was not reported.
        if not saved.fuel_level:
            kept["fuel_level"] = live.fuel_level
        elif live.charge:
            # The Battery sensor prefers the charge level; let the saved one show.
            kept["charge"] = replace(live.charge, soc=None)
    return replace(saved, **kept)


def car_is_on(status: Status) -> bool | None:
    """False when power mode and engine status are both 0, None if neither was sent.

    Also None for a saved reading: its power mode is that of the last live one.
    """
    if status.is_saved:
        return None
    modes = [m for m in (status.power_mode_raw, status.engine_status_raw) if m is not None]
    return any(modes) if modes else None


class MgIndiaCoordinator(DataUpdateCoordinator):
    def __init__(
        self,
        hass: HomeAssistant,
        client: MgIndiaClient,
        vin: str | None,
        pin_hash: str | None,
        parked_min: int,
        active_min: int,
        allow_controls: bool = False,
        server: str = "auto",
    ):
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=parked_min),
        )
        self.client = client
        self.vin = vin
        self.pin_hash = pin_hash
        self.allow_controls = allow_controls
        self.server = server
        # What the entry says now; setup replaces this.
        self.account_is_current: Callable[[], bool] = lambda: True
        self.server_setting: Callable[[], str] = lambda: server
        self._live_status: Status | None = None
        self.parked_min = parked_min
        self.active_min = active_min
        self.last_update: datetime | None = None
        self._last_command: datetime | None = None
        self._command_lock = asyncio.Lock()
        self.command_in_progress = False
        self.command_name: str | None = None
        self.last_command_status: str | None = None
        self.last_command_error: str | None = None

    async def _async_update_data(self):
        try:
            async with self.client.for_vehicle(
                self.vin, self.pin_hash, server=self.server
            ) as c:
                # The setting may have changed while this waited for the client.
                if not self.account_is_current():
                    raise UpdateFailed(ACCOUNT_CHANGED)
                if self.server_setting() != self.server:
                    raise UpdateFailed(SERVER_CHANGED)
                try:
                    snap = await self._fetch(c)
                except MgIndiaVehicleUnreachable as err:
                    snap = await self._saved(c, err)
        except MgIndiaLoginRejected as err:
            # Only a definitive login refusal: HA stops polling and asks the user to sign in again.
            raise ConfigEntryAuthFailed from err
        except (MgIndiaApiError, ClientError, TimeoutError) as err:
            raise UpdateFailed(str(err) or type(err).__name__) from err
        s = snap.status
        if s.is_saved:
            # "Last update" keeps the last live time.
            self.update_interval = timedelta(minutes=self.parked_min)
            return snap
        self._live_status = s
        # A status poll wakes the car (CAN reads on), so CAN activity is not "active".
        # A car that is on stays active when stopped in traffic, where its speed is 0.
        active = (
            (s.charge and s.charge.is_charging)
            or s.climate_running
            or s.is_moving
            or car_is_on(s)
        )
        self.update_interval = timedelta(
            minutes=self.active_min if active else self.parked_min
        )
        self.last_update = datetime.now(UTC)
        return snap

    async def _fetch(self, c: MgIndiaClient):
        if not c.vehicle or c.vehicle.vin != c.vin:
            await c.vehicles()
        vehicle = c.vehicle
        if not vehicle.is_electric:
            return await c.snapshot()
        # Same as client.snapshot(), but the single status poll also asks for
        # the charging frame (status.charge stays None when none arrives).
        caps = await c.refresh_capabilities()
        # The client keeps ordinary status when only the optional charge read is refused.
        status = await c.status(include_charge=True)
        if c.vin != vehicle.vin:
            raise MgIndiaApiError("VIN changed during snapshot")
        return Snapshot(vehicle, caps, status)

    async def _saved(
        self, c: MgIndiaClient, unreachable: MgIndiaVehicleUnreachable
    ) -> Snapshot:
        """MG's saved reading for a car that did not answer, else the original error."""
        vehicle = c.vehicle
        if not vehicle or vehicle.vin != c.vin:
            raise unreachable
        # MG's saved state can predate a command, so it waits for a live reading.
        if self._last_command and (
            self.last_update is None or self.last_update < self._last_command
        ):
            raise unreachable
        try:
            status = await c.saved_status()
        except MgIndiaLoginRejected:
            raise
        except (MgIndiaApiError, ClientError, TimeoutError):
            raise unreachable
        status = _fill_saved(status, self._live_status, vehicle.is_electric)
        return Snapshot(vehicle, c.capabilities, status)

    async def async_run_command(
        self,
        name: str,
        operation: Callable[[], Awaitable[_T]],
        refresh_if_indeterminate: bool = False,
    ) -> _T:
        if self._command_lock.locked():
            raise HomeAssistantError(
                f"Another MG remote command is already running: {self.command_name}"
            )
        async with self._command_lock:
            self.command_in_progress = True
            self.command_name = name
            self.last_command_status = "processing"
            self.last_command_error = None
            self.async_update_listeners()
            try:
                async with self.client.for_vehicle(
                    self.vin, self.pin_hash, server=self.server
                ):
                    if not self.account_is_current():
                        raise HomeAssistantError(ACCOUNT_CHANGED)
                    if self.server_setting() != self.server:
                        raise HomeAssistantError(SERVER_CHANGED)
                    # Set before sending: a command that fails may still reach the car.
                    self._last_command = datetime.now(UTC)
                    result = await operation()
                self.last_command_status = "refreshing"
                self.async_update_listeners()
                await self.async_request_refresh()
                self.last_command_status = "success"
                return result
            except Exception as err:
                self.last_command_status = "failed"
                message = None
                if isinstance(err, MgIndiaPinRequired):
                    message = PIN_REQUIRED_OLD if self.server == "old" else PIN_REQUIRED
                elif isinstance(err, MgIndiaCommandRefused):
                    message = err.reason or str(err)
                self.last_command_error = message or str(err)
                if refresh_if_indeterminate and isinstance(err, MgIndiaCommandIndeterminate):
                    # Lock already released here; a failed read must not hide the original error.
                    with contextlib.suppress(Exception):
                        await self.async_request_refresh()
                if message:
                    raise HomeAssistantError(message) from err
                raise
            finally:
                self.command_in_progress = False
                self.async_update_listeners()
