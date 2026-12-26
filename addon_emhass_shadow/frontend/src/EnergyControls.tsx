import { render } from 'preact';
import { signal } from '@preact/signals';
import { copyFor as tr, t } from './messages';

type Metric = { tone: string; label: string; amount: string; unit: string; below: string };
type Fact = { label: string; value: string; extra?: string; amount?: string };
export const energyTotals = signal<Metric[]>([]);
export const energySummary = signal<Fact[]>([]);
export const comparison = signal('');
export function Totals() {
  return (
    <>
      {energyTotals.value.map((m) => (
        <div style={{ '--tone': m.tone }}>
          <span>{m.label}</span>
          <b>{m.amount}</b> <small>{m.unit}</small>
          <br />
          <small>{m.below}</small>
        </div>
      ))}
    </>
  );
}
export function Summary() {
  return (
    <>
      {energySummary.value.map((f) => (
        <span>
          {f.label} <b>{f.value}</b>
          {f.extra && (
            <>
              {' '}
              · {f.extra} <b>{f.amount}</b>
            </>
          )}
        </span>
      ))}
    </>
  );
}

export function buttons(
  element: HTMLElement,
  items: Record<string, string>,
  selected: string,
  action: (key: string) => void,
  disabled?: string,
) {
  render(
    <>
      {Object.entries(items).map(([key, label]) => (
        <button
          type="button"
          key={key}
          data-key={key}
          aria-pressed={key === selected}
          disabled={disabled === key}
          onClick={() => action(key)}
        >
          {label}
        </button>
      ))}
      {element.id === 'stats-views' && <small>{comparison}</small>}
    </>,
    element,
  );
}

type Calendar = {
  period: string;
  anchor: string;
  end: string;
  data: { today: string; back: string; next?: string };
  choose: (start: string, end?: string) => void;
};
function Dates({ period, anchor, end, data, choose }: Calendar) {
  if (period === 'custom') {
    const from = tr('С', 'From'),
      to = tr('По', 'To');
    return (
      <>
        <label>
          {from}{' '}
          <input id="stats-from" type="date" required aria-label={from} max={data.today} value={anchor} />
        </label>
        <label>
          {to} <input id="stats-to" type="date" required aria-label={to} max={data.today} value={end} />
        </label>
        <button
          id="stats-apply"
          onClick={() => {
            const a = document.querySelector<HTMLInputElement>('#stats-from')!;
            const b = document.querySelector<HTMLInputElement>('#stats-to')!;
            b.min = a.value;
            if (a.reportValidity() && b.reportValidity()) choose(a.value, b.value);
          }}
        >
          {tr('Показать', 'Apply')}
        </button>
      </>
    );
  }
  return (
    <>
      <button id="stats-back" aria-label={tr('Назад', 'Previous')} onClick={() => choose(data.back)}>
        ‹
      </button>
      <input
        type="date"
        id="stats-date"
        aria-label={tr('Выбрать дату', 'Choose date')}
        max={data.today}
        value={anchor || data.today}
        required
        onChange={({ currentTarget: input }) => {
          if (input.reportValidity()) choose(input.value);
        }}
      />
      <button
        id="stats-next"
        aria-label={tr('Вперёд', 'Next')}
        disabled={!data.next}
        onClick={() => {
          if (data.next) choose(data.next);
        }}
      >
        ›
      </button>
      <button id="stats-today" onClick={() => choose('')}>
        {t('array_today')}
      </button>
    </>
  );
}
export function mountDates(element: HTMLElement, props: Calendar) {
  render(<Dates {...props} />, element);
}
