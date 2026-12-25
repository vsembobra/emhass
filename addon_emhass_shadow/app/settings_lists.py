"""Validation for structured add-on settings edited in the panel."""

import math
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pv_periods

_WINDOW = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d-(?:(?:[01]\d|2[0-3]):[0-5]\d|24:00)$")


def ct_pairs(text, lang="ru"):
    if not text or not text.strip():
        return []
    pairs = [part.split() for part in text.split(",")]
    ids = [entity for pair in pairs for entity in pair]
    if (len(pairs) > 3 or any(len(pair) != 2 for pair in pairs) or len(set(ids)) != len(ids)
            or any(not re.fullmatch(r"sensor\.[a-z0-9_]+", e) for e in ids)):
        raise ValueError("Expected unique external/internal sensor pairs" if lang == "en"
                         else "Нужны разные пары sensor.external sensor.internal через запятую")
    return pairs


def _number(row, key, low, high, error):
    try:
        number = float(str(row[key]).replace(",", "."))
    except (ValueError, TypeError):
        number = math.nan
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(error + f"{key}: {low}–{high}")
    return number


def deferrable_loads(value, lang: str = "ru") -> list[dict]:
    label = "Flexible loads" if lang == "en" else "Переносимые нагрузки"
    if not isinstance(value, list):
        raise ValueError(f"{label}: " + ("expected a list" if lang == "en" else "ожидается список"))
    result = []
    targets = set()
    for index, row in enumerate(value, start=1):
        error = f"{label}, {index}: "
        if (
            not isinstance(row, dict)
            or not {"name", "power_kw", "hours"}.issubset(row)
            or set(row) - {"name", "power_kw", "hours", "window", "mode", "entity", "min_soc", "battery_kwh", "delay_s", "cooldown_s"}
            or not isinstance(row["name"], str)
        ):
            raise ValueError(
                error + ("invalid fields" if lang == "en" else "некорректные поля нагрузки")
            )
        item = {"name": row["name"].strip()}
        for key, low, high in (("power_kw", 0.1, 30.0), ("hours", 0.5, 12.0)):
            item[key] = _number(row, key, low, high, error)
        window = row.get("window", "")
        if (
            not isinstance(window, str)
            or window.strip()
            and not _WINDOW.fullmatch(window.replace(" ", ""))
        ):
            raise ValueError(
                error
                + (
                    "time window must be HH:MM-HH:MM"
                    if lang == "en"
                    else "окно времени — ЧЧ:ММ-ЧЧ:ММ"
                )
            )
        if window.strip():
            item["window"] = window.replace(" ", "")
        mode = row.get("mode", "recommend")
        entity = str(row.get("entity") or "").strip()
        if mode not in ("recommend", "observe", "surplus", "schedule"):
            raise ValueError(error + "mode")
        if entity or mode in ("surplus", "schedule"):
            if not re.fullmatch(r"(?:switch|climate)\.[a-z0-9_]+", entity) or entity in targets:
                raise ValueError(error + ("unique switch.* or climate.* required" if lang == "en"
                                          else "Укажите отдельную сущность switch.* или climate.*"))
            item["entity"] = entity
            targets.add(entity)
        if mode != "recommend":
            item["mode"] = mode
        for key, lo, hi in (("min_soc", 0, 100), ("battery_kwh", 0, 100), ("delay_s", 30, 1800), ("cooldown_s", 60, 7200)):
            if key not in row:
                continue
            try:
                value = float(str(row[key]).replace(",", "."))
            except (TypeError, ValueError):
                value = math.nan
            if not lo <= value <= hi or (key.endswith("_s") and not value.is_integer()):
                raise ValueError(error + f"{key}: {lo}–{hi}")
            item[key] = int(value) if key.endswith("_s") else value
        result.append(item)
    return result


