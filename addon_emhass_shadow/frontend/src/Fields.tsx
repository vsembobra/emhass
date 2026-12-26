import { render, type ComponentChildren } from 'preact';
import { LANG, copyFor as tr, pick, t, unit } from './messages';

interface Field {
  key: string;
  type: string;
  label: string;
  hint?: string;
  source?: string;
  unit?: string;
  value?: string | number | boolean | Load[];
  choices?: string[];
  choice_labels?: Record<string, string>;
  choice_labels_en?: Record<string, string>;
  is_set?: boolean;
  min?: number;
  max?: number;
  step?: number;
  effective?: string | number;
}
interface Group {
  title: string;
  items: Field[];
}
interface Check {
  key?: string;
  plain?: boolean;
  short?: string;
  inverter_index?: number;
  status: string;
  state?: string | number;
  entity?: string;
  source?: string;
}
type Load = Record<string, string | number>;
interface NewInverter {
  name: string;
  index: number;
  fields: string[][];
}
const arrayKeys = new Set([
  'capacity_kwh',
  'panel_name',
  'panel_mppt',
  'panel_start',
  'pv_history',
  'panel_inverter',
  'panel_kwp',
  'panel_azimuth_deg',
  'panel_tilt_deg',
  'panel_tilt_schedule',
  'extra_pv_arrays',
]);
const picker = {
  'data-entity-picker': '',
  autocomplete: 'off',
  autocapitalize: 'none',
  spellcheck: false,
} as const;

// Recreate editor controls only on setup, cancellation or language changes.
// The editor captures drafts before this call, then restores them synchronously.
function replaceFields(id: string, children: ComponentChildren) {
  const element = document.getElementById(id)!;
  render(null, element);
  render(<>{children}</>, element);
}

function Source({ source }: { source?: string }) {
  return source && !['manual', 'default'].includes(source) ? (
    <span class="autotag">{t('autotag', { v: source })}</span>
  ) : null;
}
function Help({ hint, entity = false }: { hint: string; entity?: boolean }) {
  return (
    <details class={'opthint ' + (entity ? 'ent ' : '') + 'setting-help'}>
      <summary>{t('setting_help')}</summary>
      <div>{hint}</div>
    </details>
  );
}
function NewRows({ name, index, fields }: NewInverter) {
  return (
    <>
      <tr class="entitygroup inverter">
        <th colSpan={4}>
          {t('inv_new')} <span class="muted">{t('inv_new_note')}</span>{' '}
          <button type="button" class="secondary" data-click="returnToArrays">
            ↑ {tr('К массивам', 'Back to arrays')}
          </button>
        </th>
      </tr>
      {fields.map(([key, labelKey]) => (
        <tr key={key} data-search={(t(labelKey) + ' ' + key).toLocaleLowerCase()}>
          <td>{t(labelKey)}</td>
          <td>
            <input
              class="entinput"
              {...(key === 'name'
                ? { 'data-new-name': '', required: true }
                : key.startsWith('entity_')
                  ? picker
                  : {})}
              aria-label={t(labelKey)}
              data-key={'extra_inverters.' + index + '.' + key}
              data-original=""
              value={key === 'name' ? name : ''}
              data-input="onEntityInput"
            />
          </td>
          <td>—</td>
          <td />
        </tr>
      ))}
    </>
  );
}
export function mountEntities(checks: Check[], labels: Record<string, string[]>, extra?: NewInverter) {
  function rows(checks: Check[]) {
    let previous: string | undefined;
    return checks.map((c) => {
      const group = pick(c, 'group') || t('entities_other'),
        heading = previous !== group;
      previous = group;
      const [text, color] = labels[c.status] || [c.status, 'var(--muted)'];
      const label = pick(c, 'label'),
        hint = pick(c, 'hint');
      return (
        <>
          {heading && (
            <tr class={'entitygroup' + (c.short ? ' inverter' : '')}>
              <th colSpan={4}>
                {group}
                {c.inverter_index != null && c.inverter_index > 0 && (
                  <>
                    {' '}
                    <button
                      type="button"
                      class="secondary inverter-remove"
                      data-click="removeInverter"
                      data-index={c.inverter_index - 1}
                      data-name={group}
                    >
                      {t('inv_remove')}
                    </button>
                  </>
                )}
              </th>
            </tr>
          )}
          <tr data-search={[label, c.key, c.entity, hint, group].join(' ').toLocaleLowerCase()}>
            <td>
              {pick(c, 'short') || label}
              {hint && <Help hint={hint} entity />}
            </td>
            <td>
              {c.key ? (
                <input
                  class="entinput"
                  {...(c.plain ? {} : picker)}
                  aria-label={label}
                  data-key={c.key}
                  data-original={c.entity || ''}
                  value={c.entity || ''}
                  data-input="onEntityInput"
                  placeholder={c.plain ? '' : t('ent_placeholder')}
                />
              ) : (
                <span class="muted">{c.entity || '—'}</span>
              )}
              <Source source={c.source} />
            </td>
            <td>{c.state == null || c.state === '' ? '—' : c.state}</td>
            <td style={{ color }}>{c.plain && c.status === 'ok' ? '' : text}</td>
          </tr>
        </>
      );
    });
  }
  replaceFields(
    'ents',
    <>
      {rows(checks.filter((c) => c.short))}
      {extra && <NewRows {...extra} />}
      {rows(checks.filter((c) => !c.short))}
    </>,
  );
}

