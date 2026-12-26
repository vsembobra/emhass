import type { ComponentChildren } from 'preact';
import { signal } from '@preact/signals';
import { useLayoutEffect } from 'preact/hooks';
const tabs = ['now', 'forecast', 'optimization', 'history', 'learning', 'settings'] as const;
type Tab = (typeof tabs)[number];
const icons = {
  now: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  forecast: 'M3 4v16h18M6 14l5-6 4 4 6-8',
  optimization: 'M6 5H4v16h16V5h-2M9 3h6v4H9zM8 12l3 3 5-5',
  history: 'M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v5l3 2',
  learning: 'm2 9 10-5 10 5-10 5zM6 11v6q6 5 12 0v-6M22 9v7',
  settings:
    'M3 6h10m4 0h4M3 12h3m4 0h11M3 18h11m4 0h3M17 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0M10 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0M18 18a2 2 0 1 1-4 0 2 2 0 1 1 4 0',
};
const current = signal<{ name: Tab; focus: boolean; scroll?: string }>({ name: 'now', focus: false });
export function selectTab(name: Tab, focus = false, scroll?: string) {
  current.value = { name, focus, scroll };
}
// Only these section wrappers change on navigation. Keep the same children
// mounted and resize charts after the new panel is actually measurable.
type PanelsProps = {
  pages: Record<Tab, ComponentChildren>;
  activate: (tab: Tab) => void;
  action: (event: Event) => void;
  jump: (id: string) => void;
};
export function Panels({ pages, activate, action, jump }: PanelsProps) {
  const selection = current.value;
  useLayoutEffect(() => {
    const { name, focus, scroll } = selection;
    if (focus) document.getElementById('tab-' + name)?.focus();
    activate(name);
    if (scroll) {
      if (name === 'settings') jump(scroll);
      else document.getElementById(scroll)?.scrollIntoView();
    }
  }, [selection]);
  return (
    <main>
      {tabs.map((name) => (
        <section
          key={name}
          id={'view-' + name}
          role="tabpanel"
          aria-labelledby={'tab-' + name}
          hidden={selection.name !== name}
          {...(name === 'settings' ? { onClick: action, onChange: action, onInput: action } : {})}
        >
          {pages[name]}
        </section>
      ))}
    </main>
  );
}
export function Navigation() {
  const selection = current.value;
  return (
    <nav
      class="tabs"
      role="tablist"
      aria-label="Navigation"
      onKeyDown={(event) => {
        const key = event.key;
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(key)) return;
        event.preventDefault();
        const i = tabs.indexOf(selection.name);
        selectTab(
          tabs[
            key === 'Home'
              ? 0
              : key === 'End'
                ? tabs.length - 1
                : (i + tabs.length + (key === 'ArrowRight' ? 1 : -1)) % tabs.length
          ],
          true,
        );
      }}
    >
      {tabs.map((name) => (
        <button
          key={name}
          role="tab"
          id={'tab-' + name}
          aria-controls={'view-' + name}
          aria-selected={selection.name === name}
          tabIndex={selection.name === name ? 0 : -1}
          onClick={() => selectTab(name)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d={icons[name]} />
          </svg>
          <span data-i18n={'tab_' + (name === 'optimization' ? 'plan' : name)} />
        </button>
      ))}
    </nav>
  );
}
