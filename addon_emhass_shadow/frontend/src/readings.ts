import { computed, signal, type Signal } from '@preact/signals';

type PortReading = {
  outage: boolean;
  moving: boolean;
  reverse: boolean;
  duration: string;
  text: string;
  title: string;
  unit: string;
  arrow: string;
};
export type PortName = 'solar' | 'home' | 'battery' | 'grid';
type Split = { ups: string; label: string; other: string; note?: string };
type Gauge = Partial<
  Record<
    | 'arc'
    | 'title'
    | 'pct'
    | 'power'
    | 'energy'
    | 'floor'
    | 'above'
    | 'min'
    | 'offgrid'
    | 'duration'
    | 'load',
    string
  >
> & { visible?: boolean };
// These records only contain formatted primitives. Keep the previous
// reference when a fresh sample has no visible changes.
export function publish<T extends Record<string, unknown> | undefined>(target: Signal<T>, next: T) {
  const prev = target.peek();
  if (
    prev &&
    next &&
    Object.keys(prev).length === Object.keys(next).length &&
    Object.keys(next).every((key) => prev[key] === next[key])
  )
    return;
  target.value = next;
}

export const ports = {
  solar: signal<PortReading>(),
  home: signal<PortReading>(),
  grid: signal<PortReading>(),
  battery: signal<PortReading>(),
};
export const gridOff = computed(() => !!ports.grid.value?.outage);
export const splitLoad = signal<Split>();
export const active = signal(false);
export const timestamp = signal('');
export const soc = signal('');
export const battery = signal<Gauge>({});
export const totals = {
  solar: signal('—'),
  home: signal('—'),
  import: signal('—'),
  export: signal('—'),
  charge: signal('—'),
  discharge: signal('—'),
  partial: signal(false),
};
