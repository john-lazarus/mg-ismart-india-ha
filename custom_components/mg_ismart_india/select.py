from __future__ import annotations

from homeassistant.components.select import SelectEntity

from .const import DOMAIN
from .coordinator import car_is_on
from .entity import MgIndiaEntity


async def async_setup_entry(hass, entry, async_add_entities):
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data["coordinator"]
    entities = []
    if coordinator.data and coordinator.data.capabilities.heated_seats:
        entities.extend(
            [
                MgSeat(coordinator, data["client"], "driver"),
                MgSeat(coordinator, data["client"], "passenger"),
            ]
        )
    if coordinator.data and getattr(
        coordinator.data.capabilities, "ventilated_seats", False
    ):
        entities.extend(
            MgSeatVentilation(coordinator, data["client"], side)
            for side in ("driver", "passenger")
        )
    async_add_entities(entities)


class MgSeat(MgIndiaEntity, SelectEntity):
    _attr_options = ["0", "1", "2", "3"]

    def __init__(self, coordinator, client, side):
        super().__init__(
            coordinator, f"{side}_heated_seat", f"{side.title()} Heated Seat"
        )
        self.client = client
        self.side = side
        self.heat_side = "front_left" if side == "driver" else "front_right"

    @property
    def available(self):
        return (
            super().available
            and self.coordinator.allow_controls
            and not getattr(self.coordinator, "command_in_progress", False)
        )

    @property
    def current_option(self):
        level = getattr(self.status, f"{self.heat_side}_seat_heat_level", None)
        return None if level is None else str(level)

    async def async_select_option(self, option):
        await self.coordinator.async_run_command(
            f"Set {self.side} heated seat",
            lambda: self.client.control_heated_seats(**{self.side: int(option)}),
        )


class MgSeatVentilation(MgIndiaEntity, SelectEntity):
    _attr_options = ["Off", "1", "2", "3"]
    _attr_icon = "mdi:car-seat-cooler"

    def __init__(self, coordinator, client, side):
        super().__init__(
            coordinator,
            f"{side}_seat_ventilation",
            f"{side.title()} Seat Ventilation",
        )
        self.client = client
        self.side = side
        self.vent_side = "front_left" if side == "driver" else "front_right"
        # The speed MG accepted, and the last reading before that.
        self._sent = None

    @property
    def available(self):
        return (
            super().available
            and self.coordinator.allow_controls
            and not getattr(self.coordinator, "command_in_progress", False)
        )

    @property
    def current_option(self):
        # Show it until the car is read again, which can take 10 seconds or more.
        if self._sent and self._sent[1] == self.coordinator.last_update:
            return self._sent[0]
        status = self.status
        # MG's saved reading has no seat levels, only those of the last live one.
        if status is None or status.is_saved:
            return None
        level = getattr(status, f"{self.vent_side}_seat_vent_level", None)
        if level is None:
            # The car leaves the levels out while it is off, and the seats are off then.
            return "Off" if car_is_on(status) is False else None
        return self._attr_options[level] if level < len(self._attr_options) else None

    async def async_select_option(self, option):
        async def send():
            await self.client.control_ventilated_seat(
                self.side, self._attr_options.index(option)
            )
            self._sent = (option, self.coordinator.last_update)

        await self.coordinator.async_run_command(
            f"Set {self.side} seat ventilation", send, refresh_if_indeterminate=True
        )
