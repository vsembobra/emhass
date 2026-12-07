# Multi-inverter and multi-array Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Solar Reserve plans and controls one shared battery behind N inverters (parallel or independent mode) and forecasts PV from M differently oriented arrays.

**Architecture:**
- **Master inverter.** The existing flat options stay "inverter 1 = master" and "array 1".
- **New options:** `inverter_topology`, `extra_inverters`, `extra_pv_arrays`. They are additive.
- **Data collection.** `resolve_entities` gains per-role entity lists. Audit rows sum them (a missing part means a missing sum) and carry an `inverter_set` fingerprint, so history is rebuilt when the set changes.
- **PV.** Features are summed over arrays through a new `PvArrays` type in `pv_quantiles`.
- **Writes.** They fan out to every inverter in independent mode, in one pass, with read-back and one retry. Any unavailable inverter, zone-time mismatch or SOC divergence blocks all writes.

**Tech Stack:** Python 3.12, pandas, pvlib, LightGBM, Home Assistant add-on (Supervisor options schema), plain HTML/JS panel, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-multi-inverter-multi-array-design.md`

## Global Constraints

- **Run commands from the repo root:**
  - tests: `DYLD_LIBRARY_PATH=$PWD/.venv/lib .venv/bin/python -m pytest …`;
  - lint: `.venv/bin/ruff check .`.
- **Options are additive only.** No existing option key is renamed, removed or re-typed.
- **`single` with empty lists must behave byte-identically to 0.21.1.** This covers audit rows, reports and bundle files. Add no new fields to existing outputs in `single` mode unless the spec names them (`data.topology`, `data.inverters`, `data.pv_arrays` are allowed).
- **Shared-battery roles are never summed:**
  - `capacity_kwh` and SOH come from the master only;
  - SOC, grid status, grid voltage, outdoor temperature and `floor_input` come from the master only.
- **Summed roles:**
  - `load_kw`, `critical_load_kw`, `pv_measured_kw`, `battery_power_kw_raw_sign`, `grid_power_kw_raw_sign`;
  - export counter deltas.
- **Missing-value rule.** A configured entity with no value makes that hour's sum `None`. An empty (unset) entity does not take part in the sum.
- **Shared-battery divergence:** SOC more than **3 pp** apart for **2 consecutive runs** blocks writes.
- **Write order:**
  - all writes in one pass;
  - one read-back pass after a single pause (3 s or more);
  - one retry per unconfirmed entity;
  - no rollback.
- **Zone start times must match exactly (HH:MM)** across inverters in `independent`. The add-on never writes zone times.
- **`pv_quantiles.py` lives in `src/emhass/`.** After editing it, copy it to `addon_emhass_shadow/src/emhass/pv_quantiles.py`; the add-on tests import that copy.
- **User-facing text:** Russian `label`/`hint` plus English `label_en`/`hint_en` (existing convention).
- **Release:** README stays English. Add-on version **0.22.0** with a CHANGELOG entry.
- **Commits:** prefix `feat(addon):` / `fix(addon):` / `docs(addon):`, ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- **Don't commit site data:** never commit `output/`, `.tmp_friend/` or `data/forecast_training/`.

## Review Focus

1. **A renamed or deleted slave sensor** (HTTP 404) silently makes every summed hour `None`, and training starves. Expected: `validate_entities` lists the slave's rows under its name with status `missing`. A report warning says "<name>: sensor not found". → Task 2 test `test_validate_entities_lists_extra_inverter_rows`.
2. **Manual numeric constants** in an extra inverter role (for example `"0"` for a battery-less string inverter). Expected: added as a constant part, like the master's manual constants today. → Task 3 test `test_manual_constant_part_is_added`.
3. **An unavailable slave SOC** (`unavailable`). Expected: counts neither as divergence nor as agreement; the counter does not advance. → Task 7 test `test_unavailable_slave_soc_does_not_count`.
4. **Different zone counts** across inverters (one has 4 TOU programs, the other 6) in `independent`. Expected: rejected when settings are saved. → Task 1 test `test_independent_requires_equal_zone_templates`.
5. **Kilowatt-peak clipping with several arrays.** Bundle `predict` clips at total kWp, not array 1's. → Task 5 test `test_predict_clips_at_total_kwp`.

---

### Task 1: Settings schema and validation

**Files:**
- Modify: `addon_emhass_shadow/config.yaml`:
  - `options:` add `inverter_topology: single`, `extra_inverters: []`, `extra_pv_arrays: []`;
  - `schema:` add the matching entries;
  - both `translations` blocks (around lines 124 and 300) get name and description.
- Modify: `addon_emhass_shadow/app/options_meta.py`:
  - `DEFAULTS`;
  - `OPTION_META` with new types `inverters`, `arrays` and a `select` for topology;
  - `coerce_option` dispatch;
  - `OPTION_GROUPS` gets a new group "Инверторы и панели".
- Modify: `addon_emhass_shadow/app/settings_lists.py`.
- Modify: `addon_emhass_shadow/app/pipeline.py` (`update_options` calls the cross-field check).
- Test: `tests/test_addon_multi_settings.py`.

**Interfaces:**
- Produces:
  - `settings_lists.extra_inverters(value, lang="ru") -> list[dict]`. Allowed keys:
    - `name`;
    - entities: `entity_load_power`, `entity_critical_load_power`, `entity_pv_power`, `entity_battery_power`, `entity_grid_power`, `entity_export_counter`, `entity_battery_soc`;
    - templates: `tou_soc_entity_template`, `tou_time_entity_template`, `tou_grid_charge_entity_template`.
    - Every value is `str`; missing keys default to `""`. Entity values reuse `options_meta._ENTITY_RE` or a plain number. Template values reuse `options_meta._zone_template`.
  - `settings_lists.extra_pv_arrays(value, lang="ru") -> list[dict]`: keys `name`, `kwp` (0.1–100), `tilt_deg` (0–90), `azimuth_deg` (0–360).
  - `settings_lists.check_topology(opts: dict, lang="ru") -> None` raises `ValueError` when:
    - `single` has extra inverters;
    - `parallel` or `independent` has none;
    - `independent` lacks the soc/time templates on any inverter, master included;
    - the same entity appears twice in one role;
    - inverter names (including `opts.get("inverter_name", "Инвертор 1")` for the master) or array names are duplicated.

- [ ] **Step 1: Write failing tests**
  - `test_defaults_are_single_and_empty`: `options_meta.DEFAULTS["inverter_topology"] == "single"` and both lists are `[]`.
  - `test_extra_inverter_rejects_unknown_key_and_bad_entity`.
  - `test_extra_pv_array_ranges`: `kwp=0` fails; `azimuth_deg=361` fails; `{"name":"West","kwp":4,"tilt_deg":30,"azimuth_deg":270}` passes with floats.
  - `test_single_with_extra_inverters_rejected`; `test_parallel_without_extras_rejected`.
  - `test_independent_requires_equal_zone_templates`: an extra inverter without `tou_soc_entity_template` → `ValueError`.
  - `test_duplicate_entity_across_inverters_rejected`: the same `entity_pv_power` on master and extra.
  - `test_config_yaml_schema_lists_new_keys`: parse `config.yaml` with `yaml.safe_load`; the `schema` has `extra_inverters` as a list of dicts and `extra_pv_arrays` as a list of dicts.
- [ ] **Step 2: Run** `pytest tests/test_addon_multi_settings.py -q`. Expected: FAIL (missing attributes).
- [ ] **Step 3: Implement** the validators, the meta entries and the schema.
  - The topology select labels are: «Один инвертор» / «Параллельно (мастер передаёт настройки)» / «Независимо (аддон пишет в каждый)».
  - `update_options` runs `check_topology` on the merged options before saving.
- [ ] **Step 4: Run** `pytest tests/test_addon_multi_settings.py tests/test_addon_options.py tests/test_addon_settings_validation.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): options for extra inverters, PV arrays and topology`.

### Task 2: Entity resolution for several inverters

**Files:**
- Modify: `addon_emhass_shadow/app/pipeline.py` (`resolve_entities`, `validate_entities`, `_audit_entities`). `snapshot_states` needs no change: it already caches every `/api/states` entry, so extra inverters' reads hit the cache.
- Test: `tests/test_addon_multi_entities.py`.

**Interfaces:**
- Consumes: Task 1 option keys.
- Produces: new keys in `resolve_entities(opts)`. Existing keys keep their master-only meaning and shape.
  - `ent["topology"]: str`.
  - `ent["inverters"]: list[dict]`, master first. Each dict holds:
    - `name: str`;
    - `soc: str`;
    - `tou_soc: list[str]`, `tou_time: list[str]`, `tou_grid_charge: list[str]` (the master's lists equal the existing `ent["tou_*"]`).
  - `ent["sum_sensors"]: dict[str, list[tuple[str, float]]]`:
    - keys are `load_kw`, `critical_load_kw`, `pv_measured_kw`, `battery_power_kw_raw_sign`, `grid_power_kw_raw_sign`;
    - each value lists master-first `(entity, scale)` pairs, with empty entities omitted for extras but never for the master.
  - `ent["export_counters"]: list[str]`, master first, empty extras omitted.
  - `pipeline.inverter_set_fingerprint(ent) -> str | None`: `None` when `ent["inverters"]` has one item. Otherwise the first 12 hex chars of sha1 over JSON of (`sum_sensors`, `export_counters`).
  - `pipeline.sum_parts(values: list[float | None]) -> float | None`: `None` if any part is `None` or the list is empty, else the sum.
- `validate_entities` adds rows for every extra inverter's configured entities. Each label is prefixed with the inverter name, for example `"Инвертор 2: Мощность солнца"`. The option key is `None`, because these rows are not edited one by one.

- [ ] **Step 1: Write failing tests**
  - `test_single_ent_unchanged`: for `default_options()` (copy the fixture options from `tests/test_addon_pipeline_run.py`), the master keys equal the 0.21.1 shape, and `inverter_set_fingerprint` is `None`.
  - `test_sum_sensors_master_first_and_empty_extras_omitted`.
  - `test_fingerprint_changes_when_extra_sensor_changes`.
  - `test_sum_parts_none_if_any_missing`: `sum_parts([1.0, None]) is None`; `sum_parts([1.0, 2.0]) == 3.0`.
  - `test_validate_entities_lists_extra_inverter_rows`: a missing slave entity gets status `missing`, labelled `"Инвертор 2: …"`.
- [ ] **Step 2: Run** `pytest tests/test_addon_multi_entities.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** `_audit_entities` includes every entity of `sum_sensors` and `export_counters`, with the existing empty/manual filtering.
- [ ] **Step 4: Run** `pytest tests/test_addon_multi_entities.py tests/test_addon_pipeline_run.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): resolve entities of extra inverters`.

