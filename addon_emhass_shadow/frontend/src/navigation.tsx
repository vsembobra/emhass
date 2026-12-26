import type { ComponentChildren, VNode } from 'preact';
import { signal } from '@preact/signals';
import { copyFor } from './messages';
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
type LazyTab = Exclude<Tab, 'now'>;
const loaders = {
  forecast: () => import('./Forecast'),
  optimization: () => import('./Plan'),
  history: () => import('./History'),
  learning: () => import('./Learning'),
  settings: () => import('./Settings'),
};
type Views = { [K in LazyTab]?: Awaited<ReturnType<(typeof loaders)[K]>> };
export const views: Views = {};
const mounted: Partial<Record<LazyTab, VNode>> = {};
type Selection = { name: Tab; focus: boolean; scroll?: string; failed?: boolean };
const current = signal<Selection>({ name: 'now', focus: false });
const restoreKey = 'solar-reserve:restore-tab';

// Reuse the preload promise including its stylesheet, even on a very fast click.
const loading = new Map<LazyTab, ReturnType<(typeof loaders)[LazyTab]>>();
function loadPage(name: LazyTab) {
  let pending = loading.get(name);
  if (!pending) {
    pending = loaders[name]();
    loading.set(name, pending);
    pending.catch(() => loading.delete(name));
  }
  return pending;
}
function prefetch(name: Tab) {
  if (name !== 'now' && !mounted[name]) void loadPage(name);
}

// Only the first real visit starts requests. Hover never contacts Home Assistant.
const early = new Map<string, { response: Promise<Response>; controller: AbortController }>();
function cancelEarly() {
  for (const { controller } of early.values()) controller.abort();
  early.clear();
}
export function firstRead(url: string, options?: RequestInit) {
  const started = early.get(url);
  if (!started) return fetch(url, options);
  early.delete(url);
  options?.signal?.addEventListener('abort', () => started.controller.abort(), { once: true });
  return started.response;
}

export function selectTab(name: Tab, focus = false, scroll?: string) {
  const previous = current.peek();
  if (name !== 'now' && name === previous.name && !mounted[name] && !previous.failed) return;
  const selection = { name, focus, scroll };
  current.value = selection;
  cancelEarly();
  if (name === 'now' || mounted[name]) return;
  const urls =
    name === 'history'
      ? ['api/energy?period=week&date=&end=']
      : name === 'settings'
        ? ['api/entities', 'api/options']
        : [];
  for (const url of urls) {
    const controller = new AbortController();
    const response = fetch(url, { cache: 'no-store', signal: controller.signal });
    response.catch(() => {}); // The user can leave before the module arrives.
    early.set(url, { response, controller });
  }
  loadPage(name)
    .then((module) => {
      if (current.peek() !== selection) return;
      Object.assign(views, { [name]: module });
      mounted[name] = <module.Page />;
      current.value = { ...selection, focus: false };
    })
    .catch(async () => {
      if (current.peek() !== selection) return;
      cancelEarly();
      // A running panel may outlive its hashed files after an add-on update.
      // Do not reload a page with unsaved settings or loop on a network failure.
      try {
        const html = await fetch('./', { cache: 'no-store' }).then((r) => (r.ok ? r.text() : ''));
        const entry = document.querySelector('script[type=module]')?.getAttribute('src');
        if (current.peek() !== selection) return;
        if (
          entry &&
          html.includes('assets/panel-') &&
          !html.includes(entry) &&
          !document.querySelector('#savebar:not([hidden]),.optinput.changed,.entinput.changed,dialog[open]')
        ) {
          sessionStorage.setItem(restoreKey, name);
          location.reload();
          return;
        }
      } catch {
        /* Ingress unavailable or storage disabled. Keep the dashboard usable. */
      }
      if (current.peek() === selection) current.value = { ...selection, failed: true };
    });
}

export function restoreTab() {
  try {
    const name = sessionStorage.getItem(restoreKey) as Tab;
    sessionStorage.removeItem(restoreKey);
    if (tabs.includes(name)) selectTab(name);
  } catch {
    /* Storage is optional in a webview. */
  }
}

type PanelsProps = {
  children: ComponentChildren;
  activate: (tab: Tab, first: boolean, scroll?: string) => void;
};
const initialized = new Set<Tab>();
export function Panels({ children, activate }: PanelsProps) {
  const selection = current.value;
  const { name, focus, scroll, failed } = selection;
  useLayoutEffect(() => {
    if (focus) document.getElementById('tab-' + name)?.focus();
    if (name !== 'now' && !mounted[name]) return;
    activate(name, !initialized.has(name), scroll);
    initialized.add(name);
  }, [selection]);
  const action = views.settings?.settingsAction;
  return (
    <main>
      {tabs.map((key) => (
        <section
          key={key}
          id={'view-' + key}
          role="tabpanel"
          aria-labelledby={'tab-' + key}
          hidden={name !== key}
          {...(key === 'settings' ? { onClick: action, onChange: action, onInput: action } : {})}
        >
          {key === 'now'
            ? children
            : (mounted[key] ??
              (name !== key ? null : failed ? (
                <div class="card" role="alert">
                  <p>
                    {copyFor(
                      'Не удалось открыть вкладку. Проверьте связь. Если ошибка повторится, сохраните изменения и обновите страницу.',
                      'Could not open this tab. Check the connection. If this persists, save edits and reload.',
                    )}
                  </p>
                  <button onClick={() => selectTab(key, true, scroll)}>
                    {copyFor('Повторить', 'Retry')}
                  </button>
                </div>
              ) : (
                <div class="card tab-loading" role="status" aria-busy="true">
                  {copyFor('Загружаем…', 'Loading…')}
                </div>
              )))}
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
          onPointerEnter={(e) => {
            if (e.pointerType === 'mouse') prefetch(name);
          }}
          onPointerDown={(e) => {
            if (e.pointerType !== 'mouse') prefetch(name);
          }}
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
