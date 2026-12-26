import { Health, Notices } from './Indicators';
import { load, recalc, switchLang, start, activateTab } from './runtime';
import { Overview } from './Overview';
import { Navigation, Panels, views } from './navigation';
import { useLayoutEffect } from 'preact/hooks';

export function App() {
  useLayoutEffect(start, []);
  return (
    <>
      {' '}
      <div id="entity-picker" role="listbox" hidden></div>
      <header>
        <h1>
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <path d="M3 19h26M7 24h18m-13 5h8M8 19a8 8 0 0 1 16 0M16 3v4M5 8l3 3m19-3-3 3M2 14l2 1m26-1-2 1" />
          </svg>{' '}
          <span data-i18n="title">Solar Reserve</span>
        </h1>
        <span class="badge" id="modebadge"></span>
        <button
          id="refresh"
          onClick={() => {
            recalc();
          }}
          data-i18n="btn_recalc"
        >
          Пересчитать сейчас
        </button>
        <button
          id="langbtn"
          class="secondary"
          onClick={() => {
            switchLang();
          }}
        >
          EN
        </button>
      </header>
      <Navigation />
      <Health />
      <div id="connection-notice" class="notice error" role="status" hidden>
        <span></span>
        <button
          type="button"
          class="secondary"
          onClick={() => {
            load();
          }}
          data-i18n="retry_connection"
        ></button>
      </div>
      <Notices />
      <Panels activate={activateTab}>
        <Overview />
      </Panels>
      <dialog id="pv-change" class="card" aria-labelledby="pv-change-title"></dialog>
      <dialog id="chart-dialog" class="chart-dialog" aria-labelledby="chart-dialog-title">
        <div class="chart-dialog-head">
          <h2 id="chart-dialog-title"></h2>
          <button type="button" id="chart-close" class="secondary" autofocus data-i18n="chart_close">
            Закрыть ✕
          </button>
        </div>
      </dialog>
      <div id="savebar" class="savebar" hidden role="status">
        <span data-i18n="settings_unsaved">Есть несохранённые изменения</span>
        <button
          id="settings-error"
          type="button"
          hidden
          onClick={() => {
            views.settings?.focusSettingError();
          }}
        ></button>
        <button
          id="save-settings"
          onClick={() => {
            views.settings?.saveSettings();
          }}
          data-i18n="btn_save"
        >
          Сохранить
        </button>
        <button
          id="cancel-settings"
          class="secondary"
          onClick={() => {
            views.settings?.cancelSettings();
          }}
          data-i18n="btn_cancel"
        >
          Отменить
        </button>
      </div>{' '}
    </>
  );
}