### Task 3: Summed audit rows (recorder and statistics)

**Files:**
- Modify: `addon_emhass_shadow/app/pipeline.py` (`build_audit_rows`, `statistics_rows`).
- Modify: `addon_emhass_shadow/app/charts.py` (`_live` sums `ent["sum_sensors"]["pv_measured_kw"]` with the missing-value rule: any unreadable part → `None`).
- Test: `tests/test_addon_multi_audit.py`.

**Interfaces:**
- Consumes: `ent["sum_sensors"]`, `ent["export_counters"]`, `sum_parts`, `inverter_set_fingerprint` (Task 2).
- Produces:
  - Audit rows whose summed fields follow the missing-value rule.
  - Every row carries `"inverter_set": <fingerprint>` **only when** the fingerprint is not `None`.
  - Temperature stays master-only (it is not in `sum_sensors`; keep reading it from `ent["mean_sensors"]`).

- [ ] **Step 1: Write failing tests**
  - `test_two_inverters_sum_hourly_means`: master load 1.0 kW and slave 0.5 kW → `load_kw == 1.5`.
  - `test_missing_slave_value_makes_sum_missing`: the slave has no samples that hour → `load_kw is None`, and `load_filter == "invalid_target"` (existing rule).
  - `test_manual_constant_part_is_added`: slave `entity_battery_power` is `"0"` → sum equals the master's value.
  - `test_export_counter_deltas_summed`.
  - `test_soc_and_grid_from_master_only`: the slave SOC history differs → `soc_mean` equals the master's.
  - `test_statistics_rows_sum_and_missing_rule`: same two rules through `statistics_rows`.
  - `test_single_rows_have_no_inverter_set_field`.
  - `test_live_pv_sums_inverters_and_none_if_one_missing` (`charts._live`).
