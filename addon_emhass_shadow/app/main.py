"""Panel web server and daily scheduler for the Solar Reserve add-on."""

import gzip
import json
import re
import sys
import threading
import time
import traceback
import zlib
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import array_energy
import charts
import daily
import data_store
import diagnostics
import discovery
import energy_history
import load_control
import options_meta
import pipeline
import power_flow
import pv_periods
import pv_source
import retrain
import storage_migration
import tilt
import ui_prefs
from discovery_search import DiscoverySearch

DATA = Path("/data")
APP = Path(__file__).resolve().parent
PORT = 8099

STATE = {"running": False, "last_error": None, "last_run": None, "next_run": None}
LOCK = threading.Lock()
SEARCH = DiscoverySearch(lambda: pipeline.search_entities())



def _record_error() -> None:
    """Keep the current exception for the panel and print it to the add-on log."""
    STATE["last_error"] = traceback.format_exc(limit=5)
    print(STATE["last_error"], file=sys.stderr, flush=True)

def configuration_ready() -> bool:
    pipeline.refresh_ha_location()
    missing = discovery.missing_required(pipeline.options())
    STATE["configuration_missing"] = missing
    if missing:
        labels = [options_meta.OPTION_META[key]["label"] for key in missing]
        STATE["last_error"] = "Не хватает обязательных настроек: " + ", ".join(labels) + (
            ". Задайте их в панели или нажмите «Автоматический поиск»; расположение"
            " и часовой пояс можно указать в настройках Home Assistant."
        )
    return not missing


def _report_retrain_problems(status: dict) -> None:
    """Raise/clear the retrain error notification from a retrain status dict."""
    models = (status or {}).get("models") or {}
    failed = {
        name: info.get("error", "")
        for name, info in models.items()
        if info.get("status") == "failed"
    }
    if failed:
        details = "; ".join(
            f"{'нагрузка' if name == 'load' else 'солнце'}: {str(err)[:150]}"
            for name, err in failed.items()
        )
        pipeline.notify_problem(
            "retrain",
            "Solar Reserve: переобучение не удалось",
            f"Не удалось переобучить модели ({details}). Прогнозы работают на "
            "прежних моделях. Панель → «Переобучить модели» повторит попытку; "
            "уведомление исчезнет после успешного обучения.",
        )
    else:
        pipeline.notify_problem("retrain", "", None)


def _refresh_inverter_set() -> bool:
    """Rebuild audit hours of another inverter set or PV sensor; True when any changed."""
    try:
        pv_source.check(DATA, pipeline.options(), pipeline.shared_pv_hours, datetime.now(UTC))
    except Exception as error:  # no recorder answer: ask again on the next run
        print(f"PV sensor comparison skipped: {error!r}", flush=True)
    opts = pipeline.options()
    site = {
        "latitude": opts["latitude"],
        "longitude": opts["longitude"],
        "time_zone": opts["time_zone"],
        "max_charge_kw": opts.get("max_charge_kw"),
    }
    result = pipeline.refresh_inverter_set(
        site,
        pipeline.resolve_entities(opts),
        float(opts.get("history_statistics_days", 365)),
        float(opts.get("history_backfill_days", 14)),
    )
    if result["changed"]:
        STATE["inverter_set_refresh"] = result
    return result["changed"]


