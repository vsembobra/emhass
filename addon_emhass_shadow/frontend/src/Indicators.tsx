import { signal, type Signal } from '@preact/signals';

type Text = string | number | null | undefined;
type Row = Text[];
type Table = { rows: Row[]; headers?: string[] };
type Figure = readonly [string, Text, string?];
type Summary = { label: string; value: Text; unit: string; range: string; figures: Figure[] };

export const loadSchedule = signal<Table>({ rows: [] });
export const gridSchedule = signal<Table>({ rows: [] });
export const journal = signal<Table>({ rows: [] });
export const savings = signal<Table & { empty: string }>({ rows: [], empty: '' });
export const forecast = signal<Summary | null>(null);
export const strategy = signal<Figure[]>([]);
export const notices = signal<string[]>([]);
export const health = signal<{ text: string; tone?: string }[]>([]);

export function Notices() {
  return (
    <div id="alerts" aria-live="polite">
      {notices.value.map((text) => (
        <div class="notice error">{text}</div>
      ))}
    </div>
  );
}
export function Health() {
  const [grid, ...other] = health.value;
  return (
    <div id="health" class="health" aria-live="polite">
      {grid && <strong class={grid.tone}>{grid.text}</strong>}
      {other.map(({ text, tone }) => (
        <span class={tone}>{text}</span>
      ))}
    </div>
  );
}
export function Rows({ source }: { source: Signal<Table> }) {
  const { rows, headers } = source.value;
  return (
    <>
      {rows.map((row) => (
        <tr>
          {row.map((cell, i) => (
            <td data-label={headers?.[i]}>{cell == null ? '' : String(cell)}</td>
          ))}
        </tr>
      ))}
    </>
  );
}
export function Savings() {
  const { headers, rows, empty } = savings.value;
  return rows.length ? (
    <table>
      <thead>
        <tr>
          {headers?.map((text) => (
            <th>{text}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        <Rows source={savings} />
      </tbody>
    </table>
  ) : (
    <p class="sub">{empty}</p>
  );
}
function Figures({ values }: { values: Figure[] }) {
  return (
    <>
      {values.map(([label, value, color]) => (
        <div>
          <small>{label}</small>
          <b style={{ color: color || 'var(--text)' }}>{value}</b>
        </div>
      ))}
    </>
  );
}
export function PlanFigures() {
  return <Figures values={strategy.value} />;
}
export function SolarSummary() {
  const data = forecast.value;
  return (
    data && (
      <>
        <div>
          <h4>{data.label}</h4>
          <strong>
            {data.value} <span>{data.unit}</span>
          </strong>
          <small>{data.range}</small>
        </div>
        <div class="figures">
          <Figures values={data.figures} />
        </div>
      </>
    )
  );
}