- [ ] **Step 2: Run** `pytest tests/test_addon_multi_audit.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.** Compute each part with the existing `hourly_mean`, `counter_delta` and `stat()` calls, then `sum_parts`.
- [ ] **Step 4: Run** `pytest tests/test_addon_multi_audit.py tests/test_addon_backfill.py tests/test_addon_bootstrap.py tests/test_addon_audit_mixed_timestamps.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): sum audit roles over inverters`.

### Task 4: Rebuild history when the inverter set changes

**Files:**
- Modify: `addon_emhass_shadow/app/pipeline.py` (new `refresh_inverter_set`).
- Modify: `addon_emhass_shadow/app/main.py` (`run_pipeline` calls it before retraining).
- Test: `tests/test_addon_multi_audit.py` (extend).

**Interfaces:**
- Consumes: Tasks 2–3; existing `_rows_for_hours`, `fetch_statistics`, `statistics_rows`, `_read_audit`, `data_store`.
- Produces: `pipeline.refresh_inverter_set(site: dict, ent: dict, statistics_days: float) -> dict`. It returns `{"changed": bool, "rebuilt_rows": int, "excluded_rows": int}`:
  - A row's current fingerprint is `row.get("inverter_set")`; a missing field means `None`, the master-only set.
  - If every row matches `inverter_set_fingerprint(ent)`, it returns `changed=False` and does nothing.
  - Otherwise it re-derives the mismatching hours from recorder history (`_rows_for_hours`) and long-term statistics (`statistics_rows`), recorder first.
  - Rebuilt rows **replace** the old ones. This is the one place where existing hours are overwritten.
  - Hours that cannot be rebuilt keep their values, but are stamped with `load_filter = "inverter_set"`, `pv_filter = "inverter_set"` and the new fingerprint, so they are not reconsidered.
  - The file is rewritten atomically with `data_store.write_text`, in the same row format as `_prepend_rows`.
  - `main.run_pipeline`: when `changed`, it calls `_report_retrain_problems(retrain.retrain_if_due(force=True))` (existing pattern, `main.py:88`) instead of the scheduled retrain, and stores the result dict in `STATE["inverter_set_refresh"]`.
  - The report's `data.inverter_set_refresh` comes from that state.

- [ ] **Step 1: Write failing tests**
  - `test_unchanged_set_is_noop`.
  - `test_added_inverter_rebuilds_recorder_hours`: fake `fetch_history` returns both inverters for the recent days → rows are replaced and summed.
  - `test_unrebuildable_hours_excluded_from_training`: older hours have master-only statistics → `pv_filter == "inverter_set"`, and `learning.pv_target_mask` and `learning.load_target_mask` are False for them.
  - `test_outage_fields_kept_on_excluded_rows`: `raw_grid_status` and `soc_mean` are unchanged.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/test_addon_multi_audit.py tests/test_addon_learning.py tests/test_addon_scheduler_reload.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): rebuild audit history when the inverter set changes`.