function LoadRow({ load }: { load: Load }) {
  function field(
    key: string,
    label: string,
    min?: number,
    max?: number,
    placeholder?: string,
    step?: string,
  ) {
    return (
      <label>
        <span>{label}</span>
        <input
          class="loadinput"
          data-field={key}
          type={min == null ? 'text' : 'number'}
          value={load[key] ?? ''}
          min={min}
          max={max}
          step={step}
          placeholder={placeholder}
          data-input="onOptionInput"
        />
      </label>
    );
  }
  return (
    <div class="flexload-row">
      {field('name', t('load_name'))}
      {field('power_kw', t('load_power'), 0.1, 30, undefined, 'any')}
      {field('hours', t('load_hours'), 0.5, 12, undefined, 'any')}
      {field('window', t('load_window'), undefined, undefined, '09:00-17:00')}
      <button type="button" class="secondary" data-click="removeFlexibleLoad">
        {t('load_remove')}
      </button>
      <div class="load-controls">
        <label>
          {tr('Режим', 'Mode')}
          <select
            class="loadinput"
            data-field="mode"
            data-change="onOptionInput"
            value={load.mode || 'recommend'}
          >
            <option value="recommend">{tr('Рекомендация', 'Advice')}</option>
            <option value="observe">{tr('Наблюдение', 'Observe')}</option>
            <option value="surplus">{tr('Авто · по мощности', 'Auto · live power')}</option>
            <option value="schedule">{tr('Авто · по плану', 'Auto · plan')}</option>
          </select>
        </label>
        {field('entity', tr('Сущность HA', 'HA entity'), undefined, undefined, 'switch.* / climate.*')}
        {field('min_soc', tr('Мин. заряд, %', 'Min. SOC, %'), 0, 100, '60', 'any')}
        {field('battery_kwh', tr('АКБ в сутки, кВт·ч', 'Daily battery, kWh'), 0, 100, '1', 'any')}
        {field('delay_s', tr('До пуска, с', 'Start delay, s'), 30, 1800, '180')}
        {field('cooldown_s', tr('Пауза, с', 'Cooldown, s'), 60, 7200, '900')}
        <span class="auto-note">
          {tr(
            'После сохранения аддон сможет включать и выключать этот прибор, даже если запись в инвертор отключена.',
            'Saving allows the add-on to start and stop this appliance even when inverter writes are off.',
          )}
        </span>
      </div>
    </div>
  );
}
export function mountLoads(loads: Load[]) {
  replaceFields(
    'flexible-load-rows',
    loads.map((load) => <LoadRow load={load} />),
  );
}

