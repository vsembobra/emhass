import './Settings.css';
import {
  addInverter,
  discoverySyncSave,
  filterSettings,
  jumpSettings,
  onOptionInput,
  renderDiscoveryPreview,
  saveDiscovery,
  saveEntities,
  saveOptions,
  searchEntities,
  setSidebarLink,
} from './editor';
export function Settings() {
  return (
    <>
      <div id="station-guide" hidden></div>
      <header id="guide-header"></header>
      <div id="guide-check"></div>
      <div class="settings-jump">
        <button
          type="button"
          onClick={() => {
            jumpSettings('pv-editor');
          }}
          data-i18n="jump_site"
        >
          Система
        </button>
        <button
          type="button"
          onClick={() => {
            jumpSettings('entscard');
          }}
          data-i18n="jump_sensors"
        >
          Датчики
        </button>
        <button
          type="button"
          onClick={() => {
            jumpSettings('optscard');
          }}
          data-i18n="jump_options"
        >
          Параметры
        </button>
      </div>
      <div class="settings-tools">
        <label class="settings-search">
          <span data-i18n="settings_search">Поиск настроек</span>
          <input
            id="settings-search"
            type="search"
            onInput={() => {
              filterSettings();
            }}
          />
        </label>
      </div>
      <p class="muted" data-i18n="settings_shared">
        Изменения сохраняются в общую конфигурацию аддона.
      </p>
      <div class="card full" id="addoncard" style="margin-bottom:14px" hidden>
        <h3 data-i18n="addon_title">Аддон в Home Assistant</h3>
        <label>
          <input
            type="checkbox"
            id="sidebar-link"
            onChange={(event) => {
              setSidebarLink(event.currentTarget);
            }}
          />{' '}
          <span data-i18n="sidebar_link">Ссылка в боковом меню Home Assistant</span>
        </label>
        <div class="sub" id="addon-instance"></div>
      </div>
      <div id="settings-no-results" class="notice" hidden data-i18n="settings_no_results">
        Настройки не найдены. Измените запрос.
      </div>
      <div
        id="pv-editor"
        class="card full"
        onInput={(event) => {
          if ((event.target as Element).matches('input:not([data-link]):not([data-soc])')) onOptionInput();
        }}
      ></div>
      <details class="card full" id="entscard" style="display:none;margin-bottom:14px">
        <summary style="cursor:pointer;list-style:none">
          <h3 style="display:inline">
            <span data-i18n="ents_title">Проверка и настройка сущностей</span>{' '}
            <span class="muted" id="entssummary" style="text-transform:none"></span>
            <button
              id="entsave"
              class="secondary"
              style="display:none;padding:3px 12px;font-size:12px;margin-left:10px"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                saveEntities();
              }}
              data-i18n="btn_save"
            >
              Сохранить
            </button>
          </h3>
        </summary>
        <div style="margin:10px 0">
          <button
            id="discover"
            class="secondary"
            onClick={() => {
              searchEntities();
            }}
            data-i18n="btn_discover"
          >
            Автоматический поиск
          </button>
          <button
            id="inverter-add"
            class="secondary"
            onClick={() => {
              addInverter();
            }}
            data-i18n="inv_add"
          >
            Добавить инвертор
          </button>
          <span class="muted" data-i18n="discovery_note">
            Поиск только по кнопке. Выберите один или несколько инверторов на одной батарее и проверьте
            значения перед сохранением.
          </span>
          <div id="discovery-status" class="sub" role="status"></div>
          <div id="discovery-preview" hidden>
            <label id="discovery-single">
              <span data-i18n="discovery_device">Инвертор</span>{' '}
              <select
                id="discovery-device"
                onChange={() => {
                  renderDiscoveryPreview();
                }}
              ></select>
            </label>
            <div id="discovery-multi" hidden>
              <div id="discovery-list"></div>
              <label>
                <span data-i18n="discovery_topology">Схема</span>{' '}
                <select
                  id="discovery-topology"
                  onChange={() => {
                    renderDiscoveryPreview();
                  }}
                >
                  <option value="parallel" data-i18n="discovery_parallel">
                    Параллельно
                  </option>
                  <option value="independent" data-i18n="discovery_independent">
                    Независимо
                  </option>
                </select>
              </label>
              <div class="sub" data-i18n="discovery_topology_note">
                Параллельно — настройки меняются на мастере и применяются к обоим; независимо — аддон пишет в
                каждый.
              </div>
              <div class="sub" id="discovery-shared-warning" hidden style="color: var(--warn)">
                <div id="discovery-separate-text"></div>
                <label>
                  <input
                    type="checkbox"
                    id="discovery-separate-ok"
                    onChange={() => {
                      discoverySyncSave();
                    }}
                  />{' '}
                  <span data-i18n="discovery_separate_ok">Сохранить всё равно — батарея у них общая</span>
                </label>
              </div>
            </div>
            <table>
              <tbody id="discovery-values"></tbody>
            </table>
            <div class="sub" id="discovery-warnings" role="alert" style="color: var(--warn)" hidden></div>
            <button
              id="discovery-save"
              onClick={() => {
                saveDiscovery();
              }}
              disabled
              data-i18n="discovery_save"
            >
              Сохранить найденные настройки
            </button>
          </div>
        </div>
        <table>
          <thead>
            <tr>
              <th data-i18n="th_param">Параметр</th>
              <th data-i18n="th_entity">Сущность</th>
              <th data-i18n="th_value">Значение</th>
              <th data-i18n="th_status">Статус</th>
            </tr>
          </thead>
          <tbody id="ents"></tbody>
        </table>
      </details>
      <details open class="card full" id="optscard" style="margin-bottom:14px">
        <summary style="cursor:pointer;list-style:none">
          <h3 style="display:inline">
            <span data-i18n="opts_title">Настройки аддона</span>{' '}
            <span class="muted" style="text-transform:none" data-i18n="opts_note">
              — то же, что на странице конфигурации аддона, с подсказками
            </span>
            <button
              id="optssave"
              class="secondary"
              style="display:none;padding:3px 12px;font-size:12px;margin-left:10px"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                saveOptions();
              }}
              data-i18n="btn_save"
            >
              Сохранить
            </button>
          </h3>
        </summary>
        <div id="opts"></div>
      </details>

      <div id="guide-footer"></div>
    </>
  );
}

export { Settings as Page };
export * from './editor';