### Task 5: PV arrays in `pv_quantiles`

**Files:**
- Modify: `src/emhass/pv_quantiles.py`; then copy it to `addon_emhass_shadow/src/emhass/pv_quantiles.py`.
- Test: `tests/test_addon_pv_arrays.py`.

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class PvArrays`, with `arrays: tuple[PvGeometry, ...]` (at least 2 items, same lat/lon) and properties `latitude`, `longitude`, `kwp` (sum).
  - `clear_sky_power_kw(geometry: PvGeometry | PvArrays, times) -> pd.Series` and `plane_power_kw(geometry: PvGeometry | PvArrays, times, ghi, dni, dhi) -> pd.Series`. Both sum over arrays and keep the existing series name.
  - `PvQuantileBundle.geometry: PvGeometry | PvArrays`.
  - `save()`: writes `"arrays": [asdict(...)]` **only for** `PvArrays`, and `"geometry"` = `asdict(arrays[0])` for downgrade readability.
  - `load()`: builds `PvArrays` when `"arrays"` has 2 or more items, else `PvGeometry` from `"geometry"`.
  - `predict` clips at `self.geometry.kwp` (now the total).
- Single-array behaviour and the `bundle.json` bytes are unchanged.

- [ ] **Step 1: Write failing tests**
  - `test_single_geometry_unchanged`: `clear_sky_power_kw(g, t)` equals the pre-change values.
  - `test_east_west_sum_is_two_peaked_and_equals_parts`: `PvArrays((east, west))` equals the sum of the two series.
  - `test_bundle_roundtrip_with_arrays`: save, then load → `PvArrays` with the same arrays; the JSON has both keys.
  - `test_old_bundle_without_arrays_loads`.
  - `test_predict_clips_at_total_kwp`.
- [ ] **Step 2: Run** `pytest tests/test_addon_pv_arrays.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, then `cp src/emhass/pv_quantiles.py addon_emhass_shadow/src/emhass/pv_quantiles.py`.
- [ ] **Step 4: Run** `pytest tests/test_addon_pv_arrays.py tests/test_pv_quantiles.py -q`. If `tests/test_pv_quantiles.py` does not exist, run `pytest -q -k "pv_quantiles or pv_alignment"`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: PV features summed over several arrays (PvArrays)`.

### Task 6: Site arrays across the add-on

**Files:**
- Modify: `addon_emhass_shadow/app/pipeline.py`: replace `_site_pv_geometry` with `site_pv_geometry`, used by `_fallback_pv_forecast` and the live chart if it uses geometry.
- Modify: `addon_emhass_shadow/app/retrain.py` (`configured_geometry`, `geometry_changed`, `pv_geometry_changed`).
- Modify: `addon_emhass_shadow/app/hardware.py` (`identify_geometry` call site near line 288; `effective_options` near line 377).
- Test: `tests/test_addon_pv_arrays.py` (extend), `tests/test_addon_pv_geometry_retrain.py`.

**Interfaces:**
- Consumes: `PvArrays` (Task 5), `extra_pv_arrays` (Task 1).
- Produces:
  - `pipeline.site_pv_geometry(opts: dict, estimated_from_data: bool = False) -> PvGeometry | PvArrays`: array 1 from `panel_*`, plus `extra_pv_arrays`.
  - `retrain.configured_geometry(site)` returns `site_pv_geometry(site, estimated_from_data=True)`.
  - `retrain.geometry_changed(model, site) -> bool` compares array lists: different length → True; otherwise both lists are sorted by (azimuth, tilt, kwp) and compared pairwise with the existing `GEOMETRY_TOLERANCE`.
  - `pv_geometry_changed` reads `"arrays"` when present.
  - `hardware`:
    - geometry estimation is skipped when there are extra arrays or extra inverters, with `pv_geometry = {"skipped": "several arrays or inverters"}` in the learned hardware;
    - `effective_options` never overrides `panel_*` in that case.

- [ ] **Step 1: Write failing tests**
  - `test_site_geometry_single_is_pvgeometry`.
  - `test_site_geometry_with_extra_arrays`.
  - `test_adding_an_array_changes_geometry`.
  - `test_reordered_arrays_do_not_change_geometry`.
  - `test_geometry_estimation_skipped_for_several_arrays`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/test_addon_pv_arrays.py tests/test_addon_pv_geometry_retrain.py tests/test_addon_hardware.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): forecast PV from several arrays`.