def run_pipeline(retrain_first: bool = True, notify: str = "always", scheduled: bool = True) -> None:
    """One planning run. notify: "always" (daily, manual, grid change) or
    "changes" (routine replans: notify only when something was written).
    scheduled: False for a run an event started (it writes only the reserve)."""
    with LOCK:
        if STATE["running"]:
            return
        STATE["running"] = True
        STATE["last_error"] = None
    try:
        try:
            # Options saved in the add-on settings apply without a restart.
            pipeline.sync_options()
        except Exception:
            pass
        if not configuration_ready():
            return
        if not data_store.exists(DATA / "hourly_audit.jsonl"):
            # Fresh install: learn from what Home Assistant already holds
            # (recorder detail + months of long-term statistics + outages),
            # train on it, and only then plan.
            try:
                STATE["last_backfill"] = pipeline.bootstrap(pipeline.options())
                _report_retrain_problems(retrain.retrain_if_due(force=True))
            except Exception:
                _record_error()
        set_changed = False
        refresh_info = None
        if data_store.exists(DATA / "hourly_audit.jsonl"):
            try:
                set_changed = _refresh_inverter_set()
                refresh_info = STATE.get("inverter_set_refresh") if set_changed else None
            except Exception as error:
                # A history rebuild must never block the plan.
                refresh_info = STATE["inverter_set_refresh"] = {"error": str(error)[:200]}
        if set_changed:
            # History now matches the new inverter set: retrain on it at once.
            try:
                _report_retrain_problems(retrain.retrain_if_due(force=True))
            except Exception as error:
                print(f"retrain after the inverter set changed failed: {error!r}", flush=True)
        elif retrain_first:
            try:
                _report_retrain_problems(retrain.retrain_if_due())
            except Exception:
                # Retraining must never block the daily plan.
                pass
        pipeline.run(notify=notify, inverter_set_refresh=refresh_info, scheduled=scheduled)
        STATE.pop("tilt_preview", None)
        STATE["last_run"] = datetime.now(UTC).isoformat()
        if scheduled:
            # Only a run that writes the whole plan restarts the replan
            # interval: event runs write just the reserve, and must not push
            # the next full write away (a SOC off the plan would otherwise
            # start one every 20 minutes and the plan would never be written).
            STATE["last_scheduled_run"] = STATE["last_run"]
        STATE["sensors_hour"] = _hour_now()  # the run published this hour
        pipeline.notify_problem("run", "", None)
    except Exception:
        _record_error()
        pipeline.notify_problem(
            "run",
            "Solar Reserve: расчёт не удался",
            "Последний расчёт плана завершился ошибкой:\n"
            + str(STATE["last_error"]).strip().splitlines()[-1][:300]
            + "\nПолный traceback — в панели «Solar Reserve» и в журнале аддона. "
            "Уведомление исчезнет после первого успешного расчёта.",
        )
    finally:
        STATE["running"] = False


def refresh_tilt_forecast():
    """Coalesce confirmations and wait for any running plan to finish."""
    while True:
        with LOCK:
            if not STATE.get("tilt_pending"):
                return
            if not STATE["running"]:
                STATE["running"] = True
                STATE["tilt_pending"] = False
                break
        time.sleep(1)
    try:
        STATE["tilt_preview"] = pipeline.run(scheduled=False, preview=True)
    except Exception:
        _record_error()
    finally:
        STATE["running"] = False


def run_retrain() -> None:
    with LOCK:
        if STATE["running"]:
            return
        STATE["running"] = True
        STATE["last_error"] = None
    try:
        if not configuration_ready():
            return
        _refresh_inverter_set()
        _report_retrain_problems(retrain.retrain_if_due(force=True))
    except Exception:
        _record_error()
        pipeline.notify_problem(
            "retrain",
            "Solar Reserve: переобучение не удалось",
            "Переобучение моделей завершилось ошибкой:\n"
            + str(STATE["last_error"]).strip().splitlines()[-1][:300]
            + "\nПолный traceback — в панели «Solar Reserve» и в журнале аддона.",
        )
    finally:
        STATE["running"] = False


def run_backfill() -> None:
    """Pull recorder history into the audit, then retrain on it at once."""
    with LOCK:
        if STATE["running"]:
            return
        STATE["running"] = True
        STATE["last_error"] = None
    try:
        if not configuration_ready():
            return
        opts = pipeline.options()
        site = {
            "latitude": opts["latitude"],
            "longitude": opts["longitude"],
            "time_zone": opts["time_zone"],
            "max_charge_kw": opts.get("max_charge_kw"),
        }
        ent = pipeline.resolve_entities(opts)
        days = float(opts.get("history_backfill_days", 14))
        added = pipeline.backfill_audit(site, ent, days)
        info = {"at": datetime.now(UTC).isoformat(), "recorder_rows": added}
        try:
            info["outage_transitions"] = pipeline.update_outage_log(ent, hours=max(48.0, days * 24))
        except Exception as error:
            info["outage_error"] = str(error)[:200]
        try:
            info["statistics_rows"] = pipeline.backfill_statistics(
                site, ent, float(opts.get("history_statistics_days", 365))
            )
        except Exception as error:
            info["statistics_rows"] = 0
            info["statistics_error"] = str(error)[:200]
        info["added_rows"] = added + info["statistics_rows"]
        STATE["last_backfill"] = info
        if _refresh_inverter_set() or info["added_rows"]:
            retrain.retrain_if_due(force=True)
    except Exception:
        _record_error()
    finally:
        STATE["running"] = False


def reports() -> list[Path]:
    directory = DATA / "shadow_reports"
    if not directory.exists():
        return []
    return list(reversed(data_store.json_paths(directory)))


@data_store.cached_file(limit=30)
def _report_summary(file):
    report = data_store.read_json(file)
    advisory = report["advisory"]
    return {
        "date": file.stem,
        "recommended_floor_soc": advisory["recommended_floor_soc"],
        "current_floor_soc": advisory["current_floor_soc"],
        "delta_pp": advisory["delta_pp"],
        "reserve_kwh": report["reserve"]["reserve_kwh"],
        "hold_until_local": report["reserve"]["hold_until_local"],
    }


