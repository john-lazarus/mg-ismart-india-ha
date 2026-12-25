import pytest
from homeassistant import config_entries
from homeassistant.helpers import frame, update_coordinator


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # The tests in a real Home Assistant use its async fixtures.
    if config.pluginmanager.hasplugin("asyncio"):
        config.option.asyncio_mode = "auto"


@pytest.fixture(autouse=True)
def _no_running_home_assistant(monkeypatch):
    # Home Assistant sets these up at startup and the tests run without an instance.
    for module in (frame, update_coordinator):
        if module is frame or hasattr(module, "report_usage"):
            monkeypatch.setattr(module, "report_usage", lambda *a, **k: None, raising=False)
    if hasattr(config_entries, "persistent_notification"):
        monkeypatch.setattr(
            config_entries.persistent_notification, "async_dismiss", lambda *a, **k: None
        )
