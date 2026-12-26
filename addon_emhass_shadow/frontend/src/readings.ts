import { signal } from '@preact/signals';

export interface PortReading {
  outage: boolean;
  moving: boolean;
  reverse: boolean;
  duration: string;
  text: string;
  title: string;
  unit: string;
  arrow: string;
}
type Flow = Partial<Record<'solar' | 'home' | 'battery' | 'grid', PortReading>> & {
  active?: boolean;
  time?: string;
  soc?: string;
  split?: { ups: string; label: string; other: string; note?: string };
};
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
type DailyTotals = Partial<
  Record<'solar' | 'home' | 'charge' | 'discharge' | 'import' | 'export', string>
> & { partial?: boolean };
export const readings = signal<Flow>({});
export const battery = signal<Gauge>({});
export const totals = signal<DailyTotals>({});
