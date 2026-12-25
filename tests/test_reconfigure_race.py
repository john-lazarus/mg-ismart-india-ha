"""A re-authentication still waiting for MG while the entry moves to another account."""
from __future__ import annotations

import asyncio

from test_account_reconfigure import NEW, OLD, _entry, _Harness


def test_reauth_password_stays_on_the_account_it_was_typed_for(monkeypatch):
    a, b = _entry(), _entry("b", OLD, "VIN_B")
    c = _entry("c", NEW, "VIN_C", password="other")
    h = _Harness(monkeypatch, [a, b, c])
    old_shared, new_shared = h.FakeClient(None, OLD, "old"), h.FakeClient(None, NEW, "other")
    old_shared.reset_login_rejection = new_shared.reset_login_rejection = lambda: None
    h.accounts.update({OLD: {"client": old_shared}, NEW: {"client": new_shared}})
    # Reconfigure finishes for this entry while the re-authentication waits.
    h.on_read = lambda: a.data.update(phone=NEW, password="other")
    result = asyncio.run(h.flow.async_step_reauth_confirm({"password": "typed"}))
    assert result["reason"] == "reauth_successful"
    assert (old_shared.password, b.data["password"]) == ("typed", "typed")
    assert (new_shared.password, a.data["password"], c.data["password"]) == ("other",) * 3
