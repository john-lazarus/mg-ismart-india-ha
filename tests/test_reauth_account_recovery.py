"""Account-switch recovery uses the same validation as Reconfigure."""
from __future__ import annotations

import asyncio
import copy

import pytest
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from mg_ismart_india_client import MgIndiaLoginRejected, MgIndiaMfaRequired, Vehicle

from test_account_reconfigure import NEW, OLD, _entry, _Harness


def _open(h):
    h.flow.context["source"] = "reauth"
    form = asyncio.run(h.flow.async_step_reauth({}))
    assert (form["type"], form["step_id"]) == ("form", "reauth_confirm")
    assert form["data_schema"]({"password": "submitted"})["phone"] == OLD
    password = next(k for k in form["data_schema"].schema if k == "password")
    assert password.default is vol.UNDEFINED
    return form


def _submit(h, phone=NEW, password="new"):
    return asyncio.run(h.flow.async_step_reauth_confirm({"phone": phone, "password": password}))


def test_failed_primary_mfa_can_switch_to_authorised_secondary(monkeypatch):
    a = _entry(state=ConfigEntryState.SETUP_ERROR)
    sibling = _entry("b", OLD, "VIN_B")
    h = _Harness(monkeypatch, [a, sibling], MgIndiaMfaRequired("MFA active"))
    before = copy.deepcopy((a.data, a.options, sibling.data, sibling.options))
    _open(h)
    result = _submit(h, OLD, "old")
    assert (result["step_id"], result["errors"]) == ("reauth_confirm", {"base": "mfa_enabled"})
    assert (a.data, a.options, sibling.data, sibling.options) == before
    assert h.updates == h.reloads == []
    h.vehicles = [Vehicle("VIN_A", "Car")]
    result = _submit(h, "+91 91234 56780")
    assert result["reason"] == "reconfigure_successful_controls_off"
    assert a.data["phone"] == NEW and a.data["password"] == "new"
    assert a.data["allow_controls"] is False and a.options["allow_controls"] is False
    assert "pin_hash" not in a.data and "pin_hash" not in a.options
    assert (a.entry_id, a.unique_id, a.title) == ("a", "VIN_A", "Car")
    assert (sibling.data, sibling.options) == before[2:]
    assert h.reloads == ["a"]


@pytest.mark.parametrize(
    ("response", "phone", "password", "field", "error"),
    [
        (MgIndiaLoginRejected("refused"), NEW, "bad", "base", "invalid_auth"),
        (MgIndiaMfaRequired("mfa"), NEW, "new", "base", "mfa_enabled"),
        ([Vehicle("OTHER", "Other car")], NEW, "new", "base", "wrong_vehicle"),
        ([], NEW, "new", "base", "wrong_vehicle"),
        (None, "12345", "new", "phone", "invalid_phone"),
        (None, NEW, "", "base", "invalid_auth"),
    ],
)
def test_recovery_switch_refusals_keep_repair_open_and_save_nothing(
    monkeypatch, response, phone, password, field, error
):
    a = _entry(state=ConfigEntryState.SETUP_ERROR)
    h = _Harness(monkeypatch, [a], response)
    before = copy.deepcopy((a.data, a.options))
    _open(h)
    result = _submit(h, phone, password)
    assert (result["type"], result["step_id"], result["errors"]) == (
        "form", "reauth_confirm", {field: error}
    )
    assert (a.data, a.options) == before
    assert h.updates == h.reloads == []
    assert result["data_schema"]({"password": "submitted"})["phone"] == phone
    assert next(k for k in result["data_schema"].schema if k == "password").default is vol.UNDEFINED
    if error == "invalid_phone" or not password:
        assert not h.created
    h.vehicles = [Vehicle("VIN_A", "Car")]
    assert _submit(h)["reason"] == "reconfigure_successful_controls_off"


def test_recovery_switch_does_not_overwrite_existing_destination_account(monkeypatch):
    a = _entry(state=ConfigEntryState.SETUP_ERROR)
    sibling = _entry("b", NEW, "VIN_B", password="existing")
    h = _Harness(monkeypatch, [a, sibling])
    _open(h)
    result = _submit(h)
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "account_password_conflict"}
    assert h.created == h.updates == h.reloads == []


def test_open_repair_cannot_switch_back_after_another_flow_changed_account(monkeypatch):
    a = _entry()
    h = _Harness(monkeypatch, [a])
    _open(h)
    a.data.update(phone=NEW, password="other")
    assert _submit(h, OLD, "old")["reason"] == "reauth_entry_changed"
    assert a.data["phone"] == NEW and a.data["password"] == "other"
    assert h.created == h.updates == h.reloads == []


def test_recovery_switch_aborts_if_settings_change_during_vehicle_check(monkeypatch):
    a = _entry()
    h = _Harness(monkeypatch, [a])
    _open(h)
    h.on_read = lambda: a.options.update(server="old")
    assert _submit(h)["reason"] == "reauth_entry_changed"
    assert a.data["phone"] == OLD and h.updates == h.reloads == []


def test_same_number_entered_with_country_code_preserves_controls(monkeypatch):
    a = _entry(state=ConfigEntryState.SETUP_ERROR)
    b = _entry("b", OLD, "VIN_B")
    c = _entry("c", NEW, "VIN_C", password="other")
    h = _Harness(monkeypatch, [a, b, c])
    before = copy.deepcopy([(e.data, e.options) for e in (a, b, c)])
    _open(h)
    assert _submit(h, "+91 98765 43210")["reason"] == "reauth_successful"
    for e, (data, options) in zip((a, b), before):
        assert e.data == {**data, "password": "new"} and e.options == options
    assert (c.data, c.options) == before[2]
    assert h.created == [(OLD, "new")] and h.reloads == ["a"]