### Task 7: Read every inverter's state and check consistency

**Files:**
- Modify: `addon_emhass_shadow/app/pipeline.py` (`inverter_state`, new `shared_battery_check`).
- Test: `tests/test_addon_multi_state.py`.

**Interfaces:**
- Consumes: `ent["inverters"]` (Task 2); the existing `inverter_state(ent, audit, issue) -> tuple[str, list[dict], list[str]]`.
- Produces:
  - `inverter_state` keeps its signature and return shape. Its programs are still the master's.
  - New sibling `pipeline.inverter_programs(ent) -> tuple[dict[str, list[dict]], list[str]]`: per-inverter programs keyed by name, plus notes. It is called only when topology is `independent`.
    - Notes are added for any unreadable zone entity of any inverter («Инвертор 2: зоны [3] недоступны»).
    - Notes are added for any start-time mismatch versus the master («зона 3: 09:00 у Инвертор 1, 10:00 у Инвертор 2»).
  - `pipeline.shared_battery_check(ent) -> list[str]`:
    - It reads each extra inverter's `soc` (skipped when empty or unavailable) and compares it with the master's.
    - It persists the consecutive divergence count in `DATA / "inverter_checks.json"` as `{"divergent_runs": int}`.
    - It returns the note «похоже, батареи раздельные: SOC <a>% и <b>%» when the count is 2 or more, and resets the count on agreement.
  - In `run()` all notes are appended to `inverter_notes`, so the existing gate blocks every write and the summary shows them.
  - The report gains `advisory.programs_by_inverter`, set only when not `single`.

