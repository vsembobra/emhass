import './Plan.css';
import { Rows, PlanFigures, loadSchedule, gridSchedule, journal } from './Indicators';

import { drawPlanDetails } from './planCards';
export function Plan() {
  return (
    <>
      <div class="notice" id="optimization-empty" data-i18n="no_data"></div>
      <div id="optimization-content" hidden>
        <div class="card full story" id="strategy" hidden>
          <div class="strategy-top">
            <div>
              <h2 id="strategy-title"></h2>
              <div class="sub" id="strategy-why"></div>
            </div>
            <div id="plan-range">
              <button type="button" data-span="24">
                24
              </button>
              <button type="button" data-span="48">
                48
              </button>
            </div>
          </div>
          <div id="strategy-values" class="figures">
            <PlanFigures />
          </div>
          <div id="strategy-chart" class="echart"></div>
          <div id="strategy-key"></div>
          <div class="strategy-bottom">
            <div id="schedule"></div>
            <div id="plan-cost"></div>
          </div>
        </div>
        <section class="card full" id="notice" aria-labelledby="why-title">
          <div class="why-heading">
            <h2 id="why-title" data-i18n="why_title"></h2>
            <span id="why-when" class="muted"></span>
          </div>
          <div id="why-alert" hidden></div>
          <div id="why-reasons"></div>
          <details id="noticefull">
            <summary data-i18n="plan_full">Полный отчёт</summary>
            <div id="noticetext"></div>
            <div id="noticefulltext" class="report-groups"></div>
          </details>
        </section>
        <div class="period" id="period"></div>
        <div class="card full">
          <h3 data-i18n="zones_title" data-hint="hint_zones">
            Зоны TOU инвертора
          </h3>
          <div class="sub" id="zones-note" style="margin-bottom:8px"></div>
          <div id="zone-track"></div>
          <div id="zone-detail" aria-live="polite"></div>
          <details>
            <summary data-i18n="all_zones"></summary>
            <table>
              <thead>
                <tr>
                  <th data-i18n="th_zone">Зона</th>
                  <th data-i18n="th_start">Старт</th>
                  <th data-i18n="th_cur_soc" data-hint="hint_cur_soc">
                    Сейчас в инверторе
                  </th>
                  <th data-i18n="th_zone_plan" data-hint="hint_zone_plan">
                    По плану
                  </th>
                  <th data-i18n="th_zone_charge" data-hint="hint_zone_charge">
                    Заряд из сети
                  </th>
                  <th data-i18n="th_why">Почему</th>
                </tr>
              </thead>
              <tbody id="zones"></tbody>
            </table>
          </details>
        </div>

        <div class="card full plan-advice" id="flexwrap" style="display:none">
          <h3 data-i18n="flex_title" data-hint="hint_flex">
            Переносимые нагрузки — когда включать
          </h3>
          <table>
            <thead>
              <tr>
                <th data-i18n="th_load">Нагрузка</th>
                <th data-i18n="th_window">Окно</th>
                <th data-i18n="th_on_sun">На солнце</th>
                <th data-i18n="th_from_curtailment" data-hint="hint_from_curt">
                  Из усечения
                </th>
              </tr>
            </thead>
            <tbody id="flex">
              <Rows source={loadSchedule} />
            </tbody>
          </table>
        </div>
        <div class="card full plan-advice" id="gcwrap" style="display:none">
          <h3 data-i18n="gc_title" data-hint="hint_gc">
            Заряд из сети по зонам
          </h3>
          <table>
            <thead>
              <tr>
                <th data-i18n="th_zone">Зона</th>
                <th data-i18n="th_now">Сейчас</th>
                <th data-i18n="th_needed">Нужно</th>
                <th data-i18n="th_why">Почему</th>
              </tr>
            </thead>
            <tbody id="gc">
              <Rows source={gridSchedule} />
            </tbody>
          </table>
        </div>

        <details class="card full" id="journal-card">
          <summary data-i18n="journal_title">Журнал команд инвертора</summary>
          <p class="sub" id="journal-info"></p>
          <div style="max-height:360px;overflow:auto">
            <table>
              <thead>
                <tr>
                  <th data-i18n="journal_time"></th>
                  <th data-i18n="journal_parameter"></th>
                  <th data-i18n="journal_change"></th>
                  <th data-i18n="th_why"></th>
                  <th data-i18n="journal_result"></th>
                </tr>
              </thead>
              <tbody id="journal-rows">
                <Rows source={journal} />
              </tbody>
            </table>
          </div>
        </details>
        <details class="plan-details" id="plan-details" onToggle={drawPlanDetails}>
          <summary data-i18n="plan_details">Подробности плана</summary>
          <div class="grid" style="margin-top:14px">
            <div class="card">
              <h3 data-i18n="card_rec">Рекомендуемый пол SOC</h3>
              <div class="big">
                <span id="rec">—</span>
                <span class="chip" id="delta"></span>
              </div>
              <div class="sub" id="curfloor"></div>
            </div>
            <div class="card">
              <h3 data-i18n="card_load">Нагрузка, 24 ч</h3>
              <div class="big" id="load">
                —
              </div>
              <div class="sub" id="loadband"></div>
            </div>
          </div>
          <div class="card full">
            <h3 data-i18n="floor_title" data-hint="hint_floor">
              Пол SOC по часам (плавающий)
            </h3>
            <div class="sub" id="floornote" style="margin-bottom:8px"></div>
            <div class="chart-tools">
              <button
                type="button"
                class="secondary"
                data-expand-chart="floorchart"
                aria-haspopup="dialog"
                data-i18n="chart_expand"
              >
                Развернуть
              </button>
            </div>
            <div class="echart" id="floorchart" style="height:190px"></div>
          </div>

          <div class="card full" id="optcard" style="display:none">
            <h3 data-i18n="opt_title" data-hint="hint_opt">
              Оптимальный план (MILP-оптимизатор)
            </h3>
            <div class="sub" id="optnote" style="margin-bottom:8px"></div>
            <div class="chart-tools">
              <button
                type="button"
                class="secondary"
                data-expand-chart="optchart"
                aria-haspopup="dialog"
                data-i18n="chart_expand"
              >
                Развернуть
              </button>
            </div>
            <div class="echart" id="optchart" style="height:210px"></div>
          </div>
        </details>
      </div>
    </>
  );
}

export { Plan as Page };
export * from './planCards';
