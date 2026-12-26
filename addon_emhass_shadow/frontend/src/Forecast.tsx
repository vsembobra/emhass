import './Forecast.css';
import { SolarSummary } from './Indicators';
import { stepDay } from './runtime';

export function Forecast() {
  return (
    <>
      <div class="notice" id="forecast-empty" data-i18n="no_data"></div>
      <div class="card full" id="daycard" style="display:none">
        <div class="day-toolbar">
          <h3 data-i18n="day_title" data-hint="hint_day"></h3>
          <div class="chart-range daynav" role="group" aria-label="Day">
            <button
              type="button"
              class="secondary"
              id="day-prev"
              onClick={() => {
                stepDay(-1);
              }}
            >
              ‹
            </button>
            <b id="day-label" aria-live="polite"></b>
            <button
              type="button"
              class="secondary"
              id="day-next"
              onClick={() => {
                stepDay(1);
              }}
            >
              ›
            </button>
          </div>
          <button
            type="button"
            class="secondary"
            data-expand-chart="daychart0"
            aria-haspopup="dialog"
            data-i18n="chart_expand"
          ></button>
        </div>
        <div id="sun-story" class="story">
          <div class="story-top">
            <div id="sun-summary">
              <SolarSummary />
            </div>
          </div>
          <div id="sun-window"></div>
          <div id="hour-scroll" tabIndex={0} role="region" aria-labelledby="day-label">
            <div id="hour-scale">
              <div id="hour-axis" aria-hidden="true"></div>
              <div id="sun-curve" class="echart"></div>
              <div id="hour-track"></div>
            </div>
          </div>
        </div>
        <div class="dayhead" id="dayhead0"></div>
        <div id="layer-controls">
          <button
            id="toggle-layers"
            class="secondary"
            aria-controls="day-layers"
            aria-expanded="false"
            data-i18n="chart_layers"
          ></button>
          <div id="day-layers"></div>
        </div>
        <div class="echart" id="daychart0"></div>
        <div class="sub daylegend">
          <span id="legendhatch">
            <i class="hatch"></i>
            <span data-i18n="day_hatch_legend">
              штриховка — урезано: батарея была полной, панели могли больше
            </span>
          </span>
          <span id="legendcheap" style="display:none">
            <i style="background:var(--cheap-key)"></i>
            <span data-i18n="day_cheap_legend">голубой фон — дешёвый тариф</span>
          </span>
          <span id="legendoutage" style="display:none">
            <i style="background:var(--outage-key)"></i>
            <span data-i18n="day_outage_legend">красный фон — отключение сети</span>
          </span>
          <span class="muted" data-i18n="day_legend_note">
            Нажмите на слой, чтобы скрыть его. Для масштаба используйте Ctrl и колесо или жест двумя пальцами.
          </span>
        </div>
        <div class="sub" id="daynote"></div>
      </div>

      <div id="shade-map" class="card full" hidden></div>
      <div id="pv-sources" class="card full" hidden></div>
    </>
  );
}

export { Forecast as Page };
export {
  drawDay,
  dayOption,
  drawHourAxis,
  positionHours,
  renderPvSources,
  renderSunStory,
} from './forecastCharts';
export { loadShadeMap, clearShade, translateShade } from './shade';
