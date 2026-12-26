# Solar Reserve panel

The add-on serves the files in `../app`. Preact runs in the Home Assistant webview. Building the UI requires Node on a development machine. The installed add-on loads all scripts, styles and charts locally and uses relative URLs under Home Assistant ingress.

## Build and verify

Run from the repository root with a recent Node 22 or Node 24 installation and the project Python environment.

```sh
cd addon_emhass_shadow/frontend
npm ci
npm run build
npm test
cd ../..
python -m addon_emhass_shadow.frontend.fixtures output/panel-fixtures
cd addon_emhass_shadow/frontend
npm run smoke
```

The smoke test needs Chrome. Playwright intercepts all requests and uses the synthetic Python test site. It covers mobile and desktop navigation, chart dialogs, period selection, unsaved settings, connection recovery and live updates. Screenshots go into the ignored `output` directory.

Commit the source and lockfile together with the generated `app/panel.html`, `app/assets/` and `app/vendor/echarts.min.js`. Edit the shell in `frontend/panel.html`. Vite removes obsolete hashed assets after a successful build. The add-on serves these files with immutable caching and gzip when supported. Keep third-party notices in the vendor folder up to date when changing dependencies. `npm run dev` rebuilds the panel on source changes.

## Structure

- `App.tsx` and `navigation.tsx` mount Overview at startup. Each other tab loads its own JS and CSS on demand. Keep visited tabs mounted to retain drafts and chart state. Mouse hover and touch start fetch code only. Selecting a tab starts its initial data reads. If the deployed entry changes while a tab loads, the panel can reload and restore the selection unless edits or a dialog would be lost.
- `Live.tsx`, `Indicators.tsx`, `Training.tsx`, `EnergyControls.tsx` and `Fields.tsx` render signal values and interactive controls. `readings.ts` separates the frequent live readings from daily meter totals.
- `runtime.js` handles report refresh, reconnection, cancellation and the live stream. `queries.ts` uses a memory-only query client for history. `panel_state.cjs` holds display calculations shared with the Node tests.
- The chart, balance SVG and photovoltaic editor adapters still manage some DOM elements directly. Keep these elements mounted during redraws. Shared layout rules are in `panel.css`. Each lazy tab imports its own CSS.

## Compare revisions

To compare against version 0.63.0, run the following from the repository root after generating the fixtures.

```sh
mkdir -p output/panel-old
git archive solar-reserve-0.63.0 addon_emhass_shadow/app | tar -xf - -C output/panel-old
cd addon_emhass_shadow/frontend
PANEL_OPTIONS=../../output/panel-fixtures/options.json \
PANEL_DAY=../../output/panel-fixtures/day.json \
npm run compare -- ../../output/panel-old/addon_emhass_shadow/app \
  ../../output/panel-fixtures/report.json ../../output/panel-fixtures/energy.json \
  ../../output/panel-benchmark 9
```

Each run uses a fresh Chrome context. Order alternates between revisions. The script records raw and estimated gzip asset bytes at startup, DOM element and API request counts, total raw assets after visiting every tab, initial script time, time until the dashboard shows live readings, and time from a tab click to the rendered view. Timings include two animation frames. It prints medians in milliseconds and writes per-run metrics and full-page screenshots. The 390 px viewport emulates touch and phone layout on the same machine. The benchmark excludes network transfer, real HA and inverter latency. Override the two default viewport widths with `PANEL_WIDTHS=360,768`.

## Color themes

Edit `src/theme.css` to change the default palette. The page, SVG and ECharts use the same custom properties. The history charts, tooltip, rings and daily table use the six Deye directions in `--energy-*`. The balance diagram keeps its independent Ocean palette. Override `--balance-import`, `--balance-export` or `--balance-solar` to style its flows separately. The overview uses `--grid-in` and `--grid-out`.

To add a variant, put overrides in a `:root[data-theme="…"]` rule and set the attribute on the document element before the panel script runs. Canvas colors are read on startup, so switching an already loaded page requires a reload. Use six-digit hex for series that append alpha values to gradients. Rebuild the panel after editing the stylesheet.
