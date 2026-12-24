"""Hằng số cho Ariston NET.

Endpoint và body lấy từ app Ariston NET 7.0.2.40360 (`WheMedPlantDataProxy`,
`WheTimeProgProxy`, DTO `ChangeMedTemperatureDto` / `ChangeValueDto` /
`ChangeMedPowerOffTimerDto`) và đối chiếu bằng request thật trên bình Slim3.
"""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "ariston_ha"

API_URL = "https://www.ariston-net.remotethermo.com/api/v2/"
# Cloud chấp nhận User-Agent này (thư viện fustom dùng từ lâu); không cần giả app Android.
USER_AGENT = "RestSharp/106.11.7.0"
REQUEST_TIMEOUT = 30

CONF_GATEWAY = "gw"
CONF_SCAN_INTERVAL = "scan_interval"

# Hạn mức cloud, đo thật 2026-12-24: ~10 lượt gọi trong cửa sổ TRƯỢT 10 phút, tính chung mọi token
# (đăng nhập lại không né được); lượt bị 429 không tính thêm. Hỏi mỗi 60 s là chạm trần ⇒ cứ
# 11–14 phút lại mù ≥ 5 phút.
RATE_WINDOW_SECONDS = 600
# Lượt đọc định kỳ dừng ở mức này, chừa phần còn lại cho lệnh ghi (bật/tắt, nhiệt đặt).
READ_BUDGET = 8
# Đọc phụ (cài đặt, lịch, điện năng, lỗi bus) chỉ chen vào khi cửa sổ còn rộng.
SLOW_READ_BUDGET = 5

# Chu kỳ đọc trạng thái bình khi không đun (3–4 lượt / 10 phút).
DEFAULT_SCAN_INTERVAL = 180
MIN_SCAN_INTERVAL = 60
MAX_SCAN_INTERVAL = 600
# Đang đun: nhiệt độ đổi nhanh ⇒ đọc dày hơn (6–7 lượt / 10 phút).
HEATING_SCAN_INTERVAL = 90
# Cài đặt, lịch tuần, điện năng, lỗi bus: đổi chậm, cloud cập nhật thưa.
SLOW_INTERVAL = timedelta(minutes=60)
SLOW_RETRY_INTERVAL = timedelta(minutes=10)
# Bị HTTP 429 (vd. app trên điện thoại dùng hết hạn mức): thử lại sau chừng này.
RATE_LIMIT_BACKOFF = timedelta(seconds=60)
# Quá lâu không đọc được cloud ⇒ entity unavailable, không giữ số cũ như số thật.
STALE_AFTER = timedelta(minutes=15)
# Cloud cần vài giây trước khi medPlantData phản ánh lệnh vừa ghi.
WRITE_SETTLE_SECONDS = 4

# `sys` trong velis/plants
SYS_VELIS = 4
# `wheType` 3 = họ "Med" (app) — thư viện fustom gọi là Lydos.
WHE_TYPE_MED = 3
# `wheModelType` (eWheModel trong app)
WHE_MODEL_NAMES = {32: "Slim3"}

# eMedPlantMode
MODE_MANUAL = 1
MODE_PROGRAM = 5
MODE_BOOST = 9
MODE_EXTERNAL = 11
MODE_AUTO_POWER_OFF = 12
# Tên hiển thị giữ đúng chữ in hoa như integration cũ — dashboard so sánh 'MANUAL' / 'PROGRAM'.
MODE_NAMES = {
    MODE_MANUAL: "MANUAL",
    MODE_PROGRAM: "PROGRAM",
    MODE_BOOST: "BOOST",
    MODE_EXTERNAL: "EXTERNAL",
    MODE_AUTO_POWER_OFF: "AUTO_POWER_OFF",
}
# App ẩn Boost với Slim3 ⇒ chỉ cho chọn 2 chế độ này.
SELECTABLE_MODES = (MODE_MANUAL, MODE_PROGRAM)

# Hẹn giờ tắt — đúng 4 mức của app (HomeVelisActivity.btnAutoPowerOffClick).
AUTO_POWER_OFF_MINUTES = (15, 30, 60, 90)

# plantSettings (ePlantSettingIdDto) — giá trị trên dây là số thực.
SETTING_MAX_TEMP = "MedMaxSetpointTemperature"
SETTING_MAX_TEMP_MIN = "MedMaxSetpointTemperatureMin"
SETTING_MAX_TEMP_MAX = "MedMaxSetpointTemperatureMax"
SETTING_ANTI_LEGIONELLA = "MedAntilegionellaOnOff"
SETTING_HEATING_RATE = "MedHeatingRate"

MIN_TEMP = 40.0
DEFAULT_MAX_TEMP = 80.0

# timeProgs: `days` trên dây là số .NET DayOfWeek (Chủ nhật = 0), KHÔNG phải tên enum Kotlin.
DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

# consSequencesApi8: k = loại (2 = nước nóng), p = kỳ; phần tử cuối = hiện tại.
CONSUMPTION_DHW = 2
PERIOD_24H = 1
PERIOD_7D = 2
