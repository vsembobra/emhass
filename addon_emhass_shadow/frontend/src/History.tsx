import './History.css';
import { Totals, Summary } from './EnergyControls';
import { Savings } from './Indicators';
import { selectYieldRange, setYieldMode } from './arrays';
import { toggleArchive } from './reports';

export function History() {
  return (
    <>
      <section id="stats" class="card full">
        <div class="stats-line">
          <h2 id="stats-title"></h2>
          <div class="stats-line" id="stats-period"></div>
          <div class="stats-line" id="stats-dates"></div>
        </div>
        <div id="stats-status" class="sub" role="status"></div>
        <div id="stats-body" hidden>
          <div id="stats-totals">
            <Totals />
          </div>
          <div class="stats-line" id="stats-views"></div>
          <div id="stats-overview">
            <div id="stats-shares"></div>
            <div class="daily-head">
              <h3 id="stats-heading"></h3>
              <div class="stats-line" id="stats-mode"></div>
            </div>
            <div id="stats-legend"></div>
          </div>
          <div id="stats-chart" class="echart"></div>
          <div id="stats-markers" hidden></div>
          <div id="stats-detail" hidden></div>
          <div class="stats-line" id="stats-summary">
            <Summary />
          </div>
          <details>
            <summary id="stats-help"></summary>
            <div id="stats-method"></div>
          </details>
        </div>
      </section>
      <div class="card full">
        <div class="daily-head">
          <h3 data-i18n="daily_title" data-hint="hint_daily"></h3>
          <button
            id="daily-range"
            class="secondary"
            onClick={() => {
              toggleArchive();
            }}
            data-i18n="daily_all"
          ></button>
        </div>
        <div id="daily-error" role="status" class="sub" data-i18n="daily_error" hidden></div>
        <div class="tiles" id="daily-totals"></div>
        <div class="sub" id="daily-partial" data-i18n="daily_partial" hidden></div>
        <div class="sub" id="daily-estimate" hidden data-i18n="daily_estimate"></div>
        <div class="daily-scroll">
          <table class="grouped">
            <thead>
              <tr class="groups">
                <th></th>
                <th colSpan={2} data-i18n="daily_shares"></th>
                <th colSpan={2} class="g-home" data-i18n="grp_home">
                  Дом
                </th>
                <th colSpan={3} id="th-sun-group" class="g-sun" data-i18n="grp_sun">
                  Солнце
                </th>
                <th colSpan={3} class="g-batt" data-i18n="grp_battery">
                  Батарея
                </th>
                <th class="g-grid" data-i18n="grp_grid">
                  Сеть
                </th>
              </tr>
              <tr>
                <th data-i18n="th_day">День</th>
                <th data-i18n="th_autonomy" data-hint="hint_autonomy"></th>
                <th data-i18n="th_generation" data-hint="hint_generation"></th>
                <th class="e-home" data-i18n="th_consumption">
                  Потребление
                </th>
                <th class="e-import" data-i18n="th_from_grid">
                  Из сети
                </th>
                <th data-i18n="th_pv_plan" data-hint="hint_pv_plan">
                  Прогноз до восхода
                </th>
                <th
                  id="th-pv-solcast"
                  data-i18n="th_pv_solcast"
                  data-hint="hint_pv_solcast"
                  style="display:none"
                >
                  Solcast
                </th>
                <th class="e-solar" data-i18n="th_pv_fact" data-hint="hint_pv_fact">
                  Факт
                </th>
                <th data-i18n="th_curtailment_loss" data-hint="hint_curt_loss">
                  Не использовано
                </th>
                <th class="e-charge" data-i18n="th_batt_charge">
                  Заряд
                </th>
                <th class="e-discharge" data-i18n="th_batt_discharge">
                  Разряд
                </th>
                <th data-i18n="th_min_soc" data-hint="hint_min_soc">
                  Мин. заряд
                </th>
                <th data-i18n="th_grid_down" data-hint="hint_grid_down">
                  Без сети
                </th>
              </tr>
            </thead>
            <tbody id="daily"></tbody>
          </table>
        </div>
      </div>

      <div class="card full" id="array-energy">
        <h3 data-i18n="array_title"></h3>
        <div
          class="yield-tools"
          id="array-ranges"
          onClick={(event) => selectYieldRange((event.target as HTMLElement).dataset.range)}
        >
          <button
            type="button"
            class="secondary"
            data-range="today"
            data-i18n="array_today"
            aria-pressed="true"
          ></button>
          <button type="button" class="secondary" data-range="yesterday" data-i18n="array_yesterday"></button>
          <button type="button" class="secondary" data-range="7" data-i18n="array_week"></button>
          <button type="button" class="secondary" data-range="30" data-i18n="array_month"></button>
          <label class="muted">
            <span data-i18n="array_date"></span>{' '}
            <input
              type="date"
              id="array-date"
              onChange={(event) => selectYieldRange(event.currentTarget.value || 'today')}
            />
          </label>
        </div>
        <p class="sub" id="array-status" role="status"></p>
        <div id="array-results" hidden>
          <div class="yield-scroll" id="array-totals"></div>
          <div class="yield-tools">
            <button
              type="button"
              class="secondary"
              id="array-absolute"
              onClick={() => setYieldMode('absolute')}
              aria-pressed="true"
              data-i18n="array_abs"
            ></button>
            <button
              type="button"
              class="secondary"
              id="array-specific"
              onClick={() => setYieldMode('specific')}
              aria-pressed="false"
              data-i18n="array_spec"
            ></button>
          </div>
          <div id="array-chart" class="echart"></div>
          <div id="array-check"></div>
        </div>
      </div>

      <div class="card full">
        <h3 data-i18n="saved_title"></h3>
        <p class="sub" data-i18n="saved_note"></p>
        <div id="savings">
          <Savings />
        </div>
      </div>

      <div class="card full">
        <h3 data-i18n="history_title" data-hint="hint_history">
          Что аддон советовал по дням
        </h3>
        <div class="sub" data-i18n="history_explain" style="margin-bottom:6px">
          Нижний предел заряда — процент, ниже которого батарея не разряжается, чтобы остался запас на
          отключение.
        </div>
        <table>
          <thead>
            <tr>
              <th data-i18n="th_day">День</th>
              <th data-i18n="th_then">Стояло на инверторе</th>
              <th data-i18n="th_floor">Аддон советовал</th>
              <th data-i18n="th_delta">Изменение</th>
              <th data-i18n="th_reserve" data-hint="hint_reserve_kwh">
                Запас на отключение
              </th>
              <th data-i18n="th_raised_until" data-hint="hint_raised_until">
                Держать до
              </th>
            </tr>
          </thead>
          <tbody id="history"></tbody>
        </table>
      </div>
    </>
  );
}

export { History as Page };
export { EnergyStats } from './panel_energy';
export { readHistory } from './queries';
export { renderHistory, renderDaily, renderSavings } from './reports';
export { loadArrayEnergy, clearYield, translateYield } from './arrays';
