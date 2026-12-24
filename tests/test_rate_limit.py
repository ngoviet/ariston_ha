"""Hạn mức cloud (~10 lượt / 10 phút): không vượt, không giữ số cũ như số thật, không mất lệnh."""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.ariston_ha import api as api_mod
from custom_components.ariston_ha import coordinator as coord_mod
from custom_components.ariston_ha.const import READ_BUDGET

from .conftest import BASE, GW, PLANT, mock_cloud
from .test_integration import _eid, _entry, _setup

HEATING = {**PLANT, "on": True, "heatReq": True, "temp": 48.0}


@pytest.fixture(autouse=True)
def no_settle(monkeypatch):
    monkeypatch.setattr(coord_mod, "WRITE_SETTLE_SECONDS", 0)


def _block(aioclient_mock) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{BASE}velis/medPlantData/{GW}", status=429)


async def test_calls_stay_under_quota(hass: HomeAssistant, aioclient_mock, freezer, monkeypatch):
    """Đun liên tục 2 giờ: mọi cửa sổ 10 phút đều dưới 10 lượt gọi."""
    monkeypatch.setattr(api_mod.time, "monotonic", lambda: dt_util.utcnow().timestamp())
    mock_cloud(aioclient_mock, plant=HEATING)
    stamps: list[float] = []
    original = api_mod.AristonApi._count_call

    def spy(self, status):
        stamps.append(dt_util.utcnow().timestamp())
        original(self, status)

    monkeypatch.setattr(api_mod.AristonApi, "_count_call", spy)
    await _setup(hass)
    for _ in range(7200 // 5):
        freezer.tick(5)
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert len(stamps) > 60  # vẫn đọc đều
    assert max(sum(1 for t in stamps if s <= t < s + 600) for s in stamps) <= READ_BUDGET + 1


async def test_429_keeps_then_marks_stale_then_recovers(hass, aioclient_mock, freezer):
    mock_cloud(aioclient_mock, plant=HEATING)
    entry = await _setup(hass)
    c = entry.runtime_data
    c.api._calls.clear()
    wh = _eid(hass, "water_heater", "water_heater")
    last = _eid(hass, "sensor", "last_update")
    read_at = hass.states.get(last).state

    _block(aioclient_mock)
    freezer.tick(120)
    await c.async_refresh()
    assert hass.states.get(wh).attributes["current_temperature"] == 48.0
    assert hass.states.get(last).state == read_at  # không giả vờ là số mới

    freezer.tick(timedelta(minutes=15))
    await c.async_refresh()
    assert hass.states.get(wh).state == "unavailable"
    assert hass.states.get(last).state == read_at

    aioclient_mock.clear_requests()
    mock_cloud(aioclient_mock, plant={**HEATING, "temp": 67.0})
    freezer.tick(120)
    await c.async_refresh()
    assert hass.states.get(wh).attributes["current_temperature"] == 67.0
    assert hass.states.get(last).state != read_at


async def test_reads_leave_quota_for_commands(hass, cloud, aioclient_mock):
    entry = await _setup(hass)
    c = entry.runtime_data
    while c.api.calls_in_window() < READ_BUDGET:
        c.api._count_call(200)
    before = aioclient_mock.call_count
    await c.async_refresh()
    assert aioclient_mock.call_count == before
    assert c.last_update_success


async def test_command_kept_when_read_back_blocked(hass, cloud, aioclient_mock):
    await _setup(hass)
    sw = _eid(hass, "switch", "power")
    _block(aioclient_mock)
    aioclient_mock.post(f"{BASE}velis/medPlantData/{GW}/switch", json={})
    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    assert hass.states.get(sw).state == "on"


async def test_command_blocked_raises(hass, cloud, aioclient_mock):
    await _setup(hass)
    sw = _eid(hass, "switch", "power")
    aioclient_mock.clear_requests()
    aioclient_mock.post(f"{BASE}velis/medPlantData/{GW}/switch", status=429)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    assert hass.states.get(sw).state == "off"


async def test_setup_retry_reuses_login(hass, aioclient_mock):
    """Khởi động lúc đang bị chặn: các lần thử lại không đăng nhập thêm."""
    aioclient_mock.post(BASE + "accounts/login", json={"token": "tok"})
    aioclient_mock.get(f"{BASE}velis/medPlantData/{GW}", status=429)
    entry = _entry()
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.config_entries.async_reload(entry.entry_id)
    aioclient_mock.clear_requests()
    mock_cloud(aioclient_mock)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert not [c for c in aioclient_mock.mock_calls if str(c[1]).endswith("accounts/login")]
    assert hass.states.get(_eid(hass, "switch", "power")).state == "off"