MASTER_INVERTER_NAME = "Инвертор 1"
MASTER_ARRAY_NAME = "Поле 1"
INVERTER_ENTITY_KEYS = (
    "entity_load_power",
    "entity_critical_load_power",
    "entity_pv_power",
    "entity_battery_power",
    "entity_grid_power",
    "entity_export_counter",
    "entity_pv_counter",
    "entity_battery_soc",
)
POWER_SENSOR_KEYS = (
    "entity_load_power",
    "entity_pv_power",
    "entity_battery_power",
    "entity_grid_power",
)
INVERTER_TEMPLATE_KEYS = (
    "tou_soc_entity_template",
    "tou_time_entity_template",
    "tou_grid_charge_entity_template",
)
_ZONE_TEMPLATES_REQUIRED = ("tou_soc_entity_template", "tou_time_entity_template")


def _is_number(text: str) -> bool:
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def _zone_entities(template: str, zones: range) -> set[str]:
    try:
        return {template.format(n=n) for n in zones}
    except (KeyError, IndexError, ValueError):
        return {template}


def _duplicate(text: str, key: str, ru: bool) -> ValueError:
    return ValueError(
        f"Сущность {text} указана у двух инверторов ({key})"
        if ru
        else f"Entity {text} is set on two inverters ({key})"
    )


def _name(row: dict, error: str, lang: str) -> str:
    name = row.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(error + ("name is required" if lang == "en" else "нужно название"))
    return name.strip()


def extra_inverters(value, lang: str = "ru") -> list[dict]:
    import options_meta  # lazy: options_meta imports this module

    label = "Extra inverters" if lang == "en" else "Дополнительные инверторы"
    if not isinstance(value, list):
        raise ValueError(f"{label}: " + ("expected a list" if lang == "en" else "ожидается список"))
    allowed = {"name", "capacity_kwh", *INVERTER_ENTITY_KEYS, *INVERTER_TEMPLATE_KEYS}
    result = []
    for index, row in enumerate(value, start=1):
        error = f"{label}, {index}: "
        if not isinstance(row, dict) or set(row) - allowed:
            raise ValueError(error + ("invalid fields" if lang == "en" else "некорректные поля"))
        item = {"name": _name(row, error, lang)}
        if row.get("capacity_kwh") not in ("", None):
            item["capacity_kwh"] = options_meta.coerce_option("capacity_kwh", row["capacity_kwh"], lang)
        for key in INVERTER_ENTITY_KEYS:
            raw = row.get(key, "")
            if raw is None:
                raw = ""
            if not isinstance(raw, str):
                raise ValueError(error + f"{key}: " + ("text expected" if lang == "en" else "нужна строка"))
            text = raw.strip()
            if key == "entity_pv_counter":
                if text:
                    item[key] = options_meta.coerce_entity(key, text, lang)
                continue
            if text and not _is_number(text) and not options_meta._ENTITY_RE.match(text):
                raise ValueError(
                    error
                    + f"{key}: «{text}» — "
                    + (
                        "expected an entity like sensor.inverter_load_power or a number"
                        if lang == "en"
                        else "ожидается сущность вида sensor.inverter_load_power или число"
                    )
                )
            item[key] = text
        for key in INVERTER_TEMPLATE_KEYS:
            raw = row.get(key, "")
            if raw is None:
                raw = ""
            if not isinstance(raw, str):
                raise ValueError(error + f"{key}: " + ("text expected" if lang == "en" else "нужна строка"))
            text = raw.strip()
            item[key] = options_meta._zone_template(text, error + key, lang) if text else ""
        result.append(item)
    return result


def mppt_sensor(value, lang):
    if not isinstance(value, str) or (value.strip() and not re.fullmatch(r"sensor\.[a-z0-9_]+", value.strip())):
        raise ValueError("Expected sensor.* for MPPT" if lang == "en" else "Для MPPT нужен датчик sensor.*")
    return value.strip()


def pv_date(value, lang):
    if value == "":
        return ""
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("Expected YYYY-MM-DD" if lang == "en" else "Укажите дату ГГГГ-ММ-ДД") from None
    return value