function Input({ item }: { item: Field }) {
  const { key, type, value } = item;
  const attrs = { id: 'opt-' + key, class: 'optinput', 'data-key': key, 'data-type': type };
  if (type === 'loads')
    return (
      <div {...attrs} role="group" aria-labelledby={'label-opt-' + key} data-original={JSON.stringify(value)}>
        <div id="flexible-load-rows" />
        <button type="button" class="secondary" data-click="addFlexibleLoad">
          {t('load_add')}
        </button>
      </div>
    );
  if (type === 'bool')
    return (
      <input
        type="checkbox"
        {...attrs}
        checked={!!value}
        data-original={value ? '1' : '0'}
        data-change="onOptionInput"
      />
    );
  if (type === 'secret')
    return (
      <input
        type="password"
        autocomplete="new-password"
        {...attrs}
        value=""
        data-original=""
        placeholder={item.is_set ? t('secret_set') : undefined}
        data-input="onOptionInput"
      />
    );
  const original = String(value ?? '');
  if (type === 'select') {
    const labels = (LANG === 'en' && item.choice_labels_en) || item.choice_labels;
    return (
      <select {...attrs} value={original} data-original={original} data-change="onOptionInput">
        {item.choices?.map((c) => (
          <option key={c} value={c}>
            {labels?.[c] || t('choice_' + c)}
          </option>
        ))}
      </select>
    );
  }
  const numeric = type === 'float' || type === 'int';
  return (
    <input
      {...attrs}
      type={numeric ? 'number' : 'text'}
      {...(numeric ? { min: item.min, max: item.max, step: item.step || 1 } : {})}
      value={original}
      data-original={original}
      placeholder={type === 'time' ? t('time_placeholder') : undefined}
      data-input="onOptionInput"
    />
  );
}
function OptionRow({ item, title }: { item: Field; title: string }) {
  const label = pick(item, 'label'),
    hint = pick(item, 'hint'),
    suffix = item.unit ? ' ' + unit(item.unit) : '';
  const effective =
    typeof item.effective === 'number'
      ? item.effective.toLocaleString(LANG === 'en' ? 'en-US' : 'ru-RU', { maximumFractionDigits: 3 })
      : item.effective;
  return (
    <div class="optrow" data-search={[item.key, label, hint, title].join(' ').toLocaleLowerCase()}>
      {item.type === 'loads' ? (
        <div class="optlabel" id={'label-opt-' + item.key}>
          {label}
        </div>
      ) : (
        <label class="optlabel" for={'opt-' + item.key}>
          {label}
        </label>
      )}
      <div>
        <Input item={item} />
        {suffix && (
          <>
            {' '}
            <span class="muted">{suffix.trim()}</span>
          </>
        )}
        <Source source={item.source} />
        {effective != null && (
          <div class="muted opteffective">{t('opt_effective', { v: effective + suffix })}</div>
        )}
      </div>
      <Help hint={hint} />
    </div>
  );
}
export function mountOptions(groups: Group[], expanded: Set<string>) {
  replaceFields(
    'opts',
    groups.map((group, i) => {
      const title = pick(group, 'title');
      return (
        <details class="optgroup" data-group={i} open={expanded.has(String(i))}>
          <summary>
            {title}
            <small />
          </summary>
          {group.items
            .filter((item) => !arrayKeys.has(item.key))
            .map((item) => (
              <OptionRow key={item.key} item={item} title={title} />
            ))}
        </details>
      );
    }),
  );
  const loads = groups.flatMap((g) => g.items).find((i) => i.type === 'loads')?.value;
  if (Array.isArray(loads)) mountLoads(loads);
}
