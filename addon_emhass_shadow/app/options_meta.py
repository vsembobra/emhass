"""Option metadata for the shadow panel settings card.

Every add-on option that can be edited from the panel is described here:
input type, Russian and English label and hint (mirrors config.yaml
translations), range/choices for validation. The panel renders inputs from
this metadata and update_options() validates edits against it, so a bad
value is rejected with a readable message instead of breaking the
Supervisor schema check.

Structured flexible loads use the same save path as scalar settings.
"""

import math
import re
from datetime import date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pv_periods
import settings_lists

# Every option's built-in value. The add-on settings list only VISIBLE (the
# owner's decisions); the rest stay optional in the schema, are applied from
# here. Sensor bindings are empty until the owner explicitly saves them.
DEFAULTS = {
    # No built-in site: unset, the location is Home Assistant's own.
    "latitude": None,
    "longitude": None,
    "time_zone": None,
    "capacity_kwh": 32.0,
    "panel_kwp": 7.0,
    "open_meteo_model": "auto",
    "solcast_api_key": "",
    "solcast_rooftop_id": "",
    "solcast_daily_calls": 4,
    "panel_tilt_deg": 26.0,
    "panel_tilt_schedule": "",
    "panel_azimuth_deg": 195.0,
    "panel_name": settings_lists.MASTER_ARRAY_NAME,
    "panel_inverter": "",
    "panel_mppt": "",
    "panel_start": "",
    "pv_history": [],
    "min_soc_pct": 10.0,
    "max_soc_pct": 100.0,
    "discharge_efficiency": 0.95,
    "charge_efficiency": 0.95,
    "max_charge_kw": 5.0,
    "max_discharge_kw": 5.0,
    "floor_input_entity": "",
    "entity_load_power": "",
    "entity_critical_load_power": "",
    "entity_pv_power": "",
    "entity_pv_counter": "",
    "entity_battery_power": "",
    "entity_grid_power": "",
    "entity_battery_soc": "",
    "entity_outdoor_temperature": "",
    "entity_grid_status": "",
    "entity_grid_voltage": "",
    "entity_export_counter": "",
    "tou_soc_entity_template": "",
    "tou_time_entity_template": "",
    "run_time": "06:47",
    "notifications": True,
    "apply_mode": False,
    "reduce_inverter_writes": False,
    "retrain_enabled": True,
    "retrain_interval_days": 7,
    "optimizer_enabled": True,
    "day_zone_strategy": "flat",
    "tariff_enabled": False,
    "tariff_normal_price": 2.0,
    "tariff_cheap_price": 1.0,
    "tariff_cheap_windows": "23:00-07:00",
    "reserve_cold_start_hours": 0.0,
    "reserve_pv_aware": True,
    "history_backfill_days": 14,
    "entity_battery_soh": "",
    "load_holidays": "",
    "autotune": False,
    "priority_mode": "balanced",
    "publish_sensors": False,
    "backup_layout": "auto",
    "ct_power_pairs": "",
    "deferrable_loads": [],
    "battery_layout": "shared",
    "inverter_topology": "single",
    "extra_inverters": [],
    "extra_pv_arrays": [],
    "tou_zones": 6,
    "tou_soc_step_pct": 5,
    "tou_grid_charge_entity_template": "",
    "outage_memory_days": 14,
    "autonomy_after_hours": 24,
    "history_statistics_days": 365,
    "replan_minutes": 120,
    "tou_grid_charge_on_option": "",
    "tou_grid_charge_off_option": "",
    "calibration_charge_enabled": True,
    "calibration_interval_days": 14,
}

# Shown in the add-on settings by default: only what the owner decides.
VISIBLE = (
    "apply_mode",
    "reduce_inverter_writes",
    "notifications",
    "publish_sensors",
    "min_soc_pct",
    "tariff_enabled",
    "tariff_normal_price",
    "tariff_cheap_price",
    "tariff_cheap_windows",
    "priority_mode",
    "autotune",
    "panel_kwp",
    "open_meteo_model",
    "deferrable_loads",
    "inverter_topology",
    "extra_inverters",
    "extra_pv_arrays",
    "pv_history",
)

