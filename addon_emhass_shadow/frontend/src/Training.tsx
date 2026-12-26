import { signal } from '@preact/signals';
const icons = {
  solar:
    'M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4 19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
  load: 'M2 11 12 3l10 8M5 9v12h14V9M13 10l-3 5h4l-2 4',
  battery: 'M4 6h14q2 0 2 2v8q0 2-2 2H4q-2 0-2-2V8q0-2 2-2M22 10v4M12 8l-3 5h4l-2 3',
  tuning:
    'M3 6h10m4 0h4M3 12h3m4 0h11M3 18h10m4 0h4M17 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M10 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M17 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
};

type Key = keyof typeof icons;
type Stamp = [string, string];
type BadgeData = { state: string; label: string };
type ProgressData = { kind: 'progress'; label: string; amount: string; total: number; value: number };
type Detail = { kind: 'sub'; text: string };
type Entry = string | Detail | { best: boolean; text: string };
type Part =
  | ProgressData
  | Detail
  | { kind: 'result'; text: string }
  | { kind: 'metrics'; values: Stamp[] }
  | { kind: 'coverage'; label: string; before: ProgressData; after: ProgressData }
  | { kind: 'row'; title: string; text: string | Entry[]; note?: string | ProgressData };
type Card = { title: string; badge: BadgeData; content: Part[] };
type ScheduleData = {
  badge?: BadgeData;
  elapsed: number | null;
  messages: string[];
  last: Stamp;
  next: Stamp;
  records: Stamp;
};
export const learning = signal<{ schedule: ScheduleData; cards: Record<Key, Card> } | null>(null);

function Badge({ data }: { data?: BadgeData }) {
  return data ? <span class={'learn-badge ' + data.state}>{data.label}</span> : null;
}
function StampValue({ item }: { item: Stamp }) {
  return (
    <div>
      <span>{item[0]}</span>
      <b>{item[1]}</b>
    </div>
  );
}
export function Schedule() {
  const data = learning.value?.schedule;
  return (
    <section class="card full learning-overview">
      <div class="learn-head">
        <h2 data-i18n="learn_title" data-hint="hint_learn" />
        <div id="learn-state">
          <Badge data={data?.badge} />
        </div>
      </div>
      <div id="learn-schedule">
        {data && (
          <>
            <div class="learn-dates">
              <StampValue item={data.last} />
              {data.elapsed != null && (
                <div class="learn-track" aria-hidden="true" style={{ '--elapsed': data.elapsed + '%' }}>
                  <i />
                </div>
              )}
              <StampValue item={data.next} />
            </div>
            <StampValue item={data.records} />
          </>
        )}
      </div>
      <div id="learn-issues">
        {data?.messages.map((text) => (
          <div class="notice error">{text}</div>
        ))}
      </div>
    </section>
  );
}
function EntryText({ entry, index }: { entry: Entry; index: number }) {
  if (typeof entry !== 'string' && 'kind' in entry) return <div class="sub">{entry.text}</div>;
  return (
    <>
      {index > 0 && <br />}
      {typeof entry === 'string' ? entry : entry.best ? <b>{entry.text}</b> : entry.text}
    </>
  );
}
function Content({ part }: { part: Part }) {
  switch (part.kind) {
    case 'metrics':
      return (
        <div class="learn-metrics">
          {part.values.map((item) => (
            <StampValue item={item} />
          ))}
        </div>
      );
    case 'result':
      return <div class="learn-result">{part.text}</div>;
    case 'sub':
      return <div class="sub">{part.text}</div>;
    case 'progress':
      return (
        <div class="learn-progress">
          <span>{part.label}</span>
          <b>{part.amount}</b>
          <progress max={part.total} value={part.value} aria-label={part.label} />
        </div>
      );
    case 'coverage':
      return (
        <div class="learn-coverage">
          <b>{part.label}</b>
          <Content part={part.before} />
          <Content part={part.after} />
        </div>
      );
    case 'row':
      return (
        <div class="learn-row">
          <b>{part.title}</b>
          <div>
            {Array.isArray(part.text)
              ? part.text.map((entry, index) => <EntryText entry={entry} index={index} />)
              : part.text}
            {part.note && part.note !== '—' && (
              <div class="sub">
                {typeof part.note === 'string' ? part.note : <Content part={part.note} />}
              </div>
            )}
          </div>
        </div>
      );
  }
}
export function TrainingCard({ name }: { name: Key }) {
  const card = learning.value?.cards[name];
  if (!card) return null;
  return (
    <>
      <div class="learn-head">
        <h3>
          <svg aria-hidden="true" viewBox="0 0 24 24">
            <path d={icons[name]} />
          </svg>
          {card.title}
        </h3>
        <Badge data={card.badge} />
      </div>
      {card.content.map((part) => (
        <Content part={part} />
      ))}
    </>
  );
}