def latest_report() -> dict | None:
    files = reports()
    if not files:
        return None
    return data_store.read_json(files[0])


TRIGGER_MIN_INTERVAL = timedelta(minutes=20)  # rate limit for event-driven runs
OUTAGE_REPLAN = timedelta(hours=1)  # remaining time and autonomy during an outage


def _hour_now() -> str:
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0).isoformat()


def publish_current_hour() -> None:
    """Between replans, move the hour sensors on when a new hour starts."""
    hour = _hour_now()
    if STATE.get("sensors_hour") == hour or STATE["running"]:
        return
    try:
        if not pipeline.options().get("publish_sensors", False):
            return
        report = latest_report()
        if report and pipeline.publish_hour_sensors(report, hour):
            STATE["sensors_hour"] = hour
    except Exception:
        pass  # the next tick tries again


def replan_interval(opts) -> timedelta:
    return timedelta(minutes=pipeline.replan_minutes(opts))
TRIGGER_SOC_DEVIATION_PP = 10.0  # replan when SOC leaves the plan by this much
TICK_SECONDS = 600


def soc_deviation_reason(report: dict, actual_pct: float, now: datetime) -> str | None:
    """"SOC outside the plan" when the measured SOC left the plan for real.

    soc_opt[i] is the SOC at the END of hour i, so the plan is read between
    the hour's start and end at the current minute. In the cheap hours the
    real inverter runs ahead of the plan: Deye charges at full power as soon
    as the night zone's Batt% is above the SOC, while the plan buys as late as
    it can, and a battery above the day's need is not held down to the plan's
    curve. Only a shortfall counts there; being above the plan is expected.
    """
    optimizer = ((report or {}).get("advisory") or {}).get("optimizer") or {}
    soc_opt = optimizer.get("soc_opt") or []
    starts = ((report or {}).get("hourly") or {}).get("starts_utc") or []
    index = next(
        (
            i
            for i, start in enumerate(starts[: len(soc_opt)])
            if datetime.fromisoformat(start) <= now < datetime.fromisoformat(start) + timedelta(hours=1)
        ),
        None,
    )
    if index is None:
        return None
    begin = datetime.fromisoformat(starts[index])
    if index > 0:
        before = float(soc_opt[index - 1]) * 100.0
    else:
        try:
            before = float(report.get("battery_now_pct"))
        except (TypeError, ValueError):
            before = float(soc_opt[0]) * 100.0
    after = float(soc_opt[index]) * 100.0
    planned = before + (after - before) * (now - begin) / timedelta(hours=1)
    prices = optimizer.get("prices") or []
    cheap_hour = (
        bool(optimizer.get("tariff_enabled"))
        and index < len(prices)
        and float(prices[index]) <= min(float(p) for p in prices) + 1e-9
    )
    deviation = actual_pct - planned
    if cheap_hour and deviation > 0:
        return None
    if abs(deviation) > TRIGGER_SOC_DEVIATION_PP:
        return f"SOC {actual_pct:.0f}% вне плана {planned:.0f}%"
    return None


REASON_FIRST = "ещё ни одного успешного расчёта"
REASON_REPLAN = "плановый пересчёт"
SCHEDULED_REASONS = (REASON_FIRST, REASON_REPLAN)


def scheduled_reason(reason: str) -> bool:
    """Whether a trigger is the replan schedule, not an event: an event run
    writes only the outage reserve to the inverter."""
    return reason in SCHEDULED_REASONS


