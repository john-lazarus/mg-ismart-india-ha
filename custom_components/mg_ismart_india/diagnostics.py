from __future__ import annotations
from dataclasses import asdict, is_dataclass
import math

from .const import (
    CONF_PASSWORD,
    CONF_PHONE,
    CONF_PIN_HASH,
    CONF_SERVER,
    CONF_VIN,
    DOMAIN,
)

_CORNERS = ("front_left", "front_right", "rear_left", "rear_right")
_CHARGE_KEYS = ("soc", "charging_voltage", "charging_current", "battery_energy_kwh")


def _safe_dataclass(value):
    return asdict(value) if is_dataclass(value) else None


def _num(value):
    """A finite JSON number, or None for text, bools, objects and NaN."""
    if type(value) is int or (type(value) is float and math.isfinite(value)):
        return value
    return None


def _status(status):
    basic = status.raw.get("basicVehicleStatus") if isinstance(status.raw, dict) else None
    basic = basic if isinstance(basic, dict) else {}
    front_right = basic.get("frontRrightTyrePressure")  # the protocol's own spelling
    if front_right is None:
        front_right = basic.get("frontRightTyrePressure")
    raw = (
        basic.get("frontLeftTyrePressure"),
        front_right,
        basic.get("rearLeftTyrePressure"),
        basic.get("rearRightTyrePressure"),
    )
    psi = (
        status.front_left_tyre_psi,
        status.front_right_tyre_psi,
        status.rear_left_tyre_psi,
        status.rear_right_tyre_psi,
    )
    charge = status.charge
    return {
        "tyres": {
            "raw": {k: _num(v) for k, v in zip(_CORNERS, raw)},
            "psi": {k: _num(v) for k, v in zip(_CORNERS, psi)},
        },
        "vehicle_alerts": [
            [a, b] for a, b in status.vehicle_alerts if type(a) is int and type(b) is int
        ],
        "charge": {k: _num(getattr(charge, k, None)) for k in _CHARGE_KEYS}
        if charge is not None
        else None,
    }


async def async_get_config_entry_diagnostics(hass, entry):
    data = dict(entry.data)
    for key in (CONF_PASSWORD, CONF_PIN_HASH, CONF_PHONE, CONF_VIN):
        data.pop(key, None)
    runtime = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    snap = getattr(runtime.get("coordinator"), "data", None)
    vehicle = getattr(snap, "vehicle", None) if snap else None
    settings = {**entry.data, **getattr(entry, "options", {})}
    return {
        "entry": data,
        "control_pin_configured": bool(settings.get(CONF_PIN_HASH)),
        "server": settings.get(CONF_SERVER, "auto"),
        "last_reading_server": snap.status.server if snap else None,
        "showing_saved_reading": bool(snap and snap.status.is_saved),
        "snapshot": {
            "vehicle": {
                "name": getattr(vehicle, "name", None),
                "model": getattr(vehicle, "model", None),
                "model_year": getattr(vehicle, "model_year", None),
                "series": getattr(vehicle, "series", None),
            }
            if vehicle
            else None,
            "capabilities": _safe_dataclass(getattr(snap, "capabilities", None))
            if snap
            else None,
            "status": _status(snap.status) if snap else None,
        },
    }
