import styles from './Battery.module.css';
import { selectTab } from './navigation';
import { battery, readings, totals, type PortReading } from './readings';
function wire(port?: PortReading) {
  return {
    class: (port?.moving ? 'moving ' : '') + (port?.reverse ? 'reverse' : ''),
    style: { '--duration': port?.duration },
  };
}
function Port({ value }: { value?: PortReading }) {
  return (
    <b title={value?.title} data-arrow={value?.arrow}>
      {value?.text ?? '—'}
      {value?.unit && <small> {value.unit}</small>}
    </b>
  );
}
export function Battery() {
  const g = battery.value;
  return (
    <div class="card full battery-gauge">
      <h3>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M6 5h12v16H6zM9 2h6M13 9l-3 4h4l-3 4" />
        </svg>
        <span id="soc-title">{g.title}</span>
        <button
          type="button"
          data-i18n="tab_plan"
          onClick={() => {
            selectTab('optimization', true);
          }}
        ></button>
      </h3>
      <div class={styles.ring}>
        <svg viewBox="0 0 240 240" aria-hidden="true">
          <circle cx="120" cy="120" r="93" />
          <circle
            id="soc-arc"
            cx="120"
            cy="120"
            r="93"
            transform="rotate(-90 120 120)"
            pathLength="100"
            stroke-dasharray={g.arc}
            style={{ visibility: g.visible ? 'visible' : 'hidden' }}
          />
        </svg>
        <div>
          <b id="soc-pct">{g.pct}</b>
          <span id="soc-energy">{g.energy}</span>
          <span id="soc-power">{g.power}</span>
        </div>
      </div>
      <div class={styles.info}>
        <div>
          <span id="soc-floor">{g.floor}</span>
          <b id="soc-above">{g.above}</b>
          <span id="soc-min">{g.min}</span>
        </div>
        <div>
          <span id="soc-offgrid">{g.offgrid}</span>
          <b id="soc-duration">{g.duration}</b>
          <span id="soc-load">{g.load}</span>
        </div>
      </div>
    </div>
  );
}
export function PowerFlow() {
  const reading = readings.value;
  return (
    <div class="card full power-card">
      <div class="power-head">
        <h3 data-i18n="power_title"></h3>
        <span id="power-time" class={reading.active ? 'active' : ''}>
          {reading.time}
        </span>
        <button
          id="stats-open"
          class="secondary"
          data-i18n="energy_stats"
          onClick={() => {
            selectTab('history', true, 'stats');
          }}
        ></button>
      </div>
      <div class="power-caption" data-i18n="power_caption"></div>
      <div class="power-map">
        <div class={'power-node' + (reading.solar?.outage ? ' grid-off' : '')} data-port="solar">
          <div class="power-top">
            <div>
              <span data-i18n="power_solar"></span>
              <Port value={reading.solar} />
            </div>
            <svg viewBox="0 0 64 64" aria-hidden="true">
              <circle cx="41" cy="18" r="10" fill="currentColor" fill-opacity=".2" />
              <path d="M41 2v3m16 13h-3M25 18h3m2-11 2 2m20-2-2 2m3 20-2-2" />
              <path d="M11 24h38l9 24H2Z" fill="#443924" />
              <path d="M8 32h43M5 40h49M24 24l-3 24m16-24 3 24M27 48v8m7-8v8m-15 0h23" />
            </svg>
          </div>
          <div class="power-totals">
            <div class="power-row">
              <span data-i18n="total_solar"></span>
              <strong>
                <span data-total="solar">{totals.value.solar ?? '—'}</span>{' '}
                <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
        <div class="power-links" aria-hidden="true">
          <svg viewBox="0 0 400 200" preserveAspectRatio="none">
            <g data-port="solar" {...wire(reading.solar)}>
              <path pathLength="104" d="M0 50H105C150 50 125 100 180 100H200" />
              <path class="signal" pathLength="104" d="M0 50H105C150 50 125 100 180 100H200" />
            </g>
            <g data-port="home" {...wire(reading.home)}>
              <path pathLength="104" d="M400 50H295C250 50 275 100 220 100H200" />
              <path class="signal" pathLength="104" d="M400 50H295C250 50 275 100 220 100H200" />
            </g>
            <g data-port="grid" {...wire(reading.grid)}>
              <path pathLength="104" d="M0 150H105C150 150 125 100 180 100H200" />
              <path class="signal" pathLength="104" d="M0 150H105C150 150 125 100 180 100H200" />
            </g>
            <g data-port="battery" {...wire(reading.battery)}>
              <path pathLength="104" d="M400 150H295C250 150 275 100 220 100H200" />
              <path class="signal" pathLength="104" d="M400 150H295C250 150 275 100 220 100H200" />
            </g>
          </svg>
          <div class="power-hub">
            <svg viewBox="0 0 32 40">
              <path d="M19 1 3 23h11l-2 16 17-23H18Z" />
            </svg>
          </div>
        </div>
        <div class="power-node right" data-port="home">
          <div class="power-top">
            <div>
              <span data-i18n="power_home"></span>
              <Port value={reading.home} />
            </div>
            <svg viewBox="0 0 64 64" aria-hidden="true">
              <path d="M10 28v27h44V28L32 9Z" fill="currentColor" fill-opacity=".1" />
              <path d="M3 30 32 5l29 25M45 15V8h7v13M17 55V35h12v20m7-25h11v12H36Z" />
              <path d="M38 32h7v8h-7z" fill="currentColor" stroke="none" />
            </svg>
          </div>
          <div class="power-totals">
            <div class="power-row">
              <span data-i18n="total_home"></span>
              <strong>
                <span data-total="home">{totals.value.home ?? '—'}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
        <div class={'power-node' + (reading.grid?.outage ? ' grid-off' : '')} data-port="grid">
          <div class="power-top">
            <div>
              <span data-i18n="power_grid"></span>
              <Port value={reading.grid} />
            </div>
            <svg viewBox="0 0 64 64" aria-hidden="true">
              <path d="M15 59 29 8h6l14 51M17 52l24-20-14-13m20 33L23 32l14-13M13 59h38M25 18h14M21 30h22" />
              <path d="M29 10 9 21h46L35 10M24 24 4 35h56L40 24M10 21v6m44-6v6M5 35v6m54-6v6" />
              <g class="grid-slash">
                <path d="M6 6L58 58" />
                <path d="M6 6L58 58" />
              </g>
            </svg>
          </div>
          <div class="power-totals">
            <div class="power-row">
              <span data-i18n="total_import"></span>
              <strong>
                <span data-total="import">{totals.value.import ?? '—'}</span>{' '}
                <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
            <div class="power-row">
              <span data-i18n="total_export"></span>
              <strong>
                <span data-total="export">{totals.value.export ?? '—'}</span>{' '}
                <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
        <div class="power-node right" data-port="battery">
          <div class="power-top">
            <div>
              <span data-i18n="power_battery"></span>
              <span id="power-soc">{reading.soc}</span>
              <Port value={reading.battery} />
            </div>
            <svg viewBox="0 0 64 64" aria-hidden="true">
              <rect x="13" y="9" width="38" height="49" rx="6" fill="currentColor" fill-opacity=".12" />
              <path d="M25 8V4h14v4M20 49h24M20 53h24" />
              <path d="m35 15-12 16h8l-2 11 12-17h-8Z" fill="currentColor" />
            </svg>
          </div>
          <div class="power-totals">
            <div class="power-row">
              <span data-i18n="total_charge"></span>
              <strong>
                <span data-total="charge">{totals.value.charge ?? '—'}</span>{' '}
                <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
            <div class="power-row">
              <span data-i18n="total_discharge"></span>
              <strong>
                <span data-total="discharge">{totals.value.discharge ?? '—'}</span>{' '}
                <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
      </div>
      <div id="power-split" hidden={!reading.split}>
        {reading.split && (
          <>
            <span>
              UPS <b>{reading.split.ups}</b>
            </span>
            <span>
              {reading.split.label} <b>{reading.split.other}</b>
            </span>
            {reading.split.note && <span>{reading.split.note}</span>}
          </>
        )}
      </div>
      <div
        id="totals-partial"
        class="power-caption"
        data-i18n="totals_partial"
        hidden={!totals.value.partial}
      ></div>
    </div>
  );
}