def tilt_schedule(value, lang):
    from emhass.pv_quantiles import annual_tilts

    try:
        manual = isinstance(value, str) and value.startswith("manual:")
        entries = annual_tilts(value[7:] if manual else value)
        if manual and not entries:
            raise ValueError
    except ValueError:
        raise ValueError(
            "Enter at least two distinct annual dates and angles from 0 to 90° (03-01=30,11-01=60)"
            if lang == "en" else
            "Нужны минимум две разные ежегодные даты и углы от 0 до 90° (03-01=30,11-01=60)"
        ) from None
    prefix = "manual:" if manual else ""
    return prefix + ",".join(f"{day}={str(angle).removesuffix('.0')}" for day, angle in entries.items())


def pv_history(value, lang):
    if not isinstance(value, list):
        raise ValueError("Expected a list" if lang == "en" else "Ожидается список")
    result = []
    for row in value:
        if not isinstance(row, dict):
            raise ValueError("Invalid array" if lang == "en" else "Некорректный массив")
        previous = dict(row)
        until = pv_date(previous.pop("until", ""), lang)
        a = extra_pv_arrays([previous], lang)[0]
        start = a.get("start", "")
        if until <= start or any(pv_periods.identity(a) == pv_periods.identity(b)
                                and start < b["until"] and b.get("start", "") < until for b in result):
            raise ValueError("Invalid or overlapping PV periods" if lang == "en"
                             else "Проверьте даты и пересечения периодов одного массива")
        result.append(dict(a, until=until))
    return result


def extra_pv_arrays(value, lang: str = "ru") -> list[dict]:
    label = "Extra PV arrays" if lang == "en" else "Дополнительные поля панелей"
    if not isinstance(value, list):
        raise ValueError(f"{label}: " + ("expected a list" if lang == "en" else "ожидается список"))
    result = []
    for index, row in enumerate(value, start=1):
        error = f"{label}, {index}: "
        if (
            not isinstance(row, dict)
            or set(row) - {"inverter", "mppt", "start", "tilt_schedule"} != {"name", "kwp", "tilt_deg", "azimuth_deg"}
            or not isinstance(row.get("inverter", ""), str)
        ):
            raise ValueError(error + ("invalid fields" if lang == "en" else "некорректные поля"))
        item = {"name": _name(row, error, lang)}
        schedule = tilt_schedule(row.get("tilt_schedule", ""), lang)
        if schedule:
            item["tilt_schedule"] = schedule
        start = pv_date(row.get("start", ""), lang)
        if start:
            item["start"] = start
        sensor = mppt_sensor(row.get("mppt", ""), lang)
        if sensor:
            item["mppt"] = sensor
        # The inverter the array is wired to (its name); none: the main one.
        if row.get("inverter", "").strip():
            item["inverter"] = row["inverter"].strip()
        for key, low, high in (("kwp", 0.1, 100.0), ("tilt_deg", 0.0, 90.0), ("azimuth_deg", 0.0, 360.0)):
            item[key] = _number(row, key, low, high, error)
        result.append(item)
    return result


