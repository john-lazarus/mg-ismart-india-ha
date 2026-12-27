from __future__ import annotations
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er
from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorDeviceClass,
)
from .const import DOMAIN
from .coordinator import car_is_on
from .entity import MgIndiaEntity

BINS = [
    ("driver_door_open", "Driver Door", BinarySensorDeviceClass.DOOR),
    ("passenger_door_open", "Passenger Door", BinarySensorDeviceClass.DOOR),
    ("rear_left_door_open", "Rear Left Door", BinarySensorDeviceClass.DOOR),
    ("rear_right_door_open", "Rear Right Door", BinarySensorDeviceClass.DOOR),
    ("boot_open", "Boot", BinarySensorDeviceClass.DOOR),
    ("bonnet_open", "Bonnet", BinarySensorDeviceClass.DOOR),
    ("driver_window_open", "Driver Window", BinarySensorDeviceClass.WINDOW),
    ("passenger_window_open", "Passenger Window", BinarySensorDeviceClass.WINDOW),
    ("rear_left_window_open", "Rear Left Window", BinarySensorDeviceClass.WINDOW),
    ("rear_right_window_open", "Rear Right Window", BinarySensorDeviceClass.WINDOW),
    ("sunroof_open", "Sunroof", BinarySensorDeviceClass.OPENING),
    ("climate_running", "Climate Running", BinarySensorDeviceClass.RUNNING),
    ("can_bus_active", "CAN Bus Active", BinarySensorDeviceClass.RUNNING),
    ("side_lights", "Side Lights", BinarySensorDeviceClass.LIGHT, "side_lights_on"),
    ("dipped_beam", "Dipped Beam", BinarySensorDeviceClass.LIGHT, "dipped_beam_on"),
    ("main_beam", "Main Beam", BinarySensorDeviceClass.LIGHT, "main_beam_on"),
]


CHARGE_BINS = [
    ("charging", "Charging", BinarySensorDeviceClass.BATTERY_CHARGING, "is_charging"),
    ("plugged_in", "Plugged In", BinarySensorDeviceClass.PLUG, "is_plugged_in"),
]


async def async_setup_entry(hass, entry, async_add_entities):
    c = hass.data[DOMAIN][entry.entry_id]["coordinator"]
    ev = c.data.vehicle.is_electric
    # The Handbrake sensor was removed in 1.1.0; drop what it left behind.
    registry = er.async_get(hass)
    if entity_id := registry.async_get_entity_id(
        "binary_sensor", DOMAIN, f"{DOMAIN}_{c.data.vehicle.vin}_handbrake"
    ):
        registry.async_remove(entity_id)
    async_add_entities(
        [MgIndiaBinary(c, *b) for b in BINS]
        + [MgChargeBinary(c, *b) for b in CHARGE_BINS if ev]
        + [MgCarOn(c), MgCommandInProgress(c)]
    )


class MgIndiaBinary(MgIndiaEntity, BinarySensorEntity):
    def __init__(self, c, key, name, cls, attr=None):
        super().__init__(c, key, name)
        self._attr_device_class = cls
        self._attr = attr or key
        if key == "can_bus_active":
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_entity_registry_enabled_default = False

    @property
    def is_on(self):
        return getattr(self.status, self._attr, None) if self.status else None


class MgChargeBinary(MgIndiaEntity, BinarySensorEntity):
    def __init__(self, c, key, name, cls, attr):
        super().__init__(c, key, name)
        self._attr_device_class = cls
        self._attr = attr

    @property
    def is_on(self):
        return getattr(getattr(self.status, "charge", None), self._attr, None)


class MgCarOn(MgIndiaEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, c):
        super().__init__(c, "car_on", "Car On")

    @property
    def is_on(self):
        return car_is_on(self.status) if self.status else None

    @property
    def extra_state_attributes(self):
        return {
            "power_mode": getattr(self.status, "power_mode_raw", None),
            "engine_status": getattr(self.status, "engine_status_raw", None),
        }


class MgCommandInProgress(MgIndiaEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, c):
        super().__init__(c, "remote_command_in_progress", "Remote Command In Progress")

    @property
    def is_on(self):
        return getattr(self.coordinator, "command_in_progress", False)

    @property
    def extra_state_attributes(self):
        return {
            "command": getattr(self.coordinator, "command_name", None),
            "status": getattr(self.coordinator, "last_command_status", None),
            "error": getattr(self.coordinator, "last_command_error", None),
        }
