import { useComputed } from '@preact/signals';
import styles from './Battery.module.css';
import { selectTab } from './navigation';
import {
  active,
  battery,
  gridOff,
  ports,
  soc,
  splitLoad,
  timestamp,
  totals,
  type PortName,
} from './readings';

function Wire({ name, path }: { name: PortName; path: string }) {
  const motion = useComputed(() => {
    const port = ports[name].value;
    return (port?.moving ? 'moving ' : '') + (port?.reverse ? 'reverse' : '');
  });
  const duration = useComputed(() => ports[name].value?.duration);
  return (
    <g data-port={name} class={motion.value} style={{ '--duration': duration.value }}>
      <path pathLength="104" d={path} />
      <path class="signal" pathLength="104" d={path} />
    </g>
  );
}

function Port({ name }: { name: PortName }) {
  const value = ports[name].value;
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
function Split() {
  const split = splitLoad.value;
  return (
    <div id="power-split" hidden={!split}>
      {split && (
        <>
          <span>
            UPS <b>{split.ups}</b>
          </span>
          <span>
            {split.label} <b>{split.other}</b>
          </span>
          {split.note && <span>{split.note}</span>}
        </>
      )}
    </div>
  );
}

export function PowerFlow() {
  return (
    <div class="card full power-card">
      <div class="power-head">
        <h3 data-i18n="power_title"></h3>
        <span id="power-time" class={active.value ? 'active' : ''}>
          {timestamp}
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
        <div class="power-node" data-port="solar">
          <div class="power-top">
            <div>
              <span data-i18n="power_solar"></span>
              <Port name="solar" />
            </div>
            <svg viewBox="0 0 64 64" aria-hidden="true">
              <circle cx="41" cy="18" r="10" fill="currentColor" fill-opacity=".2" />
              <path d="M41 2v3m16 13h-3M25 18h3m2-11 2 2m20-2-2 2m3 20-2-2" />
              <path d="M11 24h38l9 24H2Z" fill="var(--solar-panel)" />
              <path d="M8 32h43M5 40h49M24 24l-3 24m16-24 3 24M27 48v8m7-8v8m-15 0h23" />
            </svg>
          </div>
          <div class="power-totals">
            <div class="power-row">
              <span data-i18n="total_solar"></span>
              <strong>
                <span data-total="solar">{totals.solar}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
        <div class="power-links" aria-hidden="true">
          <svg viewBox="0 0 400 200" preserveAspectRatio="none">
            <Wire name="solar" path="M0 50H105C150 50 125 100 180 100H200" />
            <Wire name="home" path="M400 50H295C250 50 275 100 220 100H200" />
            <Wire name="grid" path="M0 150H105C150 150 125 100 180 100H200" />
            <Wire name="battery" path="M400 150H295C250 150 275 100 220 100H200" />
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
              <Port name="home" />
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
                <span data-total="home">{totals.home}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
        <div class={'power-node' + (gridOff.value ? ' grid-off' : '')} data-port="grid">
          <div class="power-top">
            <div>
              <span data-i18n="power_grid"></span>
              <Port name="grid" />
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
                <span data-total="import">{totals.import}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
            <div class="power-row">
              <span data-i18n="total_export"></span>
              <strong>
                <span data-total="export">{totals.export}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
        <div class="power-node right" data-port="battery">
          <div class="power-top">
            <div>
              <span data-i18n="power_battery"></span>
              <span id="power-soc">{soc}</span>
              <Port name="battery" />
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
                <span data-total="charge">{totals.charge}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
            <div class="power-row">
              <span data-i18n="total_discharge"></span>
              <strong>
                <span data-total="discharge">{totals.discharge}</span> <small data-i18n="unit_kwh"></small>
              </strong>
            </div>
          </div>
        </div>
      </div>
      <Split />
      <div
        id="totals-partial"
        class="power-caption"
        data-i18n="totals_partial"
        hidden={!totals.partial.value}
      ></div>
    </div>
  );
}
