import {journal as journalTable,savings as savingsTable} from './Indicators'
import {esc} from './learningCards'
import PanelState from './panel_state.cjs'
import {copyFor, dispName, locale, pick, t} from './messages'
import {displayNumber, pct, pp, reportTime} from './runtime'

function renderJournal(journal) {
  const info = PanelState.journalSummary(journal);
  document.getElementById('journal-info').textContent = info.top
    ? t('journal_top',{id:info.top,n:info.count}) : journal.length ? '' : t('journal_none');
  journalTable.value={rows:journal.slice().reverse().map(item => {
    const soc = typeof item.expected === 'number';
    const format = v => String(v) + (soc ? '%' : '');
    const reason = soc ? t('reason_' + item.reason) : pick(item,'reason');
    const label = [dispName(item.inverter), t('zone_n',{n:item.n}), t(soc?'journal_soc':'journal_flag')].join(' · ');
    const change = format(item.before) + ' → ' + format(item.expected) + (item.attempts > 1 ? ' ×' + item.attempts : '');
    const result = t('check_' + item.status) + (item.status === 'changed' ? ' · ' + format(item.observed) : '');
    return [reportTime(item.time),label,change,reason,result];
  })};
}

function renderSavings(days) {
  const savings=days.filter(d=>d.savings).reverse();
  savingsTable.value={
    headers:['saved_from','saved_plan','saved_replay','saved_actual','saved_impact','saved_rest','saved_soc'].map(k=>t(k)),
    rows:savings.map(d=>[reportTime(d.issue_utc),...['planned','hindsight','actual','forecast_delta','execution_delta','soc_change_pct'].map(k=>displayNumber(d.savings[k],2))]),
    empty:t('saved_empty')
  };
}

// Weekday and date ("Fri, 11.12" in English) from an ISO date; the date as given when it is not one.
function dayCell(iso, year=false) {
  const d = new Date(iso + "T12:00:00Z");
  if (Number.isNaN(d.getTime())) return esc(iso);
  return "<span class='daycell'><b>" + esc(d.toLocaleDateString(locale(), {timeZone: "UTC", day: "2-digit", month: "2-digit", year: year ? "2-digit" : undefined})) +
    "</b><span>" + esc(d.toLocaleDateString(locale(), {timeZone: "UTC", weekday: "short"})) + "</span></span>";
}
const tile = (cls, value, label) => "<div class='tile " + cls + "'><b>" + esc(value) + "</b>" + esc(label) + "</div>";


