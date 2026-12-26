import { selectTab } from './navigation';
import { Battery, PowerFlow } from './Live';
export function Overview() {
  return (
    <>
      <div
        id="pv-start-notice"
        onClick={(event) => {
          if ((event.target as Element).closest('[data-open-arrays]'))
            selectTab('settings', true, 'pv-editor');
        }}
        class="bank-info"
        role="status"
        hidden
      ></div>

      <div class="notice" id="loading-now" data-i18n="loading_now"></div>
      <div id="empty-now" class="notice" hidden>
        <p data-i18n="empty_now">Первого плана ещё нет. Проверьте сенсоры в настройках и запустите расчёт.</p>
        <button
          class="secondary"
          onClick={() => {
            selectTab('settings');
          }}
          data-i18n="open_settings"
        >
          Открыть настройки
        </button>
      </div>
      <div id="content" style="display:none">
        <div class="grid overview">
          <article class="card answer tint-solar" id="card-solar">
            <svg class="scene" viewBox="0 0 150 125" preserveAspectRatio="xMaxYMid meet" aria-hidden="true">
              <defs>
                <radialGradient id="dawn">
                  <stop stop-color="#ffbc32" stop-opacity=".8" />
                  <stop offset="1" stop-color="#f79427" stop-opacity="0" />
                </radialGradient>
                <linearGradient id="disc" x2="0" y2="1">
                  <stop stop-color="#fff7b4" />
                  <stop offset="1" stop-color="#ffab24" />
                </linearGradient>
              </defs>
              <circle cx="88" cy="64" r="65" fill="url(#dawn)" />
              <circle cx="88" cy="64" r="25" fill="url(#disc)" />
              <path
                d="M32 56h28m-16-5h12m57 10h31m-25-5h10M52 29h10"
                stroke="#ffdc93"
                stroke-linecap="round"
                opacity=".6"
              />
              <path
                fill="currentColor"
                opacity=".23"
                d="M0 97 28 82 37 84 66 66 89 80 105 72 117 77 150 51V125H0Z"
              />
              <path
                fill="currentColor"
                opacity=".35"
                d="M0 112 51 87 62 92 88 78 95 81 128 64 150 76V125H0Z"
              />
              <path fill="#191e26" d="M0 123 72 94 94 99 150 74V125H0Z" />
            </svg>
            <h3>
              <span data-i18n="q_solar"></span>
              <button type="button" class="info" id="solar-info" hidden>
                ⓘ
              </button>
            </h3>
            <div class="big" id="solar-value">
              —
            </div>
            <div class="sub verdict" id="solar-now"></div>
            <div class="sub" id="solar-fixed"></div>
            <div class="sub" id="solar-band"></div>
          </article>
          <article class="card answer tint-battery" id="card-battery">
            <svg class="scene" viewBox="0 0 150 125" preserveAspectRatio="xMaxYMid meet" aria-hidden="true">
              <defs>
                <linearGradient id="cell">
                  <stop stop-color="#0c879f" />
                  <stop offset=".55" stop-color="#47d4f0" />
                  <stop offset="1" stop-color="#119ebd" />
                </linearGradient>
              </defs>
              <g transform="translate(87 64) skewY(-10)">
                <rect x="-9" y="-40" width="18" height="7" rx="3" fill="#7addee" />
                <rect
                  x="-24"
                  y="-35"
                  width="48"
                  height="71"
                  rx="9"
                  fill="#193e4b"
                  stroke="#7addee"
                  stroke-width="2"
                />
                <svg x="-19" y="-30" width="38" height="61">
                  <rect id="cell-level" width="38" height="100%" y="100%" rx="5" fill="url(#cell)" />
                </svg>
                <path d="M4-18-11 4h10l-3 14L12-5H2Z" fill="#e9fcff" />
              </g>
            </svg>
            <h3>
              <span data-i18n="overview_battery"></span>
              <button type="button" class="info" id="battery-info" hidden>
                ⓘ
              </button>
            </h3>
            <div class="big" id="battery-value">
              —
            </div>
            <div class="sub verdict" id="battery-energy"></div>
            <div class="meter" id="battery-meter" hidden>
              <i id="battery-fill"></i>
              <b id="battery-floor"></b>
              <b id="battery-plan" style="background:var(--text)"></b>
            </div>
            <div class="sub" id="battery-limits"></div>
          </article>
          <article class="card answer tint-outage" id="card-outage">
            <svg class="scene" viewBox="0 0 150 125" preserveAspectRatio="xMaxYMid meet" aria-hidden="true">
              <g transform="translate(87 63)" stroke="currentColor" fill="none">
                <circle r="47" opacity=".15" />
                <circle r="39" stroke-width="3" stroke-dasharray="1 5.126" opacity=".6" />
                <path
                  d="M0-29Q11-21 24-20V-4Q24 17 0 29Q-24 17-24-4V-20Q-11-21 0-29Z"
                  fill="currentColor"
                  fill-opacity=".25"
                  stroke-width="2"
                />
                <path
                  id="shield-mark"
                  d="M-10 0-3 7 11-8"
                  stroke-width="4"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                />
              </g>
            </svg>
            <h3>
              <span data-i18n="q_outage"></span>
              <button type="button" class="info" id="outage-info" hidden>
                ⓘ
              </button>
            </h3>
            <div class="big" id="outage-value">
              —
            </div>
            <div class="sub verdict" id="outage-status"></div>
            <div class="sub" id="outage-load"></div>
          </article>
          <article class="card answer tint-night" id="card-night">
            <svg class="scene" viewBox="0 0 150 125" preserveAspectRatio="xMaxYMid meet" aria-hidden="true">
              <path fill="#dfd1ff" d="M100 41a22 22 0 1 1-25-14 22 22 0 0 0 25 14" />
              <path
                fill="#f1eaff"
                d="m108 26 1.5 5 5 1.5-5 1.5-1.5 5-1.5-5-5-1.5 5-1.5zm-52 8 1 3 3 1-3 1-1 3-1-3-3-1 3-1z"
              />
              <g fill="#d9c9ff">
                <circle cx="66" cy="16" r="1" />
                <circle cx="123" cy="47" r="1.5" />
                <circle cx="42" cy="55" r="1" />
                <circle cx="94" cy="20" r="1" />
                <circle cx="103" cy="62" r="1" />
              </g>
              <path
                fill="currentColor"
                opacity=".23"
                d="M0 97 28 82 37 84 66 66 89 80 105 72 117 77 150 51V125H0Z"
              />
              <path
                fill="currentColor"
                opacity=".35"
                d="M0 112 51 87 62 92 88 78 95 81 128 64 150 76V125H0Z"
              />
              <path fill="#191e26" d="M0 123 72 94 94 99 150 74V125H0Z" />
            </svg>
            <h3>
              <span data-i18n="q_night"></span>
              <button type="button" class="info" id="night-info" hidden>
                ⓘ
              </button>
            </h3>
            <div class="big" id="night-value">
              —
            </div>
            <div class="sub verdict" id="night-why"></div>
            <div class="sub" id="night-when"></div>
          </article>
        </div>
      </div>
      <div id="tilt-message" class="sub" role="status"></div>
      <section class="card full" id="tilt-reminder" hidden aria-labelledby="tilt-heading">
        <h2 id="tilt-heading">
          <svg
            width="24"
            height="24"
            viewBox="0 0 24 24"
            stroke="currentColor"
            stroke-width="1.8"
            fill="none"
            stroke-linecap="round"
            aria-hidden="true"
          >
            <circle cx="12" cy="12" r="5" />
            <path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" />
          </svg>
          <span></span>
        </h2>
        <p class="sub"></p>
        <div class="tilt-items"></div>
        <div class="tilt-actions">
          <button type="button"></button>
          <label class="tilt-day">
            <span></span>
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="m4 6 4 4 4-4"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
                fill="none"
              />
            </svg>
            <input type="date" required />
          </label>
        </div>
      </section>
      <details class="card full" id="tilt-log" hidden>
        <summary></summary>
        <div></div>
      </details>
      <div id="overview-details" hidden>
        <div class="power-pair">
          <PowerFlow />
          <Battery />
        </div>
        <div id="load-control" class="card" hidden></div>
        <div class="energy">
          <div class="card" id="energy-card" hidden>
            <div class="energy-head">
              <h3 data-i18n="energy_today"></h3>
              <button
                onClick={() => {
                  selectTab('forecast', true);
                }}
                data-i18n="chart_more"
              ></button>
            </div>
            <div id="energy-totals"></div>
            <div id="energy-comparison" hidden></div>
            <div class="key energy-key">
              <span style="--dot:var(--actual-solar)" data-i18n="ser_actual"></span>
              <span class="planned" style="--dot:var(--sun)" data-i18n="ser_forecast"></span>
              <span style="--dot:var(--actual-soc)" data-i18n="ser_soc_actual"></span>
              <span class="planned" style="--dot:var(--planned-soc)" data-i18n="ser_soc_plan"></span>
              <span class="planned" data-i18n="reserve_line"></span>
            </div>
            <div class="echart" id="energy-chart"></div>
          </div>
          <div class="card">
            <h3 data-i18n="flow_title"></h3>
            <div id="solar-split"></div>
            <div id="solar-range" hidden></div>
          </div>
        </div>
        <section class="card full" id="risk" aria-labelledby="risk-title" hidden>
          <h2 class="risk-title">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M13.5 2 4 14h7l-.5 8L20 10h-7l.5-8Z" />
            </svg>
            <span id="risk-title" data-i18n="risk_title"></span>
          </h2>
          <div class="sub" id="risk-detail"></div>
          <div id="risk-windows" role="group" aria-labelledby="risk-title"></div>
          <div class="risk-body">
            <div class="risk-scale muted">
              <span id="risk-caption" data-i18n="risk_caption"></span>
              <span id="risk-max"></span>
            </div>
            <div id="risk-hours" role="group" aria-labelledby="risk-caption"></div>
            <div class="risk-ticks muted" aria-hidden="true">
              <span>00:00</span>
              <span>06:00</span>
              <span>12:00</span>
              <span>18:00</span>
              <span>24:00</span>
            </div>
          </div>
          <div id="risk-peak" aria-live="polite" aria-atomic="true"></div>
          <div class="sub" id="risk-reason"></div>
        </section>
        <div id="decision" class="decision" aria-live="polite"></div>
      </div>
    </>
  );
}