- [ ] **Step 1: Write failing tests**
  - `test_zone_time_mismatch_blocks_writes`.
  - `test_unavailable_slave_zone_blocks_writes`.
  - `test_divergence_needs_two_runs`.
  - `test_unavailable_slave_soc_does_not_count`.
  - `test_parallel_reads_only_master_programs`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest tests/test_addon_multi_state.py tests/test_addon_pipeline_run.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): check every inverter before writing`.

### Task 8: Synchronous writes in independent mode

**Files:**
- Modify: `addon_emhass_shadow/app/pipeline.py` (the apply block inside `run()` around lines 2895–3000; extract helpers).
- Test: `tests/test_addon_multi_apply.py`, which reuses the `fake_site` fixture pattern from `tests/test_addon_pipeline_run.py` with two inverters' states.

**Interfaces:**
- Consumes: Task 7 (`inverter_programs`), the existing `zone_pct`, `grid_charge` items, `readback_ok`, `ha_service`, `adapter.flag_service`, `adapter.flag_state`.
- Produces:
  - `pipeline.write_targets(ent: dict, programs_by_inverter: dict[str, list[dict]], zone_pct: dict[int, int], flags: dict[int, str | None], step_pct: int) -> list[dict]`. Each item has `{"inverter", "label", "entity", "service": (domain, service, payload), "expected"}`.
    - Targets are identical across inverters.
    - An item exists only when that inverter's current value is at least one step away (SOC), or differs (flag).
    - In `single` and `parallel` only the master's items exist.
  - `pipeline.execute_writes(items: list[dict], step_pct: int, pause_s: float = 3.0) -> tuple[list[dict], list[str]]`:
    - It issues every service call, sleeps once, reads every item back, and retries unconfirmed ones once (one more short sleep).
    - It returns the confirmed items, plus error strings prefixed with the inverter name.
  - Grid-charge flags per extra inverter use that inverter's `tou_grid_charge` entity and its own select `options`, through `adapter.flag_state`.
  - The throttle and the reserve-lift exception keep their current logic, applied before `write_targets`.
  - `applied` / `apply_errors` strings include the inverter name when not `single`.
  - `_save_last_apply` is called once per run when anything was confirmed (current rule).

- [ ] **Step 1: Write failing tests**
  - `test_parallel_writes_master_only`.
  - `test_independent_writes_same_targets_to_all`.
  - `test_lagging_inverter_catches_up`: the master is already at target and the slave is 2 steps off → only the slave is written.
  - `test_unconfirmed_write_retried_once_then_reported`: the fake `ha_service` ignores the slave's first write → it is confirmed on retry. If it ignores both → error `"Инвертор 2: зона 3 (запись не подтверждена)"`, and the master is not rolled back.
  - `test_single_apply_unchanged`: the existing `test_apply_mode_writes_zone_targets` still passes untouched.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** by extracting the current write and read-back loop into the two helpers. Keep the master path's messages byte-identical.
- [ ] **Step 4: Run** `pytest tests/test_addon_multi_apply.py tests/test_addon_pipeline_run.py tests/test_addon_adapter.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): write the plan to every inverter in independent mode`.

### Task 9: Discovery of several inverters

**Files:**
- Modify: `addon_emhass_shadow/app/discovery.py`, `addon_emhass_shadow/app/pipeline.py` (`apply_discovery`), `addon_emhass_shadow/app/main.py` (`/api/discovery/apply` body), `addon_emhass_shadow/app/panel.html` (discovery block around lines 280–290 and its JS near line 805).
- Test: `tests/test_addon_discovery.py` (extend; create it if absent).

**Interfaces:**
- Produces:
  - `discovery.set_options(candidates: list[dict], master_id: str, topology: str) -> dict`:
    - master → existing keys (the current `candidate_options`);
    - other candidates → `extra_inverters` items, with `name` from the candidate label;
    - `capacity_kwh` from the master only;
    - `max_charge_kw` and `max_discharge_kw` = the sum of the candidates' values, where every candidate has one, capped at the BMS limit when the integration exposes one (`_battery_settings` reads it);
    - default master (when `master_id` is omitted in the panel) = the first candidate with TOU zone entities, else the first candidate.
  - `discovery.shared_battery_hint(candidates: list[dict], states: dict) -> dict` returns `{"shared": bool, "soc": {id: pct}}`. `shared` requires all SOCs within 3 pp and equal `capacity_kwh` when known.
  - `discover()` attaches `result["shared_battery"]`.
  - `pipeline.apply_discovery(candidate_or_set, lang)` accepts the old body `{"candidate_id"}` or the new body `{"candidate_ids": [...], "master_id": ..., "topology": ...}`, and saves via `update_options` (Task 1 validation applies).
  - Panel:
    - checkboxes per candidate, a master radio and a topology select with explanation text («Параллельно — настройки меняются на мастере и применяются к обоим; независимо — аддон пишет в каждый»);
    - the warning «похоже, батареи раздельные — такой вариант не поддерживается» when `shared` is false.

- [ ] **Step 1: Write failing tests**
  - `test_two_candidates_make_master_and_extra`.
  - `test_default_master_is_candidate_with_zones`.
  - `test_summed_limits_capped_by_bms`.
  - `test_capacity_not_summed_limits_summed`.
  - `test_shared_battery_hint_true_and_false`.
  - `test_old_single_candidate_body_still_works`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `pytest -q -k "discovery"`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(addon): discover several inverters on one battery`.