class WiringError(ValueError):
    """Cross-field error with the panel key that can resolve it."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def battery_banks(opts: dict, lang: str = "ru") -> dict[str, float]:
    """Separate packs supplying one load. Empty means the master measures a shared bank."""
    if opts.get("battery_layout", "shared") == "shared":
        return {}
    if opts["battery_layout"] != "separate":
        raise WiringError("battery_layout", "Unknown battery layout" if lang == "en" else "Неизвестная схема АКБ")
    import options_meta

    ru = lang != "en"
    banks = {}
    rows = [opts, *(opts.get("extra_inverters") or [])]
    if len(rows) < 2:
        raise WiringError("battery_layout", "Добавьте второй инвертор" if ru else "Add another inverter")
    for i, row in enumerate(rows, 1):
        key = f"extra_inverters.{i-2}." if i > 1 else ""
        name = row.get("name") or (f"Инвертор {i}" if ru else f"Inverter {i}")
        entity = str(row.get("entity_battery_soc") or "").strip()
        if not options_meta._ENTITY_RE.fullmatch(entity) or entity in banks:
            raise WiringError(key + "entity_battery_soc", f"{name} — " + (
                "нужен отдельный датчик SOC" if ru else "a unique SOC sensor is required"
            ))
        capacity = row.get("capacity_kwh", options_meta.DEFAULTS["capacity_kwh"] if i == 1 else None)
        if not isinstance(capacity, (int, float)) or isinstance(capacity, bool) or not 1 <= capacity <= 200:
            raise WiringError(key + "capacity_kwh", f"{name} — " + (
                "укажите ёмкость АКБ от 1 до 200 кВт·ч" if ru else "enter a battery capacity of 1–200 kWh"
            ))
        banks[entity] = float(capacity)
    return banks


def check_pv_meters(opts, sensors, lang="ru"):
    """A grid counter also reports kWh, so unit checks cannot distinguish it."""
    rows = [opts, *(opts.get("extra_inverters") or [])]
    used = set(sensors)
    for row in rows:
        used.update(row.get(key) for key in ("entity_export_counter", "entity_pv_power"))
    for i, row in enumerate(rows):
        meter = row.get("entity_pv_counter")
        if not meter or meter.lower() == "none":
            continue
        if meter in used:
            key = f"extra_inverters.{i-1}." if i else ""
            raise WiringError(key + "entity_pv_counter",
                              "Укажите отдельный счётчик выработки панелей этого инвертора"
                              if lang != "en" else "Use a separate PV production meter for this inverter")
        used.add(meter)


def check_topology(opts: dict, lang: str = "ru") -> None:
    """Cross-field checks of the inverter topology; raises ValueError."""
    ru = lang != "en"
    try:
        pairs = ct_pairs(opts.get("ct_power_pairs"), lang)
    except ValueError as exc:
        raise WiringError("ct_power_pairs", str(exc)) from exc
    if opts.get("backup_layout") in ("partial", "flexible") and not pairs:
        if all(i.get("entity_load_power") == i.get("entity_critical_load_power")
               for i in (opts, *(opts.get("extra_inverters") or []))):
            raise WiringError("backup_layout", "Укажите отдельную мощность UPS или пары CT" if ru
                              else "Provide a separate UPS power sensor or CT pairs")
    banks = battery_banks(opts, lang)
    topology = opts.get("inverter_topology", "single")
    extras = opts.get("extra_inverters") or []
    # Supervisor accepts arbitrary strings. Check schedules there too before applying a plan.
    for i, a in enumerate(pv_periods.versions(opts)):
        if a.get("tilt_schedule"):
            key = "pv_history" if a.get("until") else ("extra_pv_arrays" if i else "panel_tilt_schedule")
            try:
                tilt_schedule(a["tilt_schedule"], lang)
            except ValueError as error:
                raise WiringError(key, str(error)) from error
    if pv_periods.latest(opts):
        try:
            today = datetime.now(ZoneInfo(opts.get("time_zone") or "UTC")).date().isoformat()
        except ZoneInfoNotFoundError:
            today = date.today().isoformat()
        for a in pv_periods.versions(opts):
            if (a.get("until") or a.get("start") or "") > today:
                raise WiringError("pv_history", "Дата в будущем" if ru else "Future date")
        for a in pv_periods.arrays(opts):
            for b in opts.get("pv_history") or []:
                if pv_periods.identity(a) == pv_periods.identity(b) and a["start"] < b["until"]:
                    raise WiringError("pv_history", "Периоды массива пересекаются" if ru else "Overlapping PV periods")
    arrays = opts.get("extra_pv_arrays") or []
    sensors = [opts.get("panel_mppt"), *(a.get("mppt") for a in arrays)]
    sensors = [s for s in sensors if s]
    check_pv_meters(opts, sensors, lang)
    if len(sensors) != len(set(sensors)):
        raise WiringError("extra_pv_arrays", "Для каждого массива нужен отдельный MPPT" if ru
                          else "Each array needs a different MPPT sensor")
    if topology == "single" and extras:
        raise ValueError(
            "Схема «Один инвертор» не допускает дополнительных инверторов: выберите другую схему или удалите их"
            if ru
            else "The single-inverter topology cannot have extra inverters: pick another topology or remove them"
        )
    if topology in ("parallel", "independent") and not extras:
        raise ValueError(
            "Для параллельной или независимой схемы добавьте хотя бы один дополнительный инвертор"
            if ru
            else "Parallel and independent topologies need at least one extra inverter"
        )
    known = {str(opts.get("inverter_name", MASTER_INVERTER_NAME)), *(str(e.get("name") or "") for e in extras)}
    main = {"name": opts.get("panel_name") or MASTER_ARRAY_NAME, "inverter": str(opts.get("panel_inverter") or "").strip()}
    for array in (main, *arrays):
        if array.get("inverter") and array["inverter"] not in known:
            raise WiringError(
                "panel_inverter" if array is main else "extra_pv_arrays",
                f"Поле «{array.get('name')}»: инвертора «{array['inverter']}» нет"
                if ru
                else f"Array «{array.get('name')}»: there is no inverter «{array['inverter']}»"
            )
    for extra in extras:
        # An extra pack contributes SOC even with one site-wide power meter.
        if not banks and not any(
            str(extra.get(key) or "").strip().lower() not in ("", "none") for key in POWER_SENSOR_KEYS
        ):
            raise ValueError(
                f"У инвертора «{extra.get('name')}» не задан ни один датчик мощности"
                if ru
                else f"Inverter «{extra.get('name')}» has no power sensor"
            )
    inverters = [{**opts, "name": opts.get("inverter_name", MASTER_INVERTER_NAME)}, *extras]
    if topology == "independent":
        for inverter in inverters:
            for key in _ZONE_TEMPLATES_REQUIRED:
                text = str(inverter.get(key) or "").strip().lower()
                if not text or text == "none":
                    raise ValueError(
                        f"Независимая схема: у инвертора «{inverter['name']}» не задан {key}"
                        if ru
                        else f"Independent topology: inverter «{inverter['name']}» has no {key}"
                    )
        flagged = {
            str(i.get("tou_grid_charge_entity_template") or "").strip().lower() not in ("", "none")
            for i in inverters
        }
        if len(flagged) > 1:
            raise ValueError(
                "в независимом режиме шаблон флага заряда из сети должен быть задан у всех инверторов или ни у одного"
                if ru
                else "Independent topology: set the grid-charge flag template on every inverter or on none"
            )
        # A copied row with unchanged templates would read and write the
        # master's zones twice while the real inverter drifts.
        zones = range(1, max(1, int(opts.get("tou_zones") or 6)) + 1)
        for key in INVERTER_TEMPLATE_KEYS:
            seen: set[str] = set()
            for inverter in inverters:
                text = str(inverter.get(key) or "").strip().lower()
                if not text or text == "none":
                    continue
                entities = _zone_entities(text, zones)
                shared = sorted(entities & seen)
                if shared:
                    raise _duplicate(shared[0], key, ru)
                seen |= entities
    for key in INVERTER_ENTITY_KEYS:
        seen = set()
        for inverter in inverters:
            text = str(inverter.get(key) or "").strip().lower()
            if not text or text == "none" or _is_number(text):
                continue
            if text in seen:
                raise _duplicate(text, key, ru)
            seen.add(text)
    for key, names, what_ru, what_en in (
        ("extra_inverters", [i["name"] for i in inverters], "инверторов", "inverter"),
        ("extra_pv_arrays", [main["name"], *(a.get("name") for a in arrays)], "полей панелей", "PV array"),
    ):
        if len(set(names)) != len(names):
            raise WiringError(
                key, f"Названия {what_ru} должны быть разными" if ru else f"Duplicate {what_en} names"
            )
