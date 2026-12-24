"""Coordinator: đọc trạng thái bình trong hạn mức cloud, cài đặt/lịch/điện năng chậm hơn."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AristonApi, AristonApiError, AristonAuthError, AristonRateLimitError
from .const import (
    CONF_GATEWAY,
    CONF_SCAN_INTERVAL,
    CONSUMPTION_DHW,
    DEFAULT_SCAN_INTERVAL,
    HEATING_SCAN_INTERVAL,
    RATE_LIMIT_BACKOFF,
    READ_BUDGET,
    SLOW_INTERVAL,
    SLOW_READ_BUDGET,
    SLOW_RETRY_INTERVAL,
    STALE_AFTER,
    WRITE_SETTLE_SECONDS,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class AristonData:
    """Ảnh chụp mỗi chu kỳ. `plant` luôn có; phần chậm giữ giá trị cũ khi chưa tới hạn."""

    plant: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    time_prog: dict[str, Any] | None = None
    consumption: list[dict[str, Any]] = field(default_factory=list)
    # None = chưa đọc được (cloud busErrors trả HTTP 500 từ 2026-10-22) → errors_count unavailable
    bus_errors: list[dict[str, Any]] | None = None


def consumption_sequence(
    consumption: list[dict[str, Any]], period: int
) -> list[float] | None:
    """Dãy điện năng nước nóng (k=2) cho kỳ `period`, hoặc None."""
    for seq in consumption or []:
        if seq.get("k") == CONSUMPTION_DHW and seq.get("p") == period:
            values = seq.get("v")
            if isinstance(values, list):
                return [float(x) for x in values]
    return None


def schedule_by_day(plans: list[dict[str, Any]], days: tuple[str, ...]) -> dict[str, list[str]]:
    """{Tên ngày: ['HH:MM 60°C', ...]} từ các plan của timeProgs (days = số .NET, CN=0)."""
    out: dict[str, list[str]] = {}
    for plan in plans or []:
        slots = [
            f"{str(s.get('time', ''))[:5]} {float(s.get('temp', 0)):g}°C"
            for s in plan.get("shws") or []
        ]
        for day in plan.get("days") or []:
            if isinstance(day, int) and 0 <= day < len(days):
                out[days[day]] = slots
    return out


class AristonCoordinator(DataUpdateCoordinator[AristonData]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, api: AristonApi) -> None:
        self._idle_interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            name=entry.title,
            update_interval=timedelta(seconds=self._idle_interval),
            config_entry=entry,
        )
        self.api = api
        self.gw: str = entry.data[CONF_GATEWAY]
        self.device_info: dict[str, Any] = dict(entry.data.get("device") or {})
        self._data = AristonData()
        # Lần cuối medPlantData đọc được THẬT từ cloud.
        self.last_read: datetime | None = None
        self._slow_due: dict[str, datetime] = {}
        self._rate_limited_until: datetime | None = None
        self._read_failing = False

    @property
    def is_fresh(self) -> bool:
        """False khi quá lâu không đọc được cloud ⇒ entity unavailable thay vì giữ số cũ."""
        limit = max(STALE_AFTER, timedelta(seconds=3 * self._idle_interval))
        return self.last_read is not None and dt_util.utcnow() - self.last_read < limit

    async def _async_update_data(self) -> AristonData:
        now = dt_util.utcnow()
        limited = self._rate_limited_until is not None and now < self._rate_limited_until
        # Hết phần hạn mức dành cho đọc thì bỏ lượt này: phần còn lại để cho lệnh ghi.
        if not limited and self.api.calls_in_window() < READ_BUDGET:
            try:
                await self._read_plant()
                await self._read_slow()
            except AristonAuthError as err:
                raise UpdateFailed(f"Đăng nhập Ariston thất bại: {err}") from err
            except AristonApiError as err:
                self._note_read_error(err)
        if not self._data.plant:
            raise UpdateFailed("Chưa đọc được medPlantData từ cloud Ariston")
        self._adapt_interval()
        return self._data

    async def _read_plant(self) -> None:
        plant = await self.api.async_get_plant_data(self.gw)
        if not plant:
            raise AristonApiError("Cloud không trả medPlantData")
        self._data.plant = plant
        self.last_read = dt_util.utcnow()
        self._rate_limited_until = None
        if self._read_failing:
            self._read_failing = False
            _LOGGER.info("Đọc lại được cloud Ariston")

    def _note_read_error(self, err: AristonApiError) -> None:
        if isinstance(err, AristonRateLimitError):
            self._rate_limited_until = dt_util.utcnow() + RATE_LIMIT_BACKOFF
        # Chỉ báo lần đầu của mỗi đợt lỗi, tránh lặp trong log.
        level = logging.DEBUG if self._read_failing else logging.WARNING
        self._read_failing = True
        _LOGGER.log(
            level,
            "Không đọc được cloud Ariston, tạm giữ số lần đọc trước (%s): %s",
            self.last_read,
            err,
        )

    def _adapt_interval(self) -> None:
        heating = bool(self._data.plant.get("on")) and bool(self._data.plant.get("heatReq"))
        seconds = min(HEATING_SCAN_INTERVAL, self._idle_interval) if heating else self._idle_interval
        if self._rate_limited_until is not None:
            seconds = min(seconds, int(RATE_LIMIT_BACKOFF.total_seconds()))
        self.update_interval = timedelta(seconds=seconds)

    async def _read_slow(self) -> None:
        """Đọc các phần đổi chậm đã tới hạn. Lần đầu đọc hết, sau đó mỗi chu kỳ tối đa một phần."""
        readers = {
            "settings": self.api.async_get_plant_settings,
            "consumption": self.api.async_get_consumption,
            "time_prog": self.api.async_get_time_program,
            # busErrors từng trả 500 dài ngày; để None ⇒ errors_count unavailable.
            "bus_errors": self.api.async_get_bus_errors,
        }
        first = not self._slow_due
        for name, read in readers.items():
            now = dt_util.utcnow()
            if name in self._slow_due and now < self._slow_due[name]:
                continue
            if not first and self.api.calls_in_window() >= SLOW_READ_BUDGET:
                return
            try:
                setattr(self._data, name, await read(self.gw))
                self._slow_due[name] = now + SLOW_INTERVAL
            except AristonRateLimitError:
                raise
            except AristonApiError as err:
                _LOGGER.debug("Đọc %s lỗi (bỏ qua): %s", name, err)
                self._slow_due[name] = now + SLOW_RETRY_INTERVAL
            if not first:
                return

    async def async_write_then_refresh(
        self,
        coro: Awaitable[None],
        *,
        plant: dict[str, Any] | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        """Chạy một lệnh ghi rồi đọc lại sau WRITE_SETTLE_SECONDS.

        `plant` / `settings` = giá trị cloud vừa nhận. Đọc lại được thì số cloud thay thế; đọc lại
        bị chặn (429) thì vẫn hiện đúng lệnh đã nhận thay vì trạng thái trước lệnh.
        """
        try:
            await coro
        except AristonRateLimitError as err:
            raise HomeAssistantError(
                "Cloud Ariston đang chặn vì quá số lượt gọi (~10 lượt / 10 phút), thử lại sau ít phút"
            ) from err
        except AristonApiError as err:
            raise HomeAssistantError(f"Lệnh Ariston lỗi: {err}") from err
        self._data.plant.update(plant or {})
        self._data.settings.update(settings or {})
        await asyncio.sleep(WRITE_SETTLE_SECONDS)
        try:
            await self._read_plant()
        except AristonApiError as err:
            self._note_read_error(err)
        self._adapt_interval()
        self.async_set_updated_data(self._data)

    async def async_refresh_slow(self, *names: str) -> None:
        """Đánh dấu tới hạn (mặc định: tất cả) rồi đọc; phần chưa kịp sẽ đọc ở chu kỳ sau."""
        for name in names or tuple(self._slow_due):
            self._slow_due[name] = dt_util.utcnow()
        try:
            await self._read_slow()
        except AristonApiError as err:
            self._note_read_error(err)
        self.async_set_updated_data(self._data)