### Task 10: Panel lists, report fields, compatibility and release

**Files:**
- Modify: `addon_emhass_shadow/app/panel.html` and `addon_emhass_shadow/app/panel_ui.js`: editors for `extra_inverters` and `extra_pv_arrays`, modelled on the `deferrable_loads` editor; the topology select; the per-inverter status line.
- Modify: `addon_emhass_shadow/app/pipeline.py` (report `data.topology`, `data.inverters`, `data.pv_arrays`).
- Modify: `addon_emhass_shadow/README.md`, `addon_emhass_shadow/CHANGELOG.md`, `addon_emhass_shadow/config.yaml` (`version: "0.22.0"`).
- Test: `tests/test_addon_multi_compat.py`.

**Interfaces:**
- Consumes: everything above.
- Produces:
  - `data.topology: str`.
  - `data.inverters: list[{"name", "available": bool, "notes": list[str], "values": dict[str, float | None]}]`, where `values` holds the latest reading of each summed role of that inverter (`load_kw`, `pv_measured_kw`, …).
  - `data.pv_arrays: list[{"name", "kwp", "tilt_deg", "azimuth_deg"}]`, with array 1 named `opts.get("panel_name", "Поле 1")`.

- [ ] **Step 1: Write failing tests**
  - `test_single_report_matches_baseline`: run the `fake_site` pipeline, drop `data.topology`, `data.inverters`, `data.pv_arrays` and the time-varying fields that existing tests already ignore → equal to a baseline JSON captured from 0.21.1. Capture it once at the start of this task by running the same fixture on commit `e0601764` and save it as `tests/fixtures/report_single_0_21_1.json`.
  - `test_multi_report_fields_present`.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** the panel editors and report fields. Write the README section «Several inverters and PV arrays» (English) and the CHANGELOG 0.22.0 entry. Include the downgrade note: «модель PV с несколькими полями нельзя использовать в 0.21.x».
- [ ] **Step 4: Run the full suite:** `pytest tests/ -q -k addon` and `.venv/bin/ruff check .`. Expected: all pass.
- [ ] **Step 5: Manual smoke.** Start the add-on container (`docker compose up` per AGENTS.md, or the add-on dev setup). Open the settings page, add two fake inverters and three arrays, then save. Check: settings are accepted; validation errors show for a duplicate entity; the discovery block renders checkboxes.
- [ ] **Step 6: Commit** `feat(addon): several inverters and PV arrays (0.22.0)`.