def _trigger_reason(opts) -> str | None:
    """Why an unscheduled recalculation is due; None when the plan stands.

    Triggers: the plan is older than the replan interval (two hours by default — the solve takes
    milliseconds, and a fresh plan keeps the zone values on the measured
    SOC), or the battery SOC deviates from the current hour's optimizer plan
    by more than 10 pp. Triggered runs are rate-limited to one per 20
    minutes so a flapping sensor cannot spin the pipeline. A grid change seen
    here is queued like the watcher's (on_grid_change): at most one an hour.
    """
    last_trigger = STATE.get("last_trigger")
    if last_trigger is not None:
        elapsed = datetime.now(UTC) - datetime.fromisoformat(last_trigger["at"])
        if elapsed < TRIGGER_MIN_INTERVAL:
            return None
    try:
        ent = pipeline.resolve_entities(opts)
        grid_binary = str(ent.get("grid_binary") or "").strip()
        if grid_binary:
            state = str(pipeline.ha_get(f"/api/states/{grid_binary}")["state"])
            previous = STATE.get("grid_state")
            STATE["grid_state"] = state
            STATE["grid_observed_utc"] = datetime.now(UTC).isoformat()
            # A change the watcher missed joins the same queue and the same
            # hourly limit as the watcher's own.
            on_grid_change(previous, state)
    except Exception:
        pass
    last_run = STATE.get("last_run")
    if last_run is None:
        return REASON_FIRST
    last_scheduled = STATE.get("last_scheduled_run")
    if last_scheduled is None or (
        datetime.now(UTC) - datetime.fromisoformat(last_scheduled) >= replan_interval(opts)
    ):
        return REASON_REPLAN
    report = latest_report()
    if ((report or {}).get("advisory") or {}).get("outage_now") and (
        datetime.now(UTC) - datetime.fromisoformat(last_run) >= OUTAGE_REPLAN
    ):
        return "отключение идёт — обновляю оценку"
    optimizer = ((report or {}).get("advisory") or {}).get("optimizer") or {}
    if optimizer.get("soc_opt"):
        try:
            ent = pipeline.resolve_entities(opts)
            actual = pipeline.site_soc(ent, lambda sensor: pipeline.ha_get(f"/api/states/{sensor}")["state"])
            if actual is None:
                return None
            reason = soc_deviation_reason(report, actual, datetime.now(UTC))
            if reason:
                return reason
        except Exception:
            pass
    return None


def next_run_utc(opts) -> str | None:
    """The next planned run: the next replan, or the daily run if sooner."""
    candidates = [STATE.get("next_run")]
    if STATE.get("last_scheduled_run"):
        candidates.append(
            (datetime.fromisoformat(STATE["last_scheduled_run"]) + replan_interval(opts)).isoformat()
        )
    known = [datetime.fromisoformat(c) for c in candidates if c]
    return min(known).isoformat() if known else None


def archive_array_energy() -> None:
    """Keep yesterday's detailed totals even when nobody opens History."""
    time.sleep(120)
    while True:
        try:
            array_energy.report(pipeline.options(), "yesterday")
        except Exception as error:
            print(f"MPPT archive deferred: {error!r}", flush=True)
        time.sleep(3600)


def scheduler() -> None:
    time.sleep(60)  # let Home Assistant settle after add-on start
    while True:
        try:
            opts = pipeline.options()
            tz = ZoneInfo(opts.get("time_zone") or "UTC")  # unset: runs wait for it anyway
            hour, minute = (int(part) for part in opts["run_time"].split(":"))
            now = datetime.now(tz)
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            STATE["next_run"] = target.isoformat()
            today_report = DATA / "shadow_reports" / f"{now:%Y-%m-%d}.json"
            if now >= now.replace(hour=hour, minute=minute, second=0, microsecond=0):
                due = not data_store.exists(today_report)
            else:
                due = False
            if due and not STATE["running"]:
                threading.Thread(target=run_pipeline, daemon=True).start()
            # Event-driven recalculations between the scheduled daily runs.
            rescheduled = False
            while datetime.now(tz) < target:
                remaining = (target - datetime.now(tz)).total_seconds()
                time.sleep(max(5, min(TICK_SECONDS, remaining)))
                if datetime.now(tz) >= target:
                    break
                # Saved settings apply from the next tick: a new run time or
                # time zone recomputes the target, a new replan interval is
                # simply read from the fresh options below.
                try:
                    fresh = pipeline.options()
                except Exception:
                    fresh = opts
                if (fresh.get("run_time"), fresh.get("time_zone")) != (
                    opts.get("run_time"), opts.get("time_zone")
                ):
                    rescheduled = True
                    break
                opts = fresh
                publish_current_hour()
                with LOCK:
                    if not STATE["running"]:
                        pipeline.recheck_writes(datetime.now(UTC), tz)
                if not STATE["running"]:
                    reason = _trigger_reason(opts)
                    if reason:
                        STATE["last_trigger"] = {
                            "reason": reason,
                            "at": datetime.now(UTC).isoformat(),
                        }
                        # Routine replans speak only when they wrote something
                        # or failed to (grid changes go through on_grid_change).
                        threading.Thread(
                            target=run_pipeline,
                            kwargs={"notify": "changes", "scheduled": scheduled_reason(reason)},
                            daemon=True,
                        ).start()
            if not rescheduled:
                threading.Thread(target=run_pipeline, daemon=True).start()
        except Exception:
            _record_error()
            time.sleep(300)


@lru_cache(maxsize=48)
def _compressed_asset(path: Path) -> bytes:
    return gzip.compress(path.read_bytes(), compresslevel=6, mtime=0)