# key -> metadata. Types: float, int, bool, str, select, time (HH:MM str).
# label/hint are Russian, label_en/hint_en their English mirror; the panel
# picks per its language switch.
OPTION_META = {
    "backup_layout": {
        "type": "select", "choices": ["auto", "whole", "partial", "flexible"],
        "choice_labels": {"auto": "Авто", "whole": "Весь дом на UPS", "partial": "Частичный резерв", "flexible": "Вне UPS только управляемые приборы"},
        "choice_labels_en": {"auto": "Auto", "whole": "Whole house on UPS", "partial": "Partial backup", "flexible": "Only flexible loads outside UPS"},
        "label": "Резервирование дома", "label_en": "House backup",
        "hint": "Авто использует отдельный датчик UPS, если он есть. Последний режим исключает ВСЮ нагрузку вне UPS из прогноза и ночного плана. Не выбирайте его при наличии там постоянной нагрузки.",
        "hint_en": "Auto uses a separate UPS sensor when available. The last mode excludes ALL non-backup loads from forecasts and night charging. Do not use it with permanent loads on that branch.",
    },
    "ct_power_pairs": {
        "type": "str", "label": "Фазы CT (необязательно)", "label_en": "CT phases (optional)",
        "hint": "Активная мощность в Вт. По каждой фазе внешний и внутренний датчики через пробел, пары через запятую. Например sensor.ext1 sensor.int1, sensor.ext2 sensor.int2. Без отдельного UPS укажите общую нагрузку в обоих полях.",
        "hint_en": "Active power in W. External then internal per phase, e.g. sensor.ext1 sensor.int1, sensor.ext2 sensor.int2. Without a dedicated UPS sensor use the total load sensor in both fields.",
    },
    "deferrable_loads": {
        "type": "loads",
        "label": "Приборы с гибким временем работы", "label_en": "Appliances with flexible run times",
        "hint": "Укажите фактическую мощность и максимум часов в сутки. Пустое окно — весь день. Рекомендация и наблюдение не запускают приборы. Оба режима «Авто» управляют switch или climate (heat/off) независимо от записи в инвертор. По плану — только в рекомендованном солнечном окне. При отключении автоматики ранее запущенный прибор будет остановлен.",
        "hint_en": "Enter rated power and maximum hours per day. Blank window allows all day. Advice and Observe never start appliances. Both Auto modes control switch or climate (heat/off) independently of inverter writes. Plan requires a recommended sunny slot. Disabling automation stops a device it started.",
    },
    "battery_layout": {
        "type": "select", "choices": ["shared", "separate"],
        "choice_labels": {"shared": "Общая батарея", "separate": "Своя АКБ у каждого инвертора"},
        "choice_labels_en": {"shared": "Shared battery", "separate": "One battery per inverter"},
        "label": "Подключение АКБ", "label_en": "Battery wiring",
        "hint": "Одна нагрузка и одинаковые цели заряда. Для отдельных АКБ укажите ёмкость и датчик SOC каждой. Лимиты мощности задаются на всю систему.",
        "hint_en": "One load and common targets. For separate batteries set each capacity and SOC sensor. Power limits apply to the whole system.",
    },
    "inverter_topology": {
        "type": "select", "choices": ["single", "parallel", "independent"],
        "choice_labels": {
            "single": "Один инвертор",
            "parallel": "Параллельно через мастер",
            "independent": "Запись в каждый инвертор",
        },
        "choice_labels_en": {
            "single": "One inverter",
            "parallel": "Parallel via primary",
            "independent": "Write to each inverter",
        },
        "label": "Схема инверторов", "label_en": "Inverter topology",
        "hint": "Один инвертор — как раньше. Параллельно — аддон пишет только в мастер, остальные следуют за ним. Независимо — аддон пишет в каждый, для этого у каждого нужны шаблоны зон. Цели заряда одинаковые.",
        "hint_en": "One inverter works as before. Parallel: the add-on writes to the master only and the others follow it. Independent: the add-on writes to each one, which needs zone templates on every inverter. Charge targets are the same.",
    },
    "extra_inverters": {
        "type": "inverters",
        "label": "Дополнительные инверторы", "label_en": "Extra inverters",
        "hint": "Инверторы помимо основного. Для каждого задайте название и датчики; мощности и счётчики суммируются, статус сети и температура берутся с основного. Для отдельных АКБ укажите SOC и ёмкость каждой.",
        "hint_en": "Inverters besides the main one. Set a name and sensors for each; powers and counters are summed, grid status and temperature come from the main one. Set SOC and capacity for each separate pack.",
    },
    "extra_pv_arrays": {
        "type": "arrays",
        "label": "Дополнительные поля панелей", "label_en": "Extra PV arrays",
        "hint": "Поля панелей помимо основного: название, мощность (кВтп), наклон и азимут (180 = юг, 90 = восток, 270 = запад).",
        "hint_en": "PV arrays besides the main one: name, power (kWp), tilt and azimuth (180 = south, 90 = east, 270 = west).",
    },
    "open_meteo_model": {
        "type": "select", "choices": ["auto", "ecmwf", "icon", "gfs"],
        "label": "Погодная модель Open-Meteo", "label_en": "Open-Meteo weather model",
        "hint": "Auto — прогноз Open-Meteo; рядом считаются ECMWF, ICON и GFS, и они подмешиваются в план, только когда смесь на измеренных часах точнее. ECMWF — IFS HRES; ICON и GFS — Seamless. При смене модели прогнозы и обучение хранятся отдельно. Первый расчёт может занять дольше из-за обучения.",
        "hint_en": "Auto uses the Open-Meteo forecast; ECMWF, ICON and GFS are computed next to it and blended into the plan only once the blend is more accurate on measured hours. ECMWF uses IFS HRES; ICON and GFS use Seamless. Each selection has separate forecasts and training. The first run may take longer to train.",
    },
    "solcast_api_key": {
        "type": "secret",
        "label": "Ключ API Solcast (необязательно)", "label_en": "Solcast API key (optional)",
        "hint": "Необязательно. Ключ с solcast.com (бесплатный тариф Hobbyist). Прогноз Solcast записывается рядом с нашим и смешивается с ним в плане, только когда смесь на измеренных часах точнее нашего прогноза; без ключа всё работает как раньше. Сохранённый ключ сюда не возвращается; новый заменяет старый, удалить — в настройках аддона Home Assistant.",
        "hint_en": "Optional. A key from solcast.com (free Hobbyist plan). The Solcast forecast is logged next to ours and blended into the plan only once the blend is more accurate than our forecast on measured hours; without a key everything works as before. A saved key is never shown again; a new one replaces it, remove it in the Home Assistant add-on settings.",
    },
    "solcast_rooftop_id": {
        "type": "str",
        "label": "ID крыш Solcast", "label_en": "Solcast rooftop IDs",
        "hint": "ID «крыши» (rooftop site) с solcast.com, например ab12-cd34-ef56-7890; несколько — через запятую, их прогнозы складываются. Координаты, мощность и ориентацию вы задаёте на solcast.com — туда они и уходят.",
        "hint_en": "The rooftop site ID from solcast.com, e.g. ab12-cd34-ef56-7890; several separated by commas, their forecasts are added up. Location, power and orientation are set on solcast.com, and that is where they go.",
    },
    "solcast_daily_calls": {
        "type": "int", "min": 1, "max": 50,
        "label": "Запросов к Solcast в день", "label_en": "Solcast calls per day",
        "hint": "Каждая крыша — один запрос; запросы распределяются по суткам. Бесплатный тариф — около 10 в день на ключ, общий с другими программами (например, интеграцией Solcast в Home Assistant): оставьте им запас.",
        "hint_en": "Each rooftop is one call; calls are spread over the day. The free plan allows about 10 a day per key, shared with other software (such as the Home Assistant Solcast integration): leave them room.",
    },
    # --- Site -------------------------------------------------------------
    "latitude": {
        "type": "float", "min": -90, "max": 90, "step": 0.00001,
        "label": "Широта",
        "label_en": "Latitude",
        "hint": "Широта объекта в градусах. Нужна для расчёта высоты солнца и погоды. Пустое поле — берётся расположение дома из настроек Home Assistant.",
        "hint_en": "Site latitude in degrees. Used for solar geometry and weather. Left empty, the home location from the Home Assistant settings is used.",
    },
    "longitude": {
        "type": "float", "min": -180, "max": 180, "step": 0.00001,
        "label": "Долгота",
        "label_en": "Longitude",
        "hint": "Долгота объекта в градусах. Пустое поле — берётся расположение дома из настроек Home Assistant.",
        "hint_en": "Site longitude in degrees. Left empty, the home location from the Home Assistant settings is used.",
    },
    "time_zone": {
        "type": "str",
        "label": "Часовой пояс",
        "label_en": "Time zone",
        "hint": "Имя из базы IANA, например Europe/Berlin. Все окна и зоны считаются по местному времени. Пустое поле — берётся часовой пояс из настроек Home Assistant.",
        "hint_en": "IANA name, e.g. Europe/Berlin. All windows and zones use local time. Left empty, the time zone from the Home Assistant settings is used.",
    },
    "history_backfill_days": {
        "type": "int", "min": 0, "max": 60, "unit": "дн.",
        "label": "Глубина загрузки истории",
        "label_en": "History backfill depth",
        "hint": "Сколько дней прошлого забирать из истории HA по кнопке «Загрузить историю» (0–60). Реальная глубина ограничена сроком хранения рекордера HA (обычно 10 дней). Данные сразу идут в обучение моделей.",
        "hint_en": "How many past days to pull from Home Assistant history via the 'Backfill history' button (0–60). Actual depth is limited by the HA recorder retention (usually 10 days). This data feeds the model training immediately.",
    },
    "history_statistics_days": {
        "type": "int", "min": 0, "max": 730, "unit": "дн.",
        "label": "Глубина долгосрочной статистики",
        "label_en": "Long-term statistics depth",
        "hint": "Сколько дней почасовой статистики HA подтянуть сверх подробной истории recorder (0–730, по умолчанию 365). С ней модели сразу учатся на сезонах вашего дома. 0 = не использовать.",
        "hint_en": "How many days of HA hourly statistics to pull beyond the detailed recorder history (0–730, default 365). With it the models learn your home's seasons at once. 0 = off.",
    },
    # --- Plant ------------------------------------------------------------
    "capacity_kwh": {
        "type": "float", "min": 1, "max": 200, "step": 0.5, "unit": "кВт·ч",
        "label": "Ёмкость батареи",
        "label_en": "Battery capacity",
        "hint": "Полная номинальная ёмкость АКБ, например 32. Кнопка «Автоматический поиск» предлагает значение из настроек инвертора — Battery Capacity (А·ч) × 51,2 В.",
        "hint_en": "Full nominal battery capacity, e.g. 32. Automatic search can suggest it from the inverter settings — Battery Capacity (Ah) × 51.2 V.",
    },
    "min_soc_pct": {
        "type": "float", "min": 0, "max": 50, "step": 1, "unit": "%",
        "label": "Минимальный SOC",
        "label_en": "Minimum SOC",
        "hint": "Абсолютное дно разряда (10 = не разряжать ниже 10%). Резерв отключений может держать пол выше — это лишь жёсткая нижняя граница.",
        "hint_en": "Absolute discharge floor (10 = never discharge below 10%). The outage reserve may hold the floor higher — this is only the hard lower bound.",
    },
    "max_soc_pct": {
        "type": "float", "min": 50, "max": 100, "step": 1, "unit": "%",
        "label": "Максимальный SOC",
        "label_en": "Maximum SOC",
        "hint": "До скольки процентов разрешено заряжать батарею (100 = полностью).",
        "hint_en": "How far the battery may be charged (100 = full).",
    },
    "charge_efficiency": {
        "type": "float", "min": 0.5, "max": 1, "step": 0.01,
        "label": "КПД заряда",
        "label_en": "Charge efficiency",
        "hint": "Доля энергии, доходящая до батареи при заряде (0.95 = 95%).",
        "hint_en": "Share of input energy stored in the battery (0.95 = 95%).",
    },
    "discharge_efficiency": {
        "type": "float", "min": 0.5, "max": 1, "step": 0.01,
        "label": "КПД разряда",
        "label_en": "Discharge efficiency",
        "hint": "Доля энергии, доходящая до нагрузки при разряде (0.95 = 95%).",
        "hint_en": "Share of battery energy reaching the loads (0.95 = 95%).",
    },
    "max_charge_kw": {
        "type": "float", "min": 0.5, "max": 50, "step": 0.5, "unit": "кВт",
        "label": "Макс. мощность заряда",
        "label_en": "Max charge power",
        "hint": "Ограничение инвертора на заряд АКБ, например 5. Кнопка «Автоматический поиск» предлагает значение из настроек инвертора — ток заряда АКБ из сети × напряжение, не больше номинала инвертора.",
        "hint_en": "Inverter charge limit for the battery, e.g. 5. Automatic search can suggest it from the inverter settings — battery grid charging current × voltage, capped by the inverter rating.",
    },
    "max_discharge_kw": {
        "type": "float", "min": 0.5, "max": 50, "step": 0.5, "unit": "кВт",
        "label": "Макс. мощность разряда",
        "label_en": "Max discharge power",
        "hint": "Ограничение инвертора на разряд АКБ, например 5. Кнопка «Автоматический поиск» предлагает значение из настроек инвертора — максимальный ток разряда АКБ × напряжение, не больше номинала инвертора.",
        "hint_en": "Inverter discharge limit for the battery, e.g. 5. Automatic search can suggest it from the inverter settings — battery max discharging current × voltage, capped by the inverter rating.",
    },
    "panel_kwp": {
        "type": "float", "min": 0.5, "max": 100, "step": 0.1, "unit": "кВтп",
        "label": "Мощность панелей",
        "label_en": "Panel capacity",
        "hint": "Суммарная паспортная мощность солнечных панелей. Используется для прогноза солнца, пока модель не переобучилась на ваших данных.",
        "hint_en": "Total nameplate power of the solar array. Used for the PV forecast until the model has retrained on your data.",
    },
    "panel_tilt_deg": {
        "type": "float", "min": 0, "max": 90, "step": 1, "unit": "°",
        "label": "Наклон панелей",
        "label_en": "Panel tilt",
        "hint": "0 = лежат горизонтально, 90 = вертикально.",
        "hint_en": "0 = flat, 90 = vertical.",
    },
    "panel_azimuth_deg": {
        "type": "float", "min": 0, "max": 360, "step": 1, "unit": "°",
        "label": "Азимут панелей",
        "label_en": "Panel azimuth",
        "hint": "Куда смотрят панели: 180 = строго на юг, 90 = восток, 270 = запад. 15° западнее юга = 195. Проверка по часу пика: при 180° пик в солнечный полдень, а он по местным часам часто не в 12:00; пик раньше полудня — панели восточнее юга. После изменения модель солнца переобучается на новой ориентации.",
        "hint_en": "Facing direction: 180 = due south, 90 = east, 270 = west. 15 degrees west of south = 195. Check against the hour of peak output: at 180 it peaks at solar noon, which on local clocks is often not 12:00; a peak before solar noon means the panels face east of south. A change retrains the PV model on the new orientation.",
    },
    "panel_tilt_schedule": {
        "type": "str", "label": "Сезонный наклон", "label_en": "Seasonal tilt",
        "hint": "Даты и углы на каждый год.", "hint_en": "Annual tilt change dates and angles.",
    },
    "panel_start": {
        "type": "str", "label": "Дата запуска", "label_en": "Commissioned",
        "hint": "Пусто — определить по MPPT.", "hint_en": "Leave blank to detect from MPPT.",
    },
    "pv_history": {
        "type": "history", "label": "История панелей", "label_en": "PV history",
        "hint": "Прежние параметры до даты изменения.", "hint_en": "Earlier settings up to the change date.",
    },
    "panel_mppt": {
        "type": "str",
        "label": "Мощность MPPT основного массива",
        "label_en": "Main array MPPT power",
        "hint": "Датчик мощности для расчёта выработки и карты затенения.",
        "hint_en": "Power sensor for array yield and shading analysis.",
    },
    "panel_name": {
        "type": "str",
        "label": "Название основного массива",
        "label_en": "Main array name",
        "hint": "Имя массива на схеме и в отчётах.",
        "hint_en": "Array name in the diagram and reports.",
    },
    "panel_inverter": {
        "type": "str",
        "label": "Инвертор основного поля панелей",
        "label_en": "Inverter of the main PV array",
        "hint": "К какому инвертору подключено основное поле панелей. Показывается при двух и более инверторах; у дополнительных полей инвертор выбирается в их строке.",
        "hint_en": "Which inverter the main PV array is wired to. Shown with two or more inverters; an extra array picks its inverter in its own row.",
    },
    # --- Plan ---------------------------------------------------------------
    "run_time": {
        "type": "time",
        "label": "Время ежедневного расчёта",
        "label_en": "Daily run time",
        "hint": "ЧЧ:ММ по местному времени. Полный расчёт и уведомление выполняются раз в день в этот момент.",
        "hint_en": "HH:MM local. The full plan and notification are produced once a day at this time.",
    },
    "replan_minutes": {
        "type": "int", "min": 15, "max": 600, "unit": "мин",
        "label": "Пересчёт плана",
        "label_en": "Replan interval",
        "hint": "Как часто пересчитывать план между ежедневными расчётами (15–600, по умолчанию 120 — раз в два часа). Каждый пересчёт пишет в инвертор только зоны, которые начнутся до следующего пересчёта, и только изменения от шага SOC (понижение — от двух шагов). Частый пересчёт держит цели зон на реальном SOC и свежем прогнозе.",
        "hint_en": "How often to replan between the daily runs (15–600, default 120 — every two hours). Each replan writes only the zones that start before the next one, and only changes of one SOC step or more (two steps down). Frequent replans keep the zone targets on the measured SOC and a fresh forecast.",
    },
    "apply_mode": {
        "type": "bool",
        "label": "Применять план к инвертору",
        "label_en": "Apply plan to inverter",
        "hint": "ВЫКЛ (рекомендуется на первые 1–2 недели): только советы, в инвертор ничего не пишется. ВКЛ: после расчёта аддон записывает целевые SOC в зоны TOU инвертора (и флаги заряда из сети, если задан их шаблон). Сущность текущего порога SOC только читается. Записываются только изменения от 5 п.п.",
        "hint_en": "OFF (recommended for the first 1–2 weeks): advisory only, nothing is written. ON: after each run the add-on writes target SOCs to the inverter's TOU zones (and the grid-charge flags when their template is set). The current SOC floor entity is only read. Only changes of 5 pp or more are written.",
    },
    "reduce_inverter_writes": {
        "type": "bool",
        "label": "Экономить записи в память инвертора",
        "label_en": "Reduce inverter writes",
        "hint": "По умолчанию выключено. При включении аддон откладывает повышение порогов SOC при большом запасе заряда и для будущих зон. Это касается и резерва на отключение. Если нагрузка превысит прогноз или пересчёт не состоится, заряд может упасть ниже резерва.",
        "hint_en": "Off by default. When enabled, the add-on delays raising SOC limits when charge is ample and for future zones. This includes the outage reserve. If demand exceeds the forecast or a replan is missed, the battery may drop below the reserve.",
    },
    "notifications": {
        "type": "bool",
        "label": "Уведомления",
        "label_en": "Notifications",
        "hint": "Показывать итог расчёта уведомлением в Home Assistant. Уведомления об ошибках (погода, сбой расчёта или обучения, битые сущности) приходят всегда и снимаются сами.",
        "hint_en": "Show the plan summary as a Home Assistant notification. Error alerts (weather, failed run or retrain, broken entities) are always sent and clear themselves on recovery.",
    },
    "publish_sensors": {
        "type": "bool",
        "label": "Публиковать сенсоры",
        "label_en": "Publish sensors",
        "hint": "Создавать в HA сенсоры sensor.emhass_shadow_*: рекомендуемый пол SOC, автономия в часах, старт переносимых нагрузок, статистика отключений — для ваших автоматизаций. Это не запись в инвертор.",
        "hint_en": "Create sensor.emhass_shadow_* in Home Assistant: recommended SOC floor, battery autonomy in hours, flexible-load start times and outage statistics — for your automations. This is not an inverter write.",
    },
    "optimizer_enabled": {
        "type": "bool",
        "label": "MILP-оптимизатор",
        "label_en": "MILP optimizer",
        "hint": "Суточный оптимальный план заряда/разряда с тарифами и целевыми SOC зон TOU. Выключен = действует только эвристика пола SOC.",
        "hint_en": "Optimal day-ahead charge/discharge plan with tariffs and per-zone TOU SOC targets. Off = only the SOC floor heuristic runs.",
    },
    "day_zone_strategy": {
        "type": "select", "choices": ["ladder", "flat"],
        "label": "Стратегия дневных зон",
        "label_en": "Daytime zone strategy",
        "hint": "flat (по умолчанию): все дорогие зоны — один пол, минимальный SOC или резерв во время серии отключений; батарея тратится днём до этого пола. Ночная зона — цель заряда. ladder (лестница): пол каждой зоны следует почасовому плану — только для тарифа с пиком внутри дня.",
        "hint_en": "flat (default): every zone outside the cheap hours gets one floor — min SOC, or the outage reserve while an outage series is live; the battery is spent down to that floor during the day. The night zone keeps the charge target. ladder: each zone's floor follows the plan's hourly trajectory — only for a tariff with a peak inside the day.",
    },
    "priority_mode": {
        "type": "select", "choices": ["resilience", "balanced", "economy"],
        "label": "Приоритет",
        "label_en": "Priority",
        "hint": "Надёжность — P10 и резерв под 95% отключений серии с запасом 1–2 ч. Баланс — P50 и резерв под 90%, при сочетании рисков — P10. Экономия — P90 и резерв под 80%, при риске — P50. Учитываются серия отключений, заряд около резерва и расхождение прогнозов. Ночной сценарий применяется при включённом тарифе. Нагрузка всегда P50.",
        "hint_en": "Resilience uses P10 and reserves for 95% of outages plus 1–2 h. Balanced uses P50 and 90%, moving to P10 for combined risks. Economy uses P90 and 80%, moving to P50 for any risk. Risks include an outage series, low charge and uncertain forecasts. Night scenarios require a tariff. Load stays at P50.",
    },
    # --- Tariff -------------------------------------------------------------
    "tariff_enabled": {
        "type": "bool",
        "label": "Ночной дешёвый тариф",
        "label_en": "Cheap night tariff",
        "hint": "Включите, если электричество дешевле в заданные часы — оптимизатор будет заряжать АКБ из сети в дешёвое окно и разряжать в дорогое.",
        "hint_en": "Enable if electricity is cheaper during set hours — the optimizer will charge from the grid in cheap windows and discharge in expensive ones.",
    },
    "tariff_normal_price": {
        "type": "float", "min": 0, "max": 1000, "step": 0.01,
        "label": "Обычная цена",
        "label_en": "Normal price",
        "hint": "Цена кВт·ч вне дешёвых окон, в вашей валюте. Важно соотношение с дешёвой ценой, а не абсолютное значение.",
        "hint_en": "Price per kWh outside cheap windows, in your currency. Relative values are fine — the ratio to the cheap price is what matters.",
    },
    "tariff_cheap_price": {
        "type": "float", "min": 0, "max": 1000, "step": 0.01,
        "label": "Дешёвая цена",
        "label_en": "Cheap price",
        "hint": "Цена кВт·ч внутри дешёвых окон.",
        "hint_en": "Price per kWh inside cheap windows.",
    },
    "tariff_cheap_windows": {
        "type": "str",
        "label": "Окна дешёвого тарифа",
        "label_en": "Cheap tariff windows",
        "hint": "Местное время, ЧЧ:ММ-ЧЧ:ММ; несколько окон через запятую. Окно может переходить через полночь: 23:00-07:00, 13:00-15:00.",
        "hint_en": "Local time, HH:MM-HH:MM; several windows comma-separated. A window may wrap midnight, e.g. 23:00-07:00, 13:00-15:00.",
    },
    # --- Reserve ------------------------------------------------------------
    "reserve_cold_start_hours": {
        "type": "float", "min": 0, "max": 20, "step": 0.5, "unit": "ч",
        "label": "Минимальная автономия",
        "label_en": "Minimum autonomy",
        "hint": "Постоянный запас в часах работы критической нагрузки, который держится даже без отключений (0–20). 0 = в спокойный период держать только минимальный SOC и не защищаться от фантомных отключений.",
        "hint_en": "Standing reserve in hours of critical load, kept even with no outages (0–20). 0 = in quiet periods keep only the minimum SOC, no protection against phantom outages.",
    },
    "reserve_pv_aware": {
        "type": "bool",
        "label": "Резерв с учётом солнца",
        "label_en": "PV-aware reserve",
        "hint": "ВКЛ: в часы, когда пессимистичный прогноз солнца перекрывает критическую нагрузку, резерв на эти часы снижается (ночной не меняется). ВЫКЛ: резерв одинаковый круглые сутки.",
        "hint_en": "ON: during hours where the pessimistic solar forecast covers the critical load, the reserve for those hours is reduced (the night reserve is unchanged). OFF: the reserve is flat around the clock.",
    },
    "outage_memory_days": {
        "type": "int", "min": 3, "max": 60, "unit": "дн.",
        "label": "Память серии отключений",
        "label_en": "Outage series memory",
        "hint": "Отключения идут сериями. Пока последнее отключение было не больше этого числа дней назад, серия считается идущей и резерв держится по её реальной длительности. Дольше тишины — серия закончилась (3–60, по умолчанию 14).",
        "hint_en": "Outages come in series. While the last outage is at most this many days old the series is live and the reserve follows its real durations. Longer quiet means the series is over (3–60, default 14).",
    },
    "autonomy_after_hours": {
        "type": "int", "min": 6, "max": 168, "unit": "ч",
        "label": "Без сети дольше — это автономная работа",
        "label_en": "Off the grid longer — living off-grid",
        "hint": "Если сети нет дольше этого числа часов, аддон считает это работой без сети по выбору (например, выключен рубильник весной и летом), а не аварией: такое отключение не попадает в статистику отключений и не раздувает резерв после возврата сети (6–168, по умолчанию 24). Поднимите, если настоящие отключения у вас бывают длиннее.",
        "hint_en": "Without the grid for longer than this many hours, the add-on treats it as living off-grid by choice (e.g. a breaker switched off in spring and summer), not as a grid fault: it stays out of the outage statistics and does not inflate the reserve once the grid is back (6–168, default 24). Raise it if your real outages last longer.",
    },
    "autotune": {
        "type": "bool",
        "label": "Автонастройка по данным",
        "label_en": "Autotune from data",
        "hint": "Применять то, что аддон выучил сам: реальную ёмкость и КПД батареи, ориентацию панелей, профиль критической нагрузки и подобранные на вашей истории настройки. ВЫКЛ = выученное показывается только как совет.",
        "hint_en": "Apply what the add-on learned by itself: real battery capacity and efficiency, panel orientation, hourly critical-load profile and plan settings tuned on your history. OFF = learned values are shown as advice only.",
    },
    # --- TOU ----------------------------------------------------------------
    "tou_zones": {
        "type": "int", "min": 1, "max": 12,
        "label": "Число зон TOU",
        "label_en": "TOU zones",
        "hint": "Сколько программ (зон) времени использования у инвертора. У Deye — 6. Шаблоны сущностей подставляют номер зоны вместо {n}. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "How many time-of-use programs (zones) the inverter has. Deye has 6. The entity templates substitute the zone number for {n}. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "tou_soc_step_pct": {
        "type": "int", "min": 1, "max": 10, "unit": "%",
        "label": "Шаг SOC зон",
        "label_en": "Zone SOC step",
        "hint": "С каким шагом инвертор принимает SOC зоны (у Deye — 5). Цели всегда округляются вверх до этого шага, чтобы не срезать резерв.",
        "hint_en": "The SOC granularity the inverter accepts for a zone (Deye: 5). Targets are always rounded up to this step so the reserve is never shaved.",
    },
    "tou_soc_entity_template": {
        "type": "str",
        "label": "Шаблон сущностей SOC зон",
        "label_en": "TOU zone SOC entity template",
        "hint": "Шаблон с {n} вместо номера зоны. number.inverter_program_{n}_soc разворачивается в number.inverter_program_1_soc … 6_soc. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Template with {n} for the zone number. number.inverter_program_{n}_soc expands to number.inverter_program_1_soc … 6_soc. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "tou_time_entity_template": {
        "type": "str",
        "label": "Шаблон сущностей времени зон",
        "label_en": "TOU zone time entity template",
        "hint": "Шаблон с {n} вместо номера зоны. time.inverter_program_{n}_time разворачивается в time.inverter_program_1_time … 6_time. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Template with {n} for the zone number. time.inverter_program_{n}_time expands to time.inverter_program_1_time … 6_time. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "tou_grid_charge_entity_template": {
        "type": "str",
        "label": "Шаблон флага «заряд из сети»",
        "label_en": "Zone grid-charge flag template",
        "hint": "Сущность switch или input_boolean, включающая заряд из сети в зоне, с {n} вместо номера. Задано + применение плана = аддон разрешает заряд из сети только там, где он нужен. Пустое поле или none = флаги не трогать; «Автоматический поиск» может предложить сущность.",
        "hint_en": "switch or input_boolean entity that enables grid charging in a zone, with {n} for the zone number. Set + apply mode on = the add-on allows grid charging only where it is needed. Automatic search can suggest it. Empty or none leaves the flags alone.",
    },
    "tou_grid_charge_on_option": {
        "type": "str",
        "label": "Вариант select «заряд из сети вкл»",
        "label_en": "Select option for grid charge on",
        "hint": "Только для select-флагов. Пусто = аддон сам выберет вариант со словом Grid (или Grid & Gen, если в зоне включён генератор). Укажите точное название, если варианты называются иначе.",
        "hint_en": "Only for select flags. Empty = the add-on picks the option containing Grid (or Grid & Gen when the zone already charges from a generator). Set the exact name if your options are named differently.",
    },
    "tou_grid_charge_off_option": {
        "type": "str",
        "label": "Вариант select «заряд из сети выкл»",
        "label_en": "Select option for grid charge off",
        "hint": "Только для select-флагов. Пусто = аддон сам выберет Disabled / Off (или Gen, если в зоне включён генератор).",
        "hint_en": "Only for select flags. Empty = the add-on picks Disabled / Off (or Gen when the zone charges from a generator).",
    },
    # --- Models ---------------------------------------------------------------
    "retrain_enabled": {
        "type": "bool",
        "label": "Автоматическое переобучение",
        "label_en": "Automatic retraining",
        "hint": "Модели прогноза дообучаются на данных объекта с заданным интервалом. Кнопка переобучения в панели работает независимо от этого переключателя.",
        "hint_en": "Forecast models retrain on site data at the configured interval. The panel retrain button works regardless.",
    },
    "retrain_interval_days": {
        "type": "int", "min": 1, "max": 30, "unit": "дн.",
        "label": "Интервал переобучения",
        "label_en": "Retrain interval",
        "hint": "Как часто модели переобучаются автоматически (1–30).",
        "hint_en": "How often models retrain automatically (1–30).",
    },
    "load_holidays": {
        "type": "str",
        "label": "Праздничные дни",
        "label_en": "Holidays",
        "hint": "Ежегодные даты с потреблением как в выходной, через запятую в формате ММ-ДД: 01-01,01-07,03-08. Учитываются со следующего переобучения. Пусто = без праздников.",
        "hint_en": "Recurring dates with weekend-like consumption, comma-separated MM-DD: 01-01,01-07,03-08. Used from the next retrain. Empty = no holidays.",
    },
    "calibration_charge_enabled": {
        "type": "bool",
        "label": "Калибровочный заряд BMS",
        "label_en": "BMS calibration charge",
        "hint": "BMS уточняет SOC только при полном заряде; без него ошибка растёт. Если батарея не была на 100% дольше интервала, аддон зарядит её до 100% в ближайшее ночное окно. Полный заряд от солнца сбрасывает отсчёт.",
        "hint_en": "A BMS re-anchors SOC only at a full charge; without one the error grows. When the battery has not been at 100% for longer than the interval, the add-on charges it to 100% in the next night window. A full charge from the sun resets the count.",
    },
    "calibration_interval_days": {
        "type": "int", "min": 3, "max": 60, "unit": "дн.",
        "label": "Интервал калибровки",
        "label_en": "Calibration interval",
        "hint": "Через сколько дней без полного заряда устраивать калибровочный заряд до 100% (3–60, по умолчанию 14).",
        "hint_en": "Days without a full charge before a calibration charge to 100% (3–60, default 14).",
    },
    # --- Entity bindings (edited in the entities card, hints reused there) ---
    "floor_input_entity": {
        "type": "str", "entity": True,
        "label": "Сущность текущего порога SOC",
        "label_en": "Current floor SOC entity",
        "hint": "input_number или number, где хранится нижний порог SOC инвертора в процентах: input_number.deye_soc_backup или number.inverter_battery_low_soc. Только чтение: аддон показывает значение рядом с рекомендацией и никогда его не меняет.",
        "hint_en": "input_number or number holding the inverter's lower SOC threshold in percent: input_number.deye_soc_backup or number.inverter_battery_low_soc. Read only: the add-on shows it next to the recommendation and never changes it.",
    },
    "entity_load_power": {
        "type": "str", "entity": True,
        "label": "Мощность нагрузки",
        "label_en": "Load power",
        "hint": "Мощность всех потребителей дома, ватты. Пример: sensor.inverter_load_power. Основной ряд для прогноза нагрузки. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Total house consumption power, watts. Example: sensor.inverter_load_power. The main series for the load forecast. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_critical_load_power": {
        "type": "str", "entity": True,
        "label": "Критическая нагрузка",
        "label_en": "Critical load",
        "hint": "Мощность резервируемых (UPS) потребителей, ватты. По ней считается резерв на случай отключения сети. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Backup/UPS loads power, watts. Drives the outage reserve sizing. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_pv_counter": {
        "type": "str", "entity": True,
        "label": "Счётчик выработки панелей",
        "label_en": "PV production meter",
        "hint": "Total Production или Today Production этого инвертора, кВт·ч или Вт·ч. Для сверки выработки массивов. Не указывайте экспорт в сеть.",
        "hint_en": "This inverter’s Total Production or Today Production in kWh or Wh. Used to check array yields. Do not use grid export.",
    },
    "entity_pv_power": {
        "type": "str", "entity": True,
        "label": "Мощность солнца",
        "label_en": "PV power",
        "hint": "Мощность солнечных панелей, ватты. Ряд для обучения модели солнечной генерации. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Solar array power, watts. Training series for the solar forecast model. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_battery_power": {
        "type": "str", "entity": True,
        "label": "Мощность батареи",
        "label_en": "Battery power",
        "hint": "Мощность заряда/разряда АКБ, ватты; знак по конвенции вашей интеграции (у Deye: минус = заряд). Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Battery charge/discharge power, watts; sign follows your integration's convention (Deye: negative = charging). Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_grid_power": {
        "type": "str", "entity": True,
        "label": "Мощность сети",
        "label_en": "Grid power",
        "hint": "Обмен с сетью, ватты; плюс = потребление из сети. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Grid exchange, watts; positive = importing. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_battery_soc": {
        "type": "str", "entity": True,
        "label": "Заряд батареи",
        "label_en": "Battery SOC",
        "hint": "Текущий уровень заряда АКБ, проценты (0–100). Пример: sensor.inverter_battery. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Current battery state of charge, percent (0–100). Example: sensor.inverter_battery. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_outdoor_temperature": {
        "type": "str", "entity": True,
        "label": "Уличная температура",
        "label_en": "Outdoor temperature",
        "hint": "Любой уличный датчик в °C или просто число (20 = 20 °C). Улучшает прогноз нагрузки. Пусто = температура из Open-Meteo.",
        "hint_en": "Any outdoor sensor in °C or a plain number (20 = 20 °C). Improves the load forecast. Empty = Open-Meteo temperature.",
    },
    "entity_grid_status": {
        "type": "str", "entity": True,
        "label": "Статус сети",
        "label_en": "Grid status",
        "hint": "binary_sensor наличия сети: on = сеть есть, off = отключение. По нему ведётся журнал отключений. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "binary_sensor for grid availability: on = grid up, off = outage. Feeds the outage log. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_grid_voltage": {
        "type": "str", "entity": True,
        "label": "Напряжение сети",
        "label_en": "Grid voltage",
        "hint": "Необязательно. Напряжение любой фазы в вольтах — помогает распознать отключение в часах, где у binary_sensor нет истории. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Optional. Any phase voltage in volts — helps detect outages in hours where the binary_sensor has no history. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_export_counter": {
        "type": "str", "entity": True,
        "label": "Счётчик отдачи в сеть",
        "label_en": "Grid export counter",
        "hint": "Суммарная отданная в сеть энергия, кВт·ч (нарастающий счётчик). Если счётчика нет, оставьте поле пустым. Поиск — только по кнопке «Автоматический поиск». Пустое поле не назначает сущность; none — отключить.",
        "hint_en": "Total energy exported to the grid, kWh (cumulative counter). If no counter is available, leave the field empty. Use Automatic search or configure manually. An empty field assigns no entity; none disables it.",
    },
    "entity_battery_soh": {
        "type": "str", "entity": True,
        "label": "Износ батареи (SoH)",
        "label_en": "Battery SoH",
        "hint": "Датчик состояния батареи в процентах или просто число (99 = 99%). Учитывается в резерве и оптимизаторе. Пусто = батарея новая (100%); датчик можно найти кнопкой поиска; none = не учитывать.",
        "hint_en": "Battery state-of-health sensor in percent or a plain number (99 = 99%). Used for reserve sizing and the optimizer. Empty assumes a new battery (100%); Automatic search can suggest a sensor; none ignores it.",
    },
}

# Editable settings; sensor bindings have their own grouped status editor.
OPTION_GROUPS = [
    {"title": "Погода и прогнозы", "title_en": "Weather and forecasts", "keys": [
        "open_meteo_model", "solcast_api_key", "solcast_rooftop_id", "solcast_daily_calls",
    ]},
    {"title": "Объект", "title_en": "Site", "keys": [
        "latitude", "longitude", "time_zone",
    ]},
    {"title": "Солнечные панели", "title_en": "Solar panels", "keys": [
        "panel_kwp", "panel_tilt_deg", "panel_tilt_schedule", "panel_azimuth_deg", "panel_name", "panel_inverter", "panel_mppt", "panel_start", "pv_history",
    ]},
    # The extra inverters themselves are added, edited and removed in the
    # entities card, each in its own block.
    {"title": "Инверторы и панели", "title_en": "Inverters and panels", "keys": [
        "inverter_topology", "battery_layout", "extra_pv_arrays",
    ]},
    {"title": "Батарея", "title_en": "Battery", "keys": [
        "capacity_kwh", "min_soc_pct", "max_soc_pct",
        "charge_efficiency", "discharge_efficiency",
        "max_charge_kw", "max_discharge_kw",
        "calibration_charge_enabled", "calibration_interval_days",
    ]},
    {"title": "Управление инвертором", "title_en": "Inverter control", "keys": [
        "apply_mode", "reduce_inverter_writes",
        "tou_zones", "tou_soc_step_pct",
        "tou_soc_entity_template", "tou_time_entity_template",
        "tou_grid_charge_entity_template",
        "tou_grid_charge_on_option", "tou_grid_charge_off_option",
    ]},
    {"title": "Тариф и планирование", "title_en": "Tariff and planning", "keys": [
        "optimizer_enabled", "day_zone_strategy",
        "tariff_enabled", "tariff_normal_price", "tariff_cheap_price", "tariff_cheap_windows",
    ]},
    {"title": "Резерв и приоритет", "title_en": "Reserve and priority", "keys": [
        "priority_mode",
        "reserve_cold_start_hours", "reserve_pv_aware", "outage_memory_days", "autonomy_after_hours",
    ]},
    {"title": "Переносимые нагрузки", "title_en": "Flexible loads", "keys": [
        "backup_layout", "ct_power_pairs", "deferrable_loads",
    ]},
    {"title": "Обучение и история", "title_en": "Learning and history", "keys": [
        "autotune",
        "retrain_enabled", "retrain_interval_days", "load_holidays",
        "history_backfill_days", "history_statistics_days",
    ]},
    {"title": "Приложение", "title_en": "Application", "keys": [
        "run_time", "replan_minutes", "notifications", "publish_sensors",
    ]},
]

ENTITY_GROUPS = [
    {"title": "Дом и солнечная генерация", "title_en": "House and solar generation", "keys": [
        "entity_load_power", "entity_critical_load_power", "entity_pv_power", "entity_pv_counter", "entity_outdoor_temperature",
    ]},
    {"title": "Батарея", "title_en": "Battery", "keys": [
        "entity_battery_soc", "entity_battery_power", "entity_battery_soh",
    ]},
    {"title": "Электросеть", "title_en": "Grid", "keys": [
        "entity_grid_status", "entity_grid_power", "entity_grid_voltage", "entity_export_counter",
    ]},
    {"title": "Управление инвертором", "title_en": "Inverter control", "keys": [
        "floor_input_entity", "tou_soc_entity_template", "tou_time_entity_template", "tou_grid_charge_entity_template",
    ]},
]


def entity_group(key: str) -> dict:
    for order, group in enumerate(ENTITY_GROUPS):
        if key in group["keys"]:
            return {"group": group["title"], "group_en": group["title_en"], "group_order": order}
    return {"group": "Другие сущности", "group_en": "Other entities", "group_order": len(ENTITY_GROUPS)}

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def coerce_option(key: str, value, lang: str = "ru"):
    """Validate and coerce one panel edit to the option's schema type.

    Returns the coerced value; raises ValueError with a readable message in
    the panel's language when the value cannot be accepted. Unknown keys
    raise KeyError.
    """
    meta = OPTION_META[key]
    kind = meta["type"]
    label = meta.get("label_en" if lang == "en" else "label", key)
    if kind == "loads":
        return settings_lists.deferrable_loads(value, lang)
    if kind == "inverters":
        return settings_lists.extra_inverters(value, lang)
    if key == "panel_tilt_schedule":
        return settings_lists.tilt_schedule(value, lang)
    if key == "panel_start":
        return settings_lists.pv_date(value, lang)
    if key == "pv_history":
        return settings_lists.pv_history(value, lang)
    if key == "panel_mppt":
        return settings_lists.mppt_sensor(value, lang)
    if key == "panel_name" and (not isinstance(value, str) or not value.strip()):
        raise ValueError(f"{label}: " + ("name is required" if lang == "en" else "нужно название"))
    if kind == "arrays":
        return settings_lists.extra_pv_arrays(value, lang)
    if kind == "bool":
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("true", "1", "on", "yes"):
            return True
        if text in ("false", "0", "off", "no"):
            return False
        raise ValueError(f"{label}: " + ("expected on/off" if lang == "en" else "ожидается да/нет"))
    if kind in ("float", "int"):
        try:
            number = float(str(value).strip().replace(",", "."))
        except (TypeError, ValueError):
            if lang == "en":
                raise ValueError(f"{label}: «{value}» is not a number") from None
            raise ValueError(f"{label}: «{value}» — не число") from None
        if not math.isfinite(number):
            if lang == "en":
                raise ValueError(f"{label}: «{value}» is not a finite number")
            raise ValueError(f"{label}: «{value}» — нужно обычное число")
        if kind == "int":
            if not number.is_integer():
                if lang == "en":
                    raise ValueError(f"{label}: «{value}» — a whole number is required")
                raise ValueError(f"{label}: «{value}» — нужно целое число")
            number = int(number)
        lo, hi = meta.get("min"), meta.get("max")
        if lo is not None and number < lo or hi is not None and number > hi:
            if lang == "en":
                raise ValueError(f"{label}: {number} is outside {lo}–{hi}")
            raise ValueError(f"{label}: {number} вне диапазона {lo}–{hi}")
        return number
    if kind == "select":
        text = str(value).strip()
        if text not in meta["choices"]:
            if lang == "en":
                raise ValueError(
                    f"{label}: «{text}» — allowed values: {', '.join(meta['choices'])}"
                )
            raise ValueError(
                f"{label}: «{text}» — допустимы только {', '.join(meta['choices'])}"
            )
        return text
    if kind == "time":
        text = str(value).strip()
        if not _TIME_RE.match(text):
            if lang == "en":
                raise ValueError(f"{label}: «{text}» — HH:MM required")
            raise ValueError(f"{label}: «{text}» — нужен формат ЧЧ:ММ")
        return text
    text = str(value).strip()
    if key == "ct_power_pairs":
        settings_lists.ct_pairs(text, lang)
    if kind == "secret":
        return text  # never echoed in an error
    check = _TEXT_CHECKS.get(key)
    return check(text, label, lang) if check and text else text


def _fail(label: str, text: str, ru: str, en: str, lang: str):
    raise ValueError(f"{label}: «{text}» — " + (en if lang == "en" else ru))


_WINDOW_RE = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")
_ENTITY_RE = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z0-9_]+$")


def _time_zone(text: str, label: str, lang: str) -> str:
    try:
        ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError):
        _fail(label, text, "неизвестный часовой пояс, пример: Europe/Berlin",
              "unknown time zone, e.g. Europe/Berlin", lang)
    return text


def _cheap_windows(text: str, label: str, lang: str) -> str:
    """HH:MM-HH:MM windows, comma-separated; returned normalized."""
    windows = []
    for chunk in (c.strip() for c in text.split(",")):
        if not chunk:
            continue
        match = _WINDOW_RE.match(chunk)
        bh, bm, eh, em = (int(x) for x in match.groups()) if match else (99, 0, 0, 0)
        if bh > 23 or eh > 23 or bm > 59 or em > 59:
            _fail(label, chunk, "нужен формат ЧЧ:ММ-ЧЧ:ММ, например 23:00-07:00",
                  "HH:MM-HH:MM required, e.g. 23:00-07:00", lang)
        if (bh, bm) == (eh, em):
            _fail(label, chunk, "начало и конец окна совпадают", "window start equals its end", lang)
        windows.append(f"{bh:02d}:{bm:02d}-{eh:02d}:{em:02d}")
    return ", ".join(windows)


def _zone_template(text: str, label: str, lang: str) -> str:
    if text.lower() == "none":
        return "none"
    if "{n}" not in text:
        _fail(label, text, "в шаблоне нужен {n} — номер зоны", "the template needs {n} for the zone number", lang)
    if not _ENTITY_RE.match(text.replace("{n}", "1")):
        _fail(label, text, "ожидается сущность вида number.inverter_program_{n}_soc",
              "expected an entity like number.inverter_program_{n}_soc", lang)
    return text


_ROOFTOP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


def _rooftops(text: str, label: str, lang: str) -> str:
    """Solcast rooftop IDs, comma-separated; returned normalized."""
    ids = [c.strip() for c in text.split(",") if c.strip()]
    for rooftop in ids:
        if not _ROOFTOP_RE.match(rooftop):
            _fail(label, rooftop, "ожидается ID вида ab12-cd34-ef56-7890",
                  "expected an ID like ab12-cd34-ef56-7890", lang)
    return ", ".join(ids)


def _holidays(text: str, label: str, lang: str) -> str:
    """Recurring MM-DD dates, comma-separated; returned normalized."""
    days = []
    for chunk in (c.strip() for c in text.split(",")):
        if not chunk:
            continue
        try:
            month, day = (int(part) for part in chunk.split("-"))
            date(2024, month, day)  # a leap year: 02-29 is a valid recurring date
        except ValueError:
            _fail(label, chunk, "нужен формат ММ-ДД, например 01-07", "MM-DD required, e.g. 01-07", lang)
        days.append(f"{month:02d}-{day:02d}")
    return ",".join(days)


_TEXT_CHECKS = {
    "time_zone": _time_zone,
    "tariff_cheap_windows": _cheap_windows,
    "tou_soc_entity_template": _zone_template,
    "tou_time_entity_template": _zone_template,
    "tou_grid_charge_entity_template": _zone_template,
    "load_holidays": _holidays,
    "solcast_rooftop_id": _rooftops,
}


def coerce_entity(key: str, value, lang: str = "ru") -> str:
    """An entity binding: empty, none, a plain number or a domain.object_id entity id."""
    text = str(value if value is not None else "").strip()
    if not text or text.lower() == "none":
        return text.lower()
    if key == "entity_pv_counter" and not re.fullmatch(r"sensor\.[a-z0-9_]+", text):
        _fail(key, text, "укажите датчик выработки sensor.*", "expected a PV meter sensor.*", lang)
    try:
        if math.isfinite(float(text)):
            return text
    except ValueError:
        pass
    if not _ENTITY_RE.match(text):
        meta = OPTION_META.get(key, {})
        label = meta.get("label_en" if lang == "en" else "label", key)
        _fail(label, text, "ожидается сущность вида sensor.inverter_load_power или число",
              "expected an entity like sensor.inverter_load_power or a number", lang)
    return text


def options_view(
    opts: dict, sources: dict | None = None, effective: dict | None = None
) -> list[dict]:
    """Settings card payload: groups of inputs with current values and their source.

    effective maps a key to the value the runs actually use when autotune
    replaces the saved one; the panel shows it next to the field.
    """
    groups = []
    for group in OPTION_GROUPS:
        items = []
        for key in group["keys"]:
            meta = OPTION_META[key]
            item = {
                "key": key,
                "type": meta["type"],
                "label": meta["label"],
                "label_en": meta.get("label_en"),
                "hint": meta["hint"],
                "hint_en": meta.get("hint_en"),
                "value": opts.get(key),
                "source": (sources or {}).get(key),
            }
            if key == "panel_start":
                item["changes"] = pv_periods.notices(opts)
            if key == "battery_layout":
                item["capacities"] = [e.get("capacity_kwh") for e in opts.get("extra_inverters") or []]
            if meta["type"] == "secret":
                # Write-only: the panel learns whether one is saved, never the value.
                item["value"] = ""
                item["is_set"] = bool(opts.get(key))
            if key in (effective or {}):
                item["effective"] = effective[key]
            for extra in ("unit", "min", "max", "step", "choices", "choice_labels", "choice_labels_en"):
                if extra in meta:
                    item[extra] = meta[extra]
            items.append(item)
        groups.append({"title": group["title"], "title_en": group.get("title_en"), "items": items})
    return groups


def entity_hint(key: str, lang: str = "ru") -> str | None:
    """Hint text for an entity-binding row in the entities card."""
    meta = OPTION_META.get(key)
    if not meta or not meta.get("entity"):
        return None
    if lang == "en":
        return meta.get("hint_en") or meta["hint"]
    return meta["hint"]