async function toggleArchive() {
  const button = document.getElementById("daily-range");
  const error = document.getElementById("daily-error");
  button.disabled = true;
  error.hidden = true;
  try {
    if (archiveDays) setArchive(null);
    else {
      const response = await fetch("api/daily?all=1");
      const data = await response.json();
      if (!response.ok || data.error || !Array.isArray(data.days)) throw new Error();
      setArchive(data.days);
    }
    renderDaily(archiveDays || recentDays);
    document.querySelector(".daily-scroll").scrollTop = 0;
  } catch {
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
}

// "-1.5 kWh (-63%)", or that the inverter limited the panels that day.
function missText(miss, unit) {
  if (!miss) return "";
  if (miss.partial) return t("miss_partial");
  if (miss.limitedHours) return t("miss_limited");
  const signed = (x, digits) => (x > 0 ? "+" : "") + displayNumber(x, digits);
  return signed(miss.kwh, 1) + unit + (miss.pct == null ? "" : " (" + signed(miss.pct, 0) + "%)");
}

function renderDaily(days) {
  const pct = x => x == null ? "—" : displayNumber(x, 1) + "%";
  document.getElementById("daily-range").textContent = t(archiveDays ? "daily_recent" : "daily_all");
  document.getElementById("daily-partial").hidden = !days.some(d => d.partial);
  const v = x => x == null ? "—" : x;
  const data = PanelState.daily(days), sum = data.totals;
  const solcast = days.some(d => d.pv_solcast_kwh != null);
  document.getElementById("th-pv-solcast").style.display = solcast ? "" : "none";
  document.getElementById("th-sun-group").colSpan = solcast ? 4 : 3;
  const kwh = x => displayNumber(x) + " " + t("unit_kwh");
  const tiles = [];
  if (sum.autonomyPct != null) tiles.push(tile("t-own", pct(sum.autonomyPct), t("th_autonomy")));
  if (sum.generationPct != null) tiles.push(tile("t-sun", pct(sum.generationPct), t("th_generation")));
  if (sum.loadKwh != null) tiles.push(tile("t-home", kwh(sum.loadKwh), t("tile_load")));
  if (sum.pvKwh != null) tiles.push(tile("t-sun", kwh(sum.pvKwh), t("tile_pv")));
  const estimated = days.some(d => d.grid_estimated);
  if (sum.gridKwh != null) tiles.push(tile("t-grid", (estimated ? "≥ " : "") + kwh(sum.gridKwh), t("tile_grid")));
  document.getElementById("daily-estimate").hidden = !estimated;
  if (sum.lostKwh) tiles.push(tile("t-warn", kwh(sum.lostKwh), t("tile_lost")));
  if (sum.gridDownHours) tiles.push(tile("t-warn", sum.gridDownHours + " " + t("hours_short"), t("tile_down")));
  if (sum.days) tiles.push("<div class='tile'><b>" + esc(t("tile_days", {n: sum.days})) + "</b></div>");
  document.getElementById("daily-totals").innerHTML = tiles.join("");
  document.getElementById("daily").innerHTML = data.rows.slice().reverse().map(d => {
    const loss = d.pv_curtailment_loss_kwh != null
      ? (d.pv_curtailment_loss_kwh > 0 ? '<span style="color:var(--warn)">' + d.pv_curtailment_loss_kwh + "</span> <span class='muted'>(" + d.pv_curtailed_hours + " " + t("hours_short") + ")</span>" : "0")
      : (d.pv_curtailed_hours > 0 ? "<span class='muted'>" + t("daily_curtail_noest", {h: d.pv_curtailed_hours}) + "</span>" : "0");
    const diff = !d.pvMiss ? "" : "<span class='diff " + (d.pvMiss.limitedHours || d.pvMiss.partial ? "muted" : d.pvMiss.kwh >= 0 ? "up" : "down") + "'>" + missText(d.pvMiss, "") + "</span>";
    const bar = d.pv_measured_kwh != null && data.pvMaxKwh > 0
      ? "<i class='bar' style='width:" + Math.round(d.pv_measured_kwh / data.pvMaxKwh * 100) + "%'></i>" : "";
    const forecast = displayNumber(d.pv_plan_kwh) + (d.pv_plan_from || d.pv_plan_issued
      ? "<div class='muted' style='white-space:nowrap'>" + (d.pv_plan_from ? t("forecast_first", {h: d.pv_plan_from}) : t("forecast_made", {h: d.pv_plan_issued})) + "</div>" : "");
    const change = d.pv_change ? '<tr><td colspan="14" style="color:var(--sun)">' +
      copyFor('Изменение состава панелей','PV configuration changed') + ' · ' + esc(d.date) + ' · ' +
      displayNumber(d.pv_kwp,2) + copyFor(' кВтп',' kWp') + '</td></tr>' : '';
    return change + "<tr><td>" + dayCell(d.date, !!archiveDays) + (d.partial ? "*" : "") +
      "</td><td>" + pct(d.autonomyPct) + "</td><td>" + pct(d.generationPct) +
      "</td><td class='e-home'>" + v(d.load_kwh) + "</td><td class='e-import'>" + (d.grid_estimated && d.grid_import_kwh != null ? "≥ " : "") + v(d.grid_import_kwh) +
      "</td><td>" + forecast + "</td>" + (solcast ? "<td>" + v(d.pv_solcast_kwh) + "</td>" : "") +
      "<td class='e-solar'>" + v(d.pv_measured_kwh) + diff + bar +
      "</td><td>" + loss + "</td><td class='e-charge'>" + v(d.battery_charge_kwh) + "</td><td class='e-discharge'>" + v(d.battery_discharge_kwh) +
      "</td><td>" + (d.min_soc_pct == null ? "—" : d.min_soc_pct + "%") +
      "</td><td>" + (d.grid_down_hours ? "<span style='color:var(--warn)'>" + d.grid_down_hours + " " + t("hours_short") + "</span>" : "—") + "</td></tr>";
  }).join("");
}


function renderHistory(items) {
  document.getElementById("history").innerHTML = items.map(i => {
    const change = !i.delta_pp ? "<span class='muted'>" + esc(t("no_change")) + "</span>"
      : "<span class='" + (i.delta_pp > 0 ? "zone-up" : "zone-down") + "'>" + (i.delta_pp > 0 ? "▲ " : "▼ ") + pp(i.delta_pp) + "</span>";
    return "<tr><td>" + dayCell(i.date) + "</td><td>" + pct(i.current_floor_soc) + "</td><td><b>" +
      pct(i.recommended_floor_soc) + "</b></td><td>" + change + "</td><td>" +
      i.reserve_kwh + " " + t("unit_kwh") + "</td><td>" + (i.hold_until_local || "—") + "</td></tr>";
  }).join("");
}

import {archiveDays,recentDays,setArchive} from "./runtime";
export { missText, renderDaily, renderHistory, renderJournal, renderSavings, toggleArchive };