def _accepts_gzip(header: str) -> bool:
    for token in header.lower().split(","):
        name, _, params = token.strip().partition(";")
        if name.strip() == "gzip":
            return not re.search(r"\bq\s*=\s*0(?:\.0*)?\s*$", params)
    return False


def _pv_notices(opts: dict) -> list[dict]:
    if not opts.get("_pv_starts"):
        return []
    changes = pv_periods.notices(opts)
    return [
        {"name": row["name"], **changes[row["mppt"]]}
        for row in pv_periods.arrays(opts) if row.get("mppt") in changes
    ]


class Handler(BaseHTTPRequestHandler):
    def _send(
        self, code: int, body: bytes, content_type: str, cache_s: int = 0, headers: dict | None = None
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        if cache_s:
            self.send_header("Cache-Control", f"public, max-age={cache_s}")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode(), "application/json")

    def _stream_power(self, sensors) -> None:
        """One HA subscription per open overview. Flush each event through ingress."""
        import asyncio

        import aiohttp

        self.protocol_version = "HTTP/1.1"
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def send(data):
            event = "event: ping\ndata: {}" if data is None else "data: " + json.dumps(data)
            body = (event + "\n\n").encode()
            self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n")
            self.wfile.flush()

        try:
            asyncio.run(sensors.stream(send))
        except (aiohttp.ClientError, OSError, KeyError, TypeError, ValueError):
            pass  # browser left or HA disconnected; the browser falls back to snapshots
        try:
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?")[0].rstrip("/") or "/"
        if path in ("/", "/index.html"):
            # no-cache: the page and its scripts are one version; a cached
            # script next to a new page fails in the browser.
            self._send(
                200,
                (APP / "panel.html").read_bytes(),
                "text/html; charset=utf-8",
                headers={"Cache-Control": "no-cache"},
            )
        elif path == "/vendor/echarts.min.js" or re.fullmatch(r"/assets/[\w-]+-[\w-]{8}\.(?:js|css)", path):
            asset = APP / path[1:]
            if not asset.is_file():
                self._json(404, {"error": "not found"})
                return
            headers = {"Vary": "Accept-Encoding", "Cache-Control": "public, max-age=31536000, immutable"}
            if _accepts_gzip(self.headers.get("Accept-Encoding", "")):
                headers["Content-Encoding"] = "gzip"
                body = _compressed_asset(asset)
            else:
                body = asset.read_bytes()
            mime = "text/css" if path.endswith(".css") else "application/javascript"
            self._send(200, body, mime + "; charset=utf-8", headers=headers)
        elif path.endswith("/api/latest") or path == "/api/latest":
            report = STATE.get("tilt_preview") or latest_report()
            if report is None:
                self._json(404, {"error": "no reports yet"})
            else:
                self._json(200, report)
        elif path.endswith("/api/history") or path == "/api/history":
            items = []
            for file in reports()[:30]:
                try:
                    items.append(_report_summary(file))
                except (OSError, ValueError, KeyError):
                    continue
            self._json(200, items)
        elif path.endswith("/api/energy"):
            query = parse_qs(urlsplit(self.path).query)
            try:
                result = energy_history.report(
                    pipeline.options(), query.get("period", ["week"])[0],
                    query.get("date", [""])[0], query.get("end", [""])[0],
                )
            except (ValueError, OverflowError):
                self._json(400, {"error": "invalid period"})
                return
            except (KeyError, OSError, TypeError):
                self._json(503, {"error": "energy unavailable"})
                return
            self._json(200, result)
        elif path.endswith("/api/power_today"):
            try:
                totals = power_flow.today(pipeline.options())
            except (OSError, ValueError, KeyError, TypeError):
                self._json(503, {})
                return
            self._json(200, totals)
        elif path.endswith("/api/power_flow"):
            try:
                sensors = power_flow.Sensors(pipeline.options())
            except (OSError, ValueError, KeyError, TypeError):
                self._json(503, {})
                return
            if parse_qs(urlsplit(self.path).query).get("stream") == ["1"]:
                self._stream_power(sensors)
            else:
                self._json(200, sensors.snapshot())
        elif path.endswith("/api/array_energy"):
            query = parse_qs(urlsplit(self.path).query)
            try:
                opts = pipeline.options()
                result = array_energy.report(
                    opts, query.get("date", [""])[0], int(query.get("days", ["1"])[0])
                )
                if result["status"] == "ok":
                    result["limited"] = array_energy.limited_dates(result["days"], opts["time_zone"])
            except ValueError:
                self._json(400, {"status": "error"})
                return
            except Exception:
                traceback.print_exc()
                self._json(503, {"status": "error"})
                return
            self._json(200, result)
        elif path.endswith("/api/shading"):
            try:
                result = pipeline.shading_map()
            except Exception:
                traceback.print_exc()
                result = {"status": "error"}
            self._json(200, result)
        elif path.endswith("/api/day_charts") or path == "/api/day_charts":
            query = parse_qs(urlsplit(self.path).query)
            try:
                day = int((query.get("day") or ["0"])[0])
            except ValueError:
                day = 0  # a garbage offset shows today
            try:
                self._json(200, charts.day_charts(STATE.get("tilt_preview") or latest_report(), day=day))
            except Exception:
                self._json(200, {"days": [], "error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/daily") or path == "/api/daily":
            try:
                archive = parse_qs(urlsplit(self.path).query).get("all") == ["1"]
                self._json(200, {"days": daily.daily_stats(None if archive else 14)})
            except Exception:
                self._json(200, {"days": [], "error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/metrics") or path == "/api/metrics":
            metrics_path = DATA / "metrics.jsonl"
            days = []
            if data_store.exists(metrics_path):
                days = [
                    json.loads(line)
                    for line in data_store.read_text(metrics_path).splitlines()
                    if line.strip()
                ]
            self._json(200, {"days": days[-14:]})
        elif path.endswith("/api/entities") or path == "/api/entities":
            try:
                pipeline.sync_options()
                self._json(200, {"checks": pipeline.validate_entities()})
            except Exception:
                self._json(200, {"checks": [], "error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/discovery"):
            self._json(200, SEARCH.status())
        elif path.endswith("/api/options") or path == "/api/options":
            try:
                pipeline.sync_options()
                self._json(
                    200,
                    {
                        "groups": options_meta.options_view(
                            pipeline.options(),
                            pipeline.option_sources(),
                            pipeline.autotune_overrides(),
                        )
                    },
                )
            except Exception:
                self._json(500, {"error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/ui_prefs"):
            self._json(200, ui_prefs.load(DATA, ui_prefs.user_key(self.headers.get("X-Remote-User-Id"))))
        elif path.endswith("/api/addon"):
            self._json(200, pipeline.addon_info() or {})
        elif path.endswith("/api/diagnostics"):
            now = datetime.now(UTC)
            name = f"solar_reserve_diagnostics_{now:%Y-%m-%d_%H%M}.zip"
            self._send(
                200,
                diagnostics.archive(DATA, pipeline.addon_info(), now, pipeline.shading_map),
                "application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{name}"',
                    "Cache-Control": "no-store",
                },
            )
        elif path.endswith("/api/entity_ids") or path == "/api/entity_ids":
            try:
                states = pipeline.ha_get("/api/states", timeout=30)
                details = {}
                for state in states:
                    entity = state.get("entity_id")
                    attrs = state.get("attributes") or {}
                    if entity:
                        details[entity] = {
                            "name": attrs.get("friendly_name") or "",
                            "unit": attrs.get("unit_of_measurement") or "",
                        }
                self._json(200, {"entity_ids": sorted(details), "details": details})
            except Exception:
                self._json(200, {"entity_ids": [], "error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/status") or path == "/api/status":
            current_options = pipeline.options()
            audit_rows = None
            audit_path = DATA / "hourly_audit.jsonl"
            if data_store.exists(audit_path):
                audit_rows = data_store.line_count(audit_path)
            self._json(
                200,
                {
                    "running": STATE["running"],
                    "needs_setup": not any(current_options.get(key) for key in discovery.REQUIRED_KEYS),
                    "pv_notices": _pv_notices(current_options),
                    "tilt": tilt.status(current_options, datetime.now(UTC)),
                    "configuration_missing": STATE.get("configuration_missing", []),
                    "last_error": STATE["last_error"],
                    "last_run": STATE["last_run"],
                    "next_run": next_run_utc(current_options),
                    "audit_rows": audit_rows,
                    "retrain": retrain.retrain_status(),
                    "last_backfill": STATE.get("last_backfill"),
                    "last_trigger": STATE.get("last_trigger"),
                    "grid_state": STATE.get("grid_state"),
                    "flexible": STATE.get("flexible", []),
                    "grid_observed_utc": STATE.get("grid_observed_utc"),
                    "apply_mode": bool(current_options.get("apply_mode", False)),
                    "write_journal": pipeline._write_state().get("journal", []),
                    "replan_minutes": current_options.get("replan_minutes", 120),
                },
            )
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?")[0].rstrip("/")
        if path.endswith("/api/discovery/apply") or path.endswith("/api/discovery/preview"):
            # preview returns what apply would save (and what it would drop) without saving.
            save = path.endswith("/apply")
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                status = SEARCH.status()
                if status["running"]:
                    self._json(409, {"error": "Search is still running"})
                    return
                candidates = (status["result"] or {}).get("candidates", [])
                lang = body.get("lang") or "ru"
                ids = body.get("candidate_ids")
                if isinstance(ids, list) and len(ids) >= 2:
                    chosen = [next((c for c in candidates if c["id"] == i), None) for i in ids]
                    if None in chosen or len(set(map(str, ids))) != len(ids):
                        self._json(400, {"error": "Select inverters from the completed search"})
                        return
                    selection = (chosen, body.get("master_id") or "", str(body.get("topology") or ""))
                    self._json(200, (pipeline.apply_discovery_set if save else pipeline.discovery_preview)(
                        *selection, lang
                    ))
                    return
                candidate = next((c for c in candidates if c["id"] == body.get("candidate_id")), None)
                if candidate is None:
                    self._json(400, {"error": "Select an inverter from the completed search"})
                    return
                if save:
                    self._json(200, pipeline.apply_discovery(candidate, lang))
                else:
                    self._json(200, pipeline.discovery_preview([candidate], "", "single", lang))
            except ValueError as error:
                self._json(400, {"error": str(error)})
            except Exception:
                self._json(500, {"error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/ui_prefs"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length > 16384:
                    self._json(413, {"error": "too large"})
                    return
                body = json.loads(self.rfile.read(length) or b"{}")
                user = ui_prefs.user_key(self.headers.get("X-Remote-User-Id"))
                self._json(200, ui_prefs.save(DATA, user, body))
            except ValueError:
                self._json(400, {"error": "invalid JSON"})
            except Exception:
                self._json(500, {"error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/addon/sidebar"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                self._json(200, pipeline.set_sidebar_link(body.get("enabled") is True) or {})
            except Exception as error:
                self._json(500, {"error": str(error)})
        elif path.endswith("/api/discovery"):
            started = SEARCH.start()
            self._json(202 if started else 409, {"started": started})
        elif path.endswith("/api/tilt/confirm"):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                if not isinstance(body, dict):
                    raise ValueError
                with pipeline._OPTIONS_LOCK:
                    state = tilt.confirm(DATA, pipeline.options(), datetime.now(UTC), body)
            except (KeyError, ValueError, TypeError):
                self._json(409, {"error": "invalid_or_stale"})
                return
            except OSError:
                self._json(500, {"error": "save_failed"})
                return
            with LOCK:
                start_refresh = not STATE.get("tilt_pending")
                STATE["tilt_pending"] = True
            if start_refresh:
                threading.Thread(target=refresh_tilt_forecast, daemon=True).start()
            self._json(200, state)
        elif path.endswith("/api/run"):
            if STATE["running"]:
                self._json(409, {"started": False, "reason": "already running"})
            else:
                threading.Thread(target=run_pipeline, daemon=True).start()
                self._json(202, {"started": True})
        elif path.endswith("/api/retrain"):
            if STATE["running"]:
                self._json(409, {"started": False, "reason": "already running"})
            else:
                threading.Thread(target=run_retrain, daemon=True).start()
                self._json(202, {"started": True})
        elif path.endswith("/api/backfill"):
            if STATE["running"]:
                self._json(409, {"started": False, "reason": "already running"})
            else:
                threading.Thread(target=run_backfill, daemon=True).start()
                self._json(202, {"started": True})
        elif path.endswith("/api/config/validate"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                errors = pipeline.validate_options(body.get("options") or {}, lang=body.get("lang") or "ru")
                self._json(200, {"errors": errors})
            except Exception:
                self._json(500, {"error": traceback.format_exc(limit=3)})
        elif path.endswith("/api/config"):
            try:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                self._json(
                    200,
                    pipeline.update_options(
                        body.get("options") or {}, lang=body.get("lang") or "ru"
                    ),
                )
            except ValueError as error:
                self._json(400, {"error": str(error), "errors": getattr(error, "errors", {})})
            except Exception:
                self._json(500, {"error": traceback.format_exc(limit=3)})
        else:
            self._json(404, {"error": "not found"})

    def log_message(self, *args) -> None:
        pass


# Grid status pushed by Home Assistant: an outage or a grid return replans
# within seconds instead of at the next 10-minute poll (which stays as the
# fallback while the WebSocket is down).
GRID_EVENT_DELAY_S = 15.0  # let the recorder commit the transition first
GRID_EVENT_MIN_GAP = timedelta(hours=1)  # a flapping grid: one replan (and notification) an hour
WATCH_RECONNECT_S = 3600.0  # resubscribe hourly: picks up option edits


async def _watch_grid(entity: str, on_change) -> None:
    """Subscribe to state changes of the grid binary until the hour is up."""

    import aiohttp

    deadline = time.monotonic() + WATCH_RECONNECT_S
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(pipeline.SUPERVISOR_WS, heartbeat=30) as ws:
            await ws.receive_json(timeout=30)  # auth_required
            await ws.send_json({"type": "auth", "access_token": pipeline._token()})
            if (await ws.receive_json(timeout=30)).get("type") != "auth_ok":
                raise PermissionError("Home Assistant WebSocket auth failed")
            await ws.send_json(
                {
                    "id": 1,
                    "type": "subscribe_trigger",
                    "trigger": {"platform": "state", "entity_id": entity},
                }
            )
            while (left := deadline - time.monotonic()) > 0:
                try:
                    message = await ws.receive_json(timeout=left)
                except TimeoutError:
                    return
                if message.get("type") == "result" and not message.get("success"):
                    raise RuntimeError(f"subscribe_trigger failed: {message.get('error')}")
                if message.get("type") != "event":
                    continue
                trigger = ((message.get("event") or {}).get("variables") or {}).get("trigger") or {}
                on_change(
                    (trigger.get("from_state") or {}).get("state"),
                    (trigger.get("to_state") or {}).get("state"),
                )


def on_grid_change(old, new) -> bool:
    """A real on/off transition schedules a replan; returns whether it did."""
    if old not in ("on", "off") or new not in ("on", "off") or old == new:
        return False
    STATE["grid_state"] = new  # the 10-minute poll must not fire for it again
    STATE["grid_observed_utc"] = datetime.now(UTC).isoformat()
    STATE["grid_event_reason"] = f"сеть {old} -> {new}"
    with _GRID_EVENT_LOCK:
        if STATE.get("grid_event_pending"):
            return True  # one replan is already queued: it will see the latest state
        STATE["grid_event_pending"] = True
    threading.Timer(GRID_EVENT_DELAY_S, _run_for_grid_event).start()
    return True


_GRID_EVENT_LOCK = threading.Lock()


def _run_for_grid_event() -> None:
    last = STATE.get("last_grid_run")
    # The grid came back after an outage this queue already handled: replan
    # at once and write the whole plan (writes paused while it was down).
    # Only further changes within the hour wait: a flapping grid gives at
    # most one outage and one return run an hour.
    restore = STATE.get("grid_state") == "on" and STATE.get("last_grid_run_state") != "on"
    wait = 0.0
    if last is not None and not restore:
        wait = (GRID_EVENT_MIN_GAP - (datetime.now(UTC) - datetime.fromisoformat(last))).total_seconds()
    if STATE["running"] or wait > 0:
        # Coalesce: try again once the gap is over (or the running run is done).
        threading.Timer(max(30.0, wait), _run_for_grid_event).start()
        return
    with _GRID_EVENT_LOCK:
        STATE["grid_event_pending"] = False  # a change from now on queues the next run
    now = datetime.now(UTC).isoformat()
    STATE["last_grid_run"] = now
    STATE["last_grid_run_state"] = STATE.get("grid_state")
    STATE["last_trigger"] = {"reason": STATE.get("grid_event_reason") or "сеть", "at": now}
    run_pipeline(notify="always", scheduled=restore)


def grid_watcher() -> None:
    import asyncio

    backoff = 5.0
    while True:
        entity = ""
        try:
            entity = str(
                pipeline.resolve_entities(pipeline.options()).get("grid_binary") or ""
            ).strip()
            if entity:
                asyncio.run(_watch_grid(entity, on_grid_change))
                backoff = 5.0
                continue  # the hourly resubscribe
        except Exception:
            pass
        time.sleep(backoff if entity else 600.0)  # no grid entity: look again later
        backoff = min(300.0, backoff * 2)


def main() -> None:
    try:
        for shared in dict.fromkeys((pipeline.SHARE, retrain.SHARE)):
            migrated = storage_migration.migrate_shared(DATA, shared)
            if any(migrated.values()):
                print(f"storage migration: {migrated}", flush=True)
        data_store.compact_data(DATA)
        for retired in ("apply_state.json", "alignment_failures.json"):  # write interval, gone in 0.41.0
            data_store.remove(DATA / retired)
    except (OSError, EOFError, zlib.error) as error:
        # Atomic migration leaves legacy data readable; a full disk must not
        # prevent the panel from opening or the last good model from running.
        print(f"storage compaction deferred: {error}", flush=True)
    pipeline.refresh_ha_location()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=archive_array_energy, daemon=True).start()
    threading.Thread(target=grid_watcher, daemon=True).start()
    threading.Thread(target=load_control.watch, args=(DATA, latest_report, STATE), daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"panel listening on :{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
