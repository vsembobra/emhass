import {mountEntities,mountOptions,mountLoads} from './Fields'
import {LANG, copyFor, pick, t, unit} from './messages'
import PanelState from './panel_state.cjs'
import {esc} from './learningCards'
import {displayNumber, lastReport, lastStatus, load, clearArrayCache, tiltDate} from './runtime'
import {selectTab} from './navigation'
import {renderOverview} from './overviewCards'

let lastSetup = {checks: [], groups: []};
// An inverter block being added in the entities card, not saved yet.
let pendingInverter = false;
let setupError = false;

function captureEdits(selector) {
  return [...document.querySelectorAll(selector+'.changed')].map(el=>({
    key:el.dataset.key, value:el.classList.contains('entinput') ? el.value : el.dataset.type === 'loads'
      ? [...el.querySelectorAll('.flexload-row')].map(row=>Object.fromEntries([...row.querySelectorAll('.loadinput')].map(i=>[i.dataset.field,i.value])))
      : optionValue(el)
  }));
}
function restoreEdits(edits, selector) {
  for (const edit of edits) {
    const el = [...document.querySelectorAll(selector)].find(e=>e.dataset.key === edit.key);
    if (!el) continue;
    if (el.dataset.type === 'loads') mountLoads(edit.value);
    else if (['arrays','history'].includes(el.dataset.type)) continue; // restored with their inverter cards
    else if (el.type === 'checkbox') el.checked = edit.value;
    else el.value = edit.value;
  }
}
// Use the same controls, change tracking and server validation as full Settings.
let setupStep = -1, offeredSetup = false;
const setupFields = [
  [], ['latitude','longitude','time_zone'],
  ['inverter_topology','battery_layout','min_soc_pct','max_soc_pct','max_charge_kw','max_discharge_kw'],
  ['priority_mode','tariff_enabled','tariff_normal_price','tariff_cheap_price','tariff_cheap_windows'], []
];

function showSetupStep(step) {
  setupStep = step;
  const view = document.getElementById('view-settings');
  if (step<0) delete view.dataset.step;
  else view.dataset.step = step;
  document.getElementById('settings-search').value = '';
  if (step===0) document.getElementById('entscard').open = true;
  if (step>0) document.getElementById('optscard').open = true;
  filterSettings();
  renderGuide();
  view.scrollIntoView({block:'start'});
}

function openSetting(key) {
  showSetupStep(-1);
  const field = document.getElementById('opt-'+key) ||
    [...document.querySelectorAll('.entinput')].find(el=>el.dataset.key===key);
  if (!field) return;
  for (let p=field.parentElement;p;p=p.parentElement) if (p.tagName==='DETAILS') p.open=true;
  field.focus({preventScroll:true});
  field.scrollIntoView({block:'center'});
}

async function advanceSetup(step) {
  if (savingSettings) return;
  const dirty = document.querySelector('.optinput.changed,.entinput.changed');
  if (dirty && (setupStep<0 || (step===4 && setupStep!==3))) {
    alert(copyFor('Сначала сохраните или отмените изменения.','Save or cancel changes first.'));
    return;
  }
  if (step===4) {
    if (document.querySelector('.invalid,#pv-editor :invalid')) { focusSettingError(); return; }
    if (dirty) {
      await saveSettings();
      if (document.querySelector('.optinput.changed,.entinput.changed')) return;
    } else await loadSetup();
    if (setupError) { alert(t('settings_load_error')); return; }
  }
  showSetupStep(step);
}

function renderGuide() {
  const root = document.getElementById('station-guide');
  const tr = copyFor;
  if (!lastSetup.groups.length) return;
  const s = PanelState.stationCheck(lastSetup);
  const o = s.options;
  const steps = [tr('Станция','Station'),tr('Панели','Arrays'),tr('Батарея','Battery'),tr('Тариф','Tariff'),tr('Проверка','Check')];
  const tips = [
    tr('Для Deye с HA Solarman запустите поиск и сохраните найденные настройки. Для ручной привязки заполните пять показаний ниже.',
       'For Deye with HA Solarman, run discovery and save the results. For manual setup, assign the five sensors below.'),
    tr('Укажите мощность и направление каждого массива. Сверьте координаты и часовой пояс с местом установки.',
       'Set the capacity and direction of each array. Check the site coordinates and time zone.'),
    tr('Проверьте схему подключения, ёмкость и пределы заряда. Все инверторы работают на общую нагрузку.',
       'Check battery layout, capacity and charge limits. All inverters must share the same load.'),
    tr('Выберите приоритет резерва. Если цена не меняется в течение суток, оставьте ночной тариф выключенным.',
       'Choose a reserve priority. For a flat rate, leave the night tariff off.'),
    tr('Проверяем сохранённые настройки и доступность показаний. Пробных команд инвертору нет.',
       'Checks saved settings and sensor readings. No test commands are sent to the inverter.')
  ];
  const title = tr('Совместимость станции','Station compatibility');
  const action = (step,label)=>'<button type="button" data-click="advanceSetup" data-index="'+step+'">'+label+'</button>';
  root.hidden = false;
  if (setupStep<0) {
    root.innerHTML = '<div class="guide-entry"><div><strong>'+tr('Настройка станции','Station setup')+'</strong><small>'+
      (s.missing.length ? tr('Обязательные датчики · ','Required sensors · ')+(s.required.length-s.missing.length)+'/'+s.required.length :
       tr('Все пять основных датчиков доступны','All five core sensors available'))+'</small></div>'+
      action(0,tr('Открыть мастер','Start setup'))+action(4,title)+'</div>';
    return;
  }
  const nav = steps.map((name,i)=>'<button type="button" '+(i===setupStep?'aria-current="step" ':'')+
    'data-click="advanceSetup" data-index="'+i+'" '+(i===4 && setupStep!==4?'disabled':'')+'><b>'+(i+1)+'</b>'+name+'</button>').join('');
  root.innerHTML = '<nav aria-label="'+tr('Шаги настройки','Setup steps')+'">'+nav+'</nav>';
  const header = document.getElementById('guide-header');
  header.innerHTML = '<div><h2>'+(setupStep===4?title:steps[setupStep])+'</h2>'+
    '<button class="secondary" data-click="showSetupStep" data-index="-1">'+tr('Все настройки','All settings')+'</button></div>'+
    '<p>'+tips[setupStep]+'</p><small class="'+(o.apply_mode?'live':'')+'">'+ (o.apply_mode ?
      tr('Управление включено. Сохранённые параметры влияют на следующий план.','Control is on. Saved settings affect the next plan.') :
      tr('Режим рекомендаций · управление выключено','Recommendations only · control off'))+'</small>';
  const footer = document.getElementById('guide-footer');
  footer.innerHTML = (setupStep ? action(setupStep-1,tr('Назад','Back')) : '')+
    action(setupStep===4?-1:setupStep+1,setupStep===4 ? tr('К настройкам','Return to settings') :
      setupStep===3 ? tr('Сохранить и проверить','Save and check') : tr('Далее','Next'));
  if (setupStep!==4) return;
  const name = key=>pick(lastSetup.checks.find(c=>c.key===key) || lastSetup.groups.flatMap(g=>g.items).find(i=>i.key===key) || {},'label') || key;
  const issue = keys=>keys.map(name).join(', ');
  const rows = [
    [tr('Показания станции','Station readings'), !s.missing.length, s.missing.length ? issue(s.missing) :
      tr('Дом, резервный выход, панели, заряд и сеть','Home, backup load, solar, SOC and grid'),s.missing[0] || 'entity_load_power'],
    [tr('Данные для прогноза','Forecast inputs'), !s.location.length && !s.missing.includes('entity_pv_power') && o.panel_kwp>0,
      s.location.length ? issue(s.location) : tr('Массивов · ','Arrays · ')+s.arrays+' · '+o.time_zone,
      s.location[0] || (s.missing.includes('entity_pv_power')?'entity_pv_power':'panel_kwp')],
    [tr('Батарея','Battery'),s.battery,s.battery ? tr('Ёмкость и SOC доступны','Capacity and SOC available') :
      tr('Проверьте ёмкость и датчики SOC','Check capacity and SOC sensors'),'capacity_kwh'],
    [tr('Программы TOU','TOU programs'),s.tou,s.tou ? tr('Зоны читаются. Запись не проверялась.','Zones readable. Writes untested.') :
      tr('Нужны время и цель SOC каждой зоны','Each zone needs a start time and SOC target'),'tou_soc_entity_template'],
    [tr('Карта затенения','Shading map'),s.mppt>=2,
      tr('Назначено MPPT · ','MPPT sensors assigned · ')+s.mppt+'/'+s.arrays+
      (s.mppt<2?tr(' · нужно два',' · two required'):tr(' · нужна общая история',' · shared history required')),'panel_mppt'],
    [tr('Ночной тариф','Night tariff'),o.tariff_enabled?true:null,o.tariff_enabled?o.tariff_cheap_windows:tr('Выключен','Off'),'tariff_enabled']
  ];
  document.getElementById('guide-check').innerHTML = rows.map(([label,ok,note,key])=>
    '<button type="button" data-target="'+esc(key)+'" data-click="openSetting">'+
    '<b class="'+(ok?'pass':ok===null?'neutral':'review')+'">'+(ok?'✓':'–')+'</b><span>'+label+'<small>'+esc(note)+'</small></span><i>›</i></button>').join('')+
    '<button class="secondary" data-click="advanceSetup" data-index="4">'+tr('Проверить снова','Check again')+'</button>';
}

function focusSettingError() {
  if (setupStep>=0) showSetupStep(-1);
  const invalid = document.querySelector('#pv-editor :invalid,.invalid');
  if (!invalid) return;
  document.getElementById('settings-search').value = '';
  filterSettings();
  for (let parent=invalid.parentElement; parent; parent=parent.parentElement) {
    if (parent.tagName==='DETAILS') parent.open = true;
  }
  invalid.focus();
  invalid.scrollIntoView({block:'center'});
}
function updateSavebar() {
  document.getElementById('savebar').hidden = !document.querySelector('.optinput.changed,.entinput.changed');
  const invalid = document.querySelector('.invalid,#pv-editor :invalid');
  const button = document.getElementById('settings-error');
  button.hidden = !invalid;
  button.textContent = copyFor('Показать ошибку ↑','Show error ↑');
  if (!savingSettings) document.getElementById('save-settings').disabled = !!invalid;
}
function filterSettings() {
  const query = document.getElementById('settings-search').value.trim().toLocaleLowerCase();
  const guided = setupStep>=0;
  document.querySelectorAll('.optrow').forEach(row=>{
    const key = row.querySelector('.optinput').dataset.key;
    const matches = !query || row.dataset.search.includes(query);
    row.hidden = guided ? !setupFields[setupStep].includes(key) : !row.querySelector('.changed') && !matches;
  });
  document.querySelectorAll('.optgroup').forEach(group=>{
    const count = group.querySelectorAll('.optrow:not([hidden])').length;
    group.hidden = !count;
    group.querySelector('summary small').textContent = count;
    if ((guided || query) && count) group.open = true;
  });
  document.querySelectorAll('#ents tr:not(.entitygroup)').forEach(row=>{
    row.hidden = guided ? !PanelState.requiredSensors.includes(row.querySelector('.entinput')?.dataset.key) : !row.querySelector('.changed') && !!query && !row.dataset.search.includes(query);
  });
  document.querySelectorAll('#ents .entitygroup').forEach(head=>{
    let row = head.nextElementSibling, shown = false;
    while (row && !row.classList.contains('entitygroup')) { if (!row.hidden) shown = true; row = row.nextElementSibling; }
    head.hidden = !shown;
  });
  if (query) {
    if (document.querySelector('.optrow:not([hidden])')) document.getElementById('optscard').open = true;
    if (document.querySelector('#ents tr:not(.entitygroup):not([hidden])')) document.getElementById('entscard').open = true;
  }
  const pv = document.getElementById('pv-editor');
  const matches = [...pv.querySelectorAll('input')].some(el=>el.value.toLocaleLowerCase().includes(query));
  pv.hidden = !!query && !pv.dataset.search?.includes(query) && !matches && !pv.querySelector('.changed') && !pv.textContent.toLocaleLowerCase().includes(query);
  document.getElementById('settings-no-results').hidden = !!document.querySelector('#pv-editor:not([hidden]):not(:empty),.optrow:not([hidden]),#ents tr:not(.entitygroup):not([hidden])');
}
function cancelSettings() {
  document.querySelectorAll('.optinput.changed,.entinput.changed').forEach(el=>el.classList.remove('changed'));
  pendingInverter = false;
  renderEntities(lastSetup.checks); renderOptions(lastSetup.groups); updateSavebar();
}
// Field checks run on the server (the same rules as the save) while typing:
// each changed field shows its own error and Save waits until all are fixed.
let fieldErrors = {}, validateTimer = null, validateSeq = 0, savingSettings = false;
function changedSettings() {
  const options = {};
  document.querySelectorAll('.optinput.changed,.entinput.changed').forEach(el=>{
    options[el.dataset.key] = el.classList.contains('entinput') ? el.value.trim() : optionValue(el);
  });
  return options;
}
function showFieldErrors(errors) {
  fieldErrors = errors || {};
  document.querySelectorAll('.optinput,.entinput').forEach(el=>{
    const localError = el.validity?.customError || (el.dataset.type === 'arrays' && el.querySelector('[data-field]:invalid'));
    const message = !localError && el.classList.contains('changed') ? fieldErrors[el.dataset.key] || '' : '';
    el.classList.toggle('invalid', !!message);
    el.setAttribute('aria-invalid', String(!!message || !!localError));
    let note = document.getElementById('err-'+el.dataset.key);
    if (!note && message) {
      note = document.createElement('div');
      note.className = 'field-error'; note.id = 'err-'+el.dataset.key; note.setAttribute('role','alert');
      el.parentElement.appendChild(note); el.setAttribute('aria-describedby',note.id);
    }
    if (note) { note.textContent = message; note.hidden = !message; }
    if (message) {
      el.closest('details')?.setAttribute('open','');
      el.closest('.optgroup')?.setAttribute('open','');
    }
  });
  updateSavebar();
}
function scheduleValidation() {
  validateSeq++;
  showFieldErrors({});
  clearTimeout(validateTimer);
  validateTimer = setTimeout(validateSettings, 350);
}
async function validateSettings() {
  const options = changedSettings(), seq = ++validateSeq;
  if (!Object.keys(options).length) { showFieldErrors({}); return; }
  try {
    const response = await fetch('api/config/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({options,lang:LANG})});
    const result = await response.json();
    if (seq === validateSeq && response.ok) showFieldErrors(result.errors || {});
  } catch (e) { /* the save validates again on the server */ }
}
async function saveSettings() {
  const invalid = document.querySelector('#pv-editor :invalid');
  if (invalid) {
    invalid.closest('details')?.setAttribute('open','');
    invalid.focus(); invalid.reportValidity(); return;
  }
  clearTimeout(validateTimer);
  validateSeq++;
  const inputs = [...document.querySelectorAll('.optinput.changed,.entinput.changed')];
  if (!inputs.length) return;
  const options = {}, snapshots = new Map();
  inputs.forEach(el=>{
    options[el.dataset.key] = el.classList.contains('entinput') ? el.value.trim() : optionValue(el);
    snapshots.set(el.dataset.key,el.classList.contains('entinput') ? el.value.trim() : optionSnapshot(el));
  });
  const button = document.getElementById('save-settings'), cancel = document.getElementById('cancel-settings');
  let rejectedErrors;
  button.disabled = cancel.disabled = true; button.textContent = t('btn_saving'); savingSettings = true;
  try {
    if (['panel_tilt_deg','panel_tilt_schedule','panel_azimuth_deg','panel_mppt','extra_pv_arrays'].some(k=>k in options)
        && !await confirmPvPeriods(options)) return;
    const response = await fetch('api/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({options,lang:LANG})});
    const result = await response.json();
    if (!response.ok && result.errors && Object.keys(result.errors).length) {
      // History added by the dialog has no dirty field to display an inline error.
      if (result.errors.pv_history && !snapshots.has('pv_history')) alert(result.errors.pv_history);
      rejectedErrors = result.errors;
      return;
    }
    if (!response.ok || result.error) throw new Error(result.error || response.status);
    if (result.rejected?.length) alert(t('saved_rejected')+result.rejected.join(', '));
    inputs.forEach(el=>{
      const key = el.dataset.key;
      const current = el.classList.contains('entinput') ? el.value.trim() : optionSnapshot(el);
      if ((Object.hasOwn(result.saved || {},key) || (result.cleared || []).includes(key)) && current === snapshots.get(key)) {
        el.dataset.original = current; el.classList.remove('changed');
      }
    });
    clearArrayCache();
    pendingInverter = false;
    await loadSetup(); await load();
  } catch (e) { alert(t('save_failed')+e.message); }
  finally {
    savingSettings = false;
    button.disabled = cancel.disabled = false;
    button.textContent = t('btn_save');
    if (rejectedErrors) showFieldErrors(rejectedErrors);
    else { onEntityInput(); onOptionInput(); }
  }
}

// One list outside the cards so narrow tables and scrolling editors cannot clip it.
function initEntityPicker() {
  const box = document.getElementById('entity-picker');
  let index, loading, expires = 0, field, original, results = [], selected = -1;
  const selector = 'input[data-entity-picker]';
  const manual = value => !value || /^([a-z_][a-z0-9_]*\.[a-z0-9_]+|none)$/i.test(value) || Number.isFinite(Number(value));

  function position() {
    if (!field || box.hidden) return;
    if (!field.getClientRects().length) return close();
    const rect = field.getBoundingClientRect(), view = window.visualViewport;
    const top = view?.offsetTop || 0, bottom = top + (view?.height || innerHeight);
    const left = view?.offsetLeft || 0, right = left + (view?.width || innerWidth);
    const width = Math.min(Math.max(380,rect.width),right-left-16);
    const above = rect.top-top-12, below = bottom-rect.bottom-12;
    const up = below<220 && above>below;
    box.style.width = width+'px';
    box.style.left = Math.max(left+8,Math.min(rect.left,right-width-8))+'px';
    box.style.maxHeight = Math.max(0,Math.min(320,up?above:below))+'px';
    box.style.top = (up?rect.top-4-box.offsetHeight:rect.bottom+4)+'px';
    box.style.visibility = rect.bottom<top || rect.top>bottom ? 'hidden' : '';
  }

  function render() {
    if (!field) return;
    const key = field.dataset.key || field.dataset.field || field.dataset.link || field.dataset.soc;
    const query = field.value===original ? '' : field.value.trim();
    const matches = index ? PanelState.entityMatches(index,query,key) : [];
    results = matches.slice(0,60);
    selected = -1;
    field.removeAttribute('aria-activedescendant');
    const tr = copyFor;
    const note = loading && !index ? tr('Загрузка датчиков…','Loading sensors…') :
      !index ? tr('Список недоступен. Введите ID вручную.','List unavailable. Enter an ID manually.') :
      !matches.length ? tr('Совпадений нет. Введите другой запрос или полный ID.','No matches. Try another search or enter an ID.') :
      (matches.length>results.length ? tr('Первые 60 из ','First 60 of ')+matches.length+' · ' : '')+
      tr('Поиск по названию или ID','Search by name or ID');
    box.innerHTML = '<div class="muted" role="status">'+note+'</div>'+results.map((row,i)=>
      '<div role="option" aria-selected="false" id="entity-choice-'+i+'" data-index="'+i+'"><span>'+
      esc(row.name || row.id)+'</span>'+(row.name?'<small>'+esc(row.id)+'</small>':'')+
      (row.unit?'<b>'+esc(row.unit)+'</b>':'')+'</div>').join('');
    box.scrollTop = 0;
    box.hidden = false;
    position();
  }

  async function loadList() {
    if (loading || Date.now()<expires) return;
    loading = true;
    try {
      const response = await fetch('api/entity_ids');
      if (!response.ok) throw new Error('Entity list unavailable');
      const data = await response.json();
      if (data.error) throw new Error('Entity list unavailable');
      index = PanelState.entityIndex(data);
      expires = Date.now()+300000;
    } catch {
      index = null;
    } finally {
      loading = false;
      render();
    }
  }

  function open(input) {
    field = input;
    original = input.value;
    field.setAttribute('role','combobox');
    field.setAttribute('aria-autocomplete','list');
    field.setAttribute('aria-controls',box.id);
    field.setAttribute('aria-expanded','true');
    field.select();
    loadList();
    render();
  }

  function close(value) {
    if (!field) return;
    const input = field;
    field = null;
    input.setAttribute('aria-expanded','false');
    input.removeAttribute('aria-activedescendant');
    box.hidden = true;
    // A search phrase is not a new binding. Keep manual IDs and constants.
    const next = value ?? (manual(input.value.trim()) ? input.value : original);
    original = next;
    if (input.value !== next) {
      input.value = next;
      input.dispatchEvent(new Event('input',{bubbles:true}));
    }
  }

  document.addEventListener('focusin',e=>{
    if (e.target.matches(selector)) open(e.target);
  });
  document.addEventListener('focusout',e=>{ if (e.target===field) close(); });
  document.addEventListener('click',e=>{
    if (e.target.matches(selector) && field!==e.target) open(e.target);
  });
  document.addEventListener('input',e=>{
    if (!e.target.matches(selector) || document.activeElement!==e.target) return;
    if (!field && e.isTrusted) {
      // Typing again after accepting a suggestion reopens the list.
      field = e.target;
      field.setAttribute('aria-expanded','true');
      loadList();
    }
    if (field!==e.target) return;
    if (!manual(field.value.trim())) e.stopPropagation();
    render();
    requestAnimationFrame(position);
  }, true);
  document.addEventListener('keydown',e=>{
    if (e.isComposing || !e.target.matches(selector)) return;
    if (!field && e.key==='ArrowDown') open(e.target);
    if (field!==e.target) return;
    if (e.key==='Escape') {
      e.preventDefault();
      close(original);
    } else if (e.key==='Enter') {
      e.preventDefault();
      const choice = selected>=0 ? results[selected] : !manual(field.value.trim()) && results[0];
      // Keep the search intact while HA is still responding or when there
      // are no matches. Escape explicitly restores the previous binding.
      if (choice || manual(field.value.trim())) close(choice?.id);
    } else if (results.length && ['ArrowDown','ArrowUp'].includes(e.key)) {
      e.preventDefault();
      if (selected>=0) box.children[selected+1].setAttribute('aria-selected','false');
      selected = e.key==='ArrowDown' ? Math.min(results.length-1,selected+1) :
        selected<0 ? results.length-1 : Math.max(0,selected-1);
      const option = box.children[selected+1];
      option.setAttribute('aria-selected','true');
      field.setAttribute('aria-activedescendant',option.id);
      option.scrollIntoView({block:'nearest'});
    }
  });
  box.addEventListener('pointerdown',e=>e.preventDefault());
  box.addEventListener('click',e=>{
    const option = e.target.closest('[role=option]');
    if (option) close(results[option.dataset.index].id);
  });
  window.addEventListener('resize',position);
  window.addEventListener('scroll',e=>{ if (e.target!==box) position(); },true);
  window.visualViewport?.addEventListener('resize',position);
  window.visualViewport?.addEventListener('scroll',position);
}


let discoveryCandidates = [];
let discoverySeparate = false;  // the search says the batteries look separate
let discoverySeparateReason = "";  // why: soc_missing, soc_differs or capacity_differs
let discoveryPreviewOk = false;

async function searchEntities() {
  const button = document.getElementById("discover");
  button.disabled = true;
  document.getElementById("discovery-preview").hidden = true;
  document.getElementById("discovery-status").textContent = t("discovery_searching");
  try {
    const response = await fetch("api/discovery", {method: "POST", signal: AbortSignal.timeout(5000)});
    if (!response.ok && response.status !== 409) throw new Error(response.status);
    const deadline = Date.now() + 45000;
    for (;;) {
      if (Date.now() > deadline) throw new Error("Timeout");
      const statusResponse = await fetch("api/discovery", {signal: AbortSignal.timeout(5000)});
      if (!statusResponse.ok) throw new Error(statusResponse.status);
      const status = await statusResponse.json();
      if (status.running) { await new Promise(resolve => setTimeout(resolve, 500)); continue; }
      if (status.error) throw new Error(status.error);
      discoveryCandidates = (status.result || {}).candidates || [];
      const select = document.getElementById("discovery-device");
      select.innerHTML = (discoveryCandidates.length === 1 ? "" : "<option value=''>" + esc(t("discovery_choose")) + "</option>") +
        discoveryCandidates.map((c, i) => "<option value='" + i + "'>" + esc(c.label + " — " + ((c.found || {}).entity_battery_soc || "") + (c.soc_value == null ? "" : " (" + c.soc_value + " %)")) + "</option>").join("");
      // Force a choice when there is more than one device.
      select.value = discoveryCandidates.length === 1 ? "0" : "";
      document.getElementById("discovery-preview").hidden = !discoveryCandidates.length;
      document.getElementById("discovery-status").textContent = discoveryCandidates.length ? "" : t("discovery_none");
      const multi = discoveryCandidates.length >= 2;
      document.getElementById("discovery-single").hidden = multi;
      document.getElementById("discovery-multi").hidden = !multi;
      const hint = (status.result || {}).shared_battery || {};
      discoverySeparate = multi && hint.shared === false;
      discoverySeparateReason = hint.reason || "";
      document.getElementById("discovery-separate-ok").checked = false;
      if (multi) document.getElementById("discovery-list").innerHTML = discoveryCandidates.map((c, i) =>
        "<div><label><input type='checkbox' class='dchk' value='" + i + "' data-change='renderDiscoveryPreview'> " + esc(c.label) + "</label> " +
        "<span class='sub'>" + esc(((c.found || {}).entity_battery_soc || "") + (c.soc_value == null ? "" : " — " + c.soc_value + " %")) + "</span> " +
        "<label class='sub'><input type='radio' name='dmaster' class='dmaster' value='" + i + "' data-change='onDiscoveryMaster'> " + esc(t("discovery_master")) + "</label></div>").join("");
      renderDiscoveryPreview();
      break;
    }
  } catch (error) {
    document.getElementById("discovery-status").textContent = t("discovery_error") + error.message;
  } finally { button.disabled = false; }
}

function discoveryChecked() {
  return [...document.querySelectorAll(".dchk:checked")].map(el => discoveryCandidates[Number(el.value)]);
}

// The backend's default master: the first chosen inverter that has zone
// templates, otherwise the first chosen one.
function discoveryDefaultMaster(checked) {
  return checked.find(c => (c.found || {}).tou_soc_entity_template) || checked[0] || null;
}

// The master radio always shows the master that will be saved.
function syncDiscoveryMaster() {
  const checked = discoveryChecked();
  const radio = document.querySelector(".dmaster:checked");
  const chosen = radio ? discoveryCandidates[Number(radio.value)] : null;
  const master = chosen && checked.includes(chosen) ? chosen : discoveryDefaultMaster(checked);
  document.querySelectorAll(".dmaster").forEach(r => { r.checked = discoveryCandidates[Number(r.value)] === master; });
  return master;
}

function onDiscoveryMaster(radio) {
  const box = document.querySelector(".dchk[value='" + radio.value + "']");
  if (box) box.checked = true;
  renderDiscoveryPreview();
}

// Two or more chosen inverters that look like separate batteries need an
// explicit "same battery" tick, given again for every new selection.
function discoverySyncSave() {
  const need = discoverySeparate && discoveryChecked().length >= 2;
  const box = document.getElementById("discovery-shared-warning");
  box.hidden = !need;
  if (!need) document.getElementById("discovery-separate-ok").checked = false;
  if (need) {
    const capacity = discoverySeparateReason === "capacity_differs";
    const values = discoveryChecked().map(c => c.label + ": " + (capacity
      ? ((c.found || {}).capacity_kwh == null ? "?" : c.found.capacity_kwh + " " + unit("кВт·ч"))
      : (c.soc_value == null ? "?" : c.soc_value + " %"))).join(", ");
    const key = {soc_missing: "discovery_separate_soc_missing", capacity_differs: "discovery_separate_capacity_differs"}[discoverySeparateReason] || "discovery_separate";
    document.getElementById("discovery-separate-text").textContent = t(key, {v: values});
  }
  document.getElementById("discovery-save").disabled = !discoveryPreviewOk || (need && !document.getElementById("discovery-separate-ok").checked);
}

function discoveryChoice() {
  if (discoveryCandidates.length >= 2) return syncDiscoveryMaster();
  const value = document.getElementById("discovery-device").value;
  return value === "" ? null : discoveryCandidates[Number(value)];
}

function discoveryBody(candidate) {
  const checked = discoveryCandidates.length >= 2 ? discoveryChecked() : [];
  return checked.length >= 2
    ? {candidate_ids: checked.map(c => c.id), master_id: candidate.id, topology: document.getElementById("discovery-topology").value, lang: LANG}
    : {candidate_id: candidate.id, lang: LANG};
}

// The preview is what saving stores (the server computes it): topology,
// extra inverters, summed limits, and what the save would drop.
let discoveryPreviewSeq = 0;
const EXTRA_BINDING_KEYS = ["entity_load_power", "entity_critical_load_power", "entity_pv_power", "entity_battery_power",
  "entity_grid_power", "entity_export_counter", "entity_pv_counter", "entity_battery_soc", "tou_soc_entity_template",
  "tou_time_entity_template", "tou_grid_charge_entity_template"];
async function renderDiscoveryPreview() {
  const candidate = discoveryChoice();
  const seq = ++discoveryPreviewSeq;
  const values = document.getElementById("discovery-values");
  const warnings = document.getElementById("discovery-warnings");
  discoveryPreviewOk = false;
  document.getElementById("discovery-save").disabled = true;
  document.getElementById("discovery-separate-ok").checked = false;  // a new selection needs a new tick
  values.innerHTML = "";
  warnings.hidden = true;
  discoverySyncSave();
  if (!candidate) return;
  try {
    const response = await fetch("api/discovery/preview", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(discoveryBody(candidate)), signal: AbortSignal.timeout(15000),
    });
    const result = await response.json();
    if (seq !== discoveryPreviewSeq) return;
    if (!response.ok || result.error) throw new Error(result.error || response.status);
    const topologies = {single: t("discovery_single"), parallel: t("discovery_parallel"), independent: t("discovery_independent")};
    values.innerHTML = Object.entries(result.options).map(([key, value]) => {
      const label = key === "inverter_topology" ? t("discovery_topology")
        : key === "extra_inverters" ? t("discovery_extras")
        : pick((candidate.labels || {})[key] || {label: key}, "label");
      const text = key === "inverter_topology" ? (topologies[value] || value)
        : key === "extra_inverters" ? (value.map(e => e.name).join(", ") || "—")
        : String(value);
      let row = "<tr><td>" + esc(label) + "</td><td>" + esc(text) + "</td></tr>";
      if (key === "extra_inverters") row += value.map(e => "<tr><td colspan='2'><strong>" + esc(e.name) + "</strong><table>" +
        EXTRA_BINDING_KEYS.filter(k => String(e[k] || "").trim()).map(k => "<tr><td>" +
          esc(pick((candidate.labels || {})[k] || {label: k}, "label")) + "</td><td>" + esc(e[k]) + "</td></tr>").join("") +
        "</table></td></tr>").join("");
      return row;
    }).join("");
    warnings.innerHTML = result.warnings.map(w => "<div>⚠️ " + esc(w) + "</div>").join("");
    warnings.hidden = !result.warnings.length;
    discoveryPreviewOk = true;
    discoverySyncSave();
  } catch (error) {
    if (seq !== discoveryPreviewSeq) return;
    warnings.textContent = t("discovery_preview_failed") + error.message;
    warnings.hidden = false;
  }
}

async function saveDiscovery() {
  const candidate = discoveryChoice();
  if (!candidate) return;
  const button = document.getElementById("discovery-save");
  button.disabled = true;
  try {
    const response = await fetch("api/discovery/apply", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(discoveryBody(candidate)), signal: AbortSignal.timeout(35000),
    });
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || response.status);
    document.getElementById("discovery-status").textContent = t("discovery_saved");
    document.getElementById("discovery-preview").hidden = true;
    await loadSetup();
  } catch (error) {
    document.getElementById("discovery-status").textContent = t("save_failed") + error.message;
  } finally { button.disabled = false; discoverySyncSave(); }
}

function onEntityInput() {
  document.querySelectorAll(".entinput").forEach(el => {
    const dirty = el.hasAttribute("data-new-name") || el.value.trim() !== el.dataset.original;
    el.classList.toggle("changed", dirty);
  });
  if (pendingInverter) { onOptionInput(); return; }
  updateArrayTotal();
  document.getElementById("entsave").style.display = "none";
  updateSavebar();
  scheduleValidation();
}

async function saveEntities() { return saveSettings(); }

function renderEntities(checks) {
  const card = document.getElementById("entscard");
  card.style.display = "block";
  if (!checks.length) { document.getElementById("entssummary").textContent = t("discovery_note"); return; }
  const bad = checks.filter(c => ["missing", "not_numeric", "unexpected"].includes(c.status)).length;
  document.getElementById("entssummary").textContent = bad
    ? t("ents_problems", {n: bad}) : t("ents_ok");
  // Collapsed by default: opened automatically only while something is broken.
  if (bad) card.open = true;
  // Don't clobber unsaved edits with the periodic refresh.
  const pending = captureEdits(".entinput");
  const label = {
    ok: ["OK", "var(--good)"], ok_number: [t("ent_ok_number"), "var(--good)"],
    skipped: [t("ent_skipped"), "var(--muted)"], missing: [t("ent_missing"), "var(--bad)"],
    not_numeric: [t("ent_not_numeric"), "var(--warn)"], unexpected: [t("ent_unexpected"), "var(--warn)"],
  };
  const order = {missing: 0, not_numeric: 1, unexpected: 2, ok: 3, ok_number: 3, skipped: 4};
  // An inverter's rows keep one fixed order (the same for every inverter);
  // the site-wide groups show their broken rows first.
  const rows = checks.slice().sort((a, b) => (a.group_order ?? 99) - (b.group_order ?? 99)
    || (a.short || b.short ? 0 : (order[a.status] ?? 3) - (order[b.status] ?? 3)));
  mountEntities(rows,label,pendingInverter?newInverterBlock(inverterNames(checks).length):undefined);
  restoreEdits(pending, ".entinput");
  onEntityInput(); filterSettings();
}

function normalizedLoad(load) {
  const item = {name: load.name || "", power_kw: Number(load.power_kw), hours: Number(load.hours)};
  if (load.window && load.window.trim()) item.window = load.window.trim();
  if (load.mode && load.mode !== "recommend") item.mode = load.mode;
  if (load.entity?.trim()) item.entity = load.entity.trim();
  for (const key of ["min_soc","battery_kwh","delay_s","cooldown_s"])
    if (load[key] != null && load[key] !== "") item[key] = Number(load[key]);
  return item;
}

function readFlexibleLoads(container) {
  return [...container.querySelectorAll(".flexload-row")].map(row => normalizedLoad(Object.fromEntries(
    [...row.querySelectorAll(".loadinput")].map(input => [input.dataset.field, input.value])
  )));
}

function changeLoads(remove) {
  const rows = [...document.querySelectorAll('#flexible-load-rows .flexload-row')];
  const loads = rows.filter(row=>row!==remove).map(row=>Object.fromEntries(
    [...row.querySelectorAll('.loadinput')].map(input=>[input.dataset.field,input.value])
  ));
  if (!remove) loads.push({name:'',power_kw:1,hours:1});
  mountLoads(loads);
  onOptionInput();
}

const INVERTER_FIELDS = [
  ["name", "inv_name", "text"],
  ["entity_load_power", "fld_entity_load_power", "text"], ["entity_critical_load_power", "fld_entity_critical_load_power", "text"],
  ["entity_pv_power", "fld_entity_pv_power", "text"], ["entity_pv_counter", "fld_entity_pv_counter", "text"], ["entity_battery_power", "fld_entity_battery_power", "text"],
  ["entity_grid_power", "fld_entity_grid_power", "text"], ["entity_export_counter", "fld_entity_export_counter", "text"],
  ["entity_battery_soc", "fld_entity_battery_soc", "text"],
  ["tou_soc_entity_template", "inv_tou_soc", "text"], ["tou_time_entity_template", "inv_tou_time", "text"],
  ["tou_grid_charge_entity_template", "inv_tou_grid", "text"],
];
// Inverter names in order (the main one first); one name: a single inverter.
function inverterNames(checks = lastSetup.checks) {
  const names = [];
  for (const c of checks || []) if (c.inverter_index != null) names[c.inverter_index] = c.group;
  return names.filter(Boolean).length ? names.filter(Boolean) : ["Инвертор 1"];
}
// The block of an inverter that is being added: saved with the other edits
// (the server adds the inverter at the index right after the last one).
function newInverterBlock(count) {
  const index = Math.max(0, count - 1);
  const prefix = copyFor('Инвертор ', 'Inverter ');
  let number = index + 2;
  const taken = inverterNames();
  while (taken.includes(prefix + number)) number++;
  return {name:prefix+number, index, fields:INVERTER_FIELDS};
}
function returnToArrays() {
  document.getElementById('settings-search').value = '';
  filterSettings();
  document.querySelector('.pv-inverter:last-child .pv-add')?.focus();
}
function addInverter() {
  if (pendingInverter) return;
  pendingInverter = true;
  document.getElementById('settings-search').value = '';
  renderEntities(lastSetup.checks);
  renderOptions(lastSetup.groups);
  const topology = document.getElementById('opt-inverter_topology');
  if (topology?.value === 'single') topology.value = 'parallel';
  onOptionInput();
  const name = document.querySelector('.pv-inverter:last-child [data-link$=".name"]');
  name?.select();
  name?.scrollIntoView({block:'center'});
}
async function removeInverter(index, button) {
  if (document.querySelector(".optinput.changed,.entinput.changed")) { alert(t("inv_unsaved")); return; }
  if (!confirm(t("inv_remove_confirm", {name: button.dataset.name}))) return;
  try {
    const response = await fetch("api/config", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({options: {["extra_inverters." + index]: null}, lang: LANG})});
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || response.status);
    await loadSetup(); await load();
  } catch (e) { alert(t("save_failed") + e.message); }
}

// Keep existing inverter names as keys until Save. The backend applies a
// rename to all bindings atomically, including arrays moved in this edit.
function pvOwners() {
  const names = inverterNames();
  if (pendingInverter) names.push(document.querySelector('#ents [data-key="extra_inverters.'+(names.length-1)+'.name"]')?.value.trim() || '');
  return names;
}

function pvRows() {
  return [...document.querySelectorAll('#pv-editor .pv-row[data-order]')]
    .sort((a,b)=>Number(a.dataset.order)-Number(b.dataset.order));
}
function readArrays() {
  return pvRows().map(row=>Object.fromEntries([...row.querySelectorAll('[data-field]')].map(el=>{
    const raw = el.value.trim();
    const number = raw.replace(',','.');
    return [el.dataset.field, el.inputMode === 'decimal' && /^(?:\d+\.?\d*|\.\d+)$/.test(number) ? Number(number) : raw];
  })));
}

function currentTilt(schedule, zone, now=new Date()) {
  const parts = new Intl.DateTimeFormat('en',{timeZone:zone,month:'2-digit',day:'2-digit'}).formatToParts(now);
  const day = parts.find(p=>p.type==='month').value+'-'+parts.find(p=>p.type==='day').value;
  const steps = schedule.split(',').sort();
  return Number((steps.filter(s=>s.slice(0,5)<=day).at(-1) || steps.at(-1)).split('=')[1]);
}
function tiltRow(entry) {
  const [date,angle] = entry.split('=');
  const [month,day] = date.split('-');
  const months = copyFor('янв фев мар апр май июн июл авг сен окт ноя дек','Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec').split(' ');
  return '<div class="tilt-row"><label>'+copyFor('День','Day')+
    '<input type="number" inputmode="numeric" min="1" required value="'+esc(day)+'"></label><label>'+copyFor('Месяц','Month')+
    '<select data-change="onOptionInput">'+months.map((m,i)=>'<option value="'+(i+1)+'" '+(i+1===Number(month)?'selected':'')+'>'+m+'</option>').join('')+
    '</select></label><label>'+copyFor('Угол, °','Tilt, °')+'<input type="number" inputmode="decimal" step="any" min="0" max="90" required value="'+esc(angle)+'"></label>'+
    '<button type="button" class="pv-remove" aria-label="'+copyFor('Удалить дату','Remove date')+'" data-click="removeTilt">×</button></div>';
}
function tiltEditor(schedule, attrs) {
  const manual = schedule.startsWith('manual:');
  return '<div class="pv-season"><input type="hidden" '+attrs+' value="'+esc(schedule)+'">'+
    '<label><input type="checkbox" '+(schedule?'checked':'')+'>'+copyFor('Изменяемый угол','Seasonal tilt')+'<output></output></label>'+
    '<fieldset hidden disabled><small>'+copyFor('Ежегодно с указанного дня по времени станции. Последний угол года действует до первой смены в новом году.',
      'Repeats each year in station time. The last angle carries over until the first change.')+'</small><div>'+
    (schedule.replace(/^manual:/,'') || '03-01=45,06-01=25,09-01=45,12-01=65').split(',').map(tiltRow).join('')+'</div>'+
    '<button class="pv-add" type="button" data-click="addTilt">＋ '+copyFor('Добавить дату','Add date')+'</button>'+
    '<label class="tilt-manual"><input type="checkbox" '+(manual?'checked':'')+'>'+
    copyFor('Меняю вручную и подтверждаю на главной','I adjust manually and confirm on the overview')+'</label>'+
    '<small class="manual-note" hidden></small>'+
    '<small class="pv-error"></small></fieldset></div>';
}
function addTilt(button) {
  const list = button.previousElementSibling;
  list.insertAdjacentHTML('beforeend',tiltRow('01-='));
  onOptionInput();
  list.lastElementChild.querySelector('input').focus();
}
function updateTiltEditor(editor) {
  const input = editor.querySelector('input[type=hidden]');
  const box = editor.querySelector('fieldset');
  const preview = editor.querySelector('output');
  box.hidden = box.disabled = !editor.querySelector('input[type=checkbox]').checked;
  preview.textContent = '';
  const manual = !box.disabled && box.querySelector('.tilt-manual input').checked;
  const note = box.querySelector('.manual-note');
  const tiltLabel = editor.closest('.pv-row').querySelector('.pv-geometry label:has([data-field=tilt_deg],#opt-panel_tilt_deg)');
  if (tiltLabel) tiltLabel.firstChild.textContent = manual ? copyFor('Начальный угол, °','Initial tilt, °') : t('arr_tilt');
  note.hidden = !manual;
  if (manual) note.textContent = copyFor('Укажите начальный наклон выше. До подтверждения прогноз учитывает прежний угол.',
    'Enter the initial tilt above. The forecast keeps the previous tilt until confirmation.');
  editor.classList.toggle('automatic', !manual && !box.disabled);
  if (box.disabled) { input.value = ''; return; }
  const seen = new Set();
  const rows = [...box.querySelectorAll('.tilt-row')];
  const pad = n=>String(n).padStart(2,'0');
  let message = '';
  input.value = rows.map(row=>{
    const [day,angle] = row.querySelectorAll('input');
    const month = row.querySelector('select').value;
    day.max = new Date(Date.UTC(2001,Number(month),0)).getUTCDate();
    const date = pad(month)+'-'+pad(Number(day.value));
    const duplicate = seen.has(date);
    if (duplicate) message = copyFor('Дата повторяется','Duplicate date');
    day.setCustomValidity(duplicate ? message : '');
    seen.add(date);
    row.querySelector('button').disabled = rows.length<=2;
    return date+'='+(angle.value ? Number(angle.value) : '');
  }).sort().join(',');
  if (manual) input.value = 'manual:'+input.value;
  box.querySelector('.pv-error').textContent = message;
  if (!box.querySelector(':invalid') && !input.dataset.past) {
    const zone = document.getElementById('opt-time_zone')?.value || lastReport?.site?.time_zone;
    try {
      if (manual) {
        const row = editor.closest('.pv-row');
        const value = key=>row.querySelector('[data-field="'+key+'"],[data-key="panel_'+key+'"]').value.trim();
        const id = value('mppt') || value('name');
        const saved = lastStatus.tilt?.rows.find(r=>r.id===id);
        const angle = saved?.last ? saved.angle : Number(value('tilt_deg').replace(',','.'));
        preview.textContent = copyFor('Сейчас ','Now ')+angle+'°';
        if (saved) note.textContent = (saved.last ?
          copyFor('Подтверждено ','Confirmed ')+tiltDate(saved.last,true) : copyFor('Начальный угол указан выше','Initial tilt shown above'))+
          copyFor(' · по плану ',' · scheduled ')+saved.target+'° · '+tiltDate(saved.due,true);
        return angle;
      }
      const angle = currentTilt(input.value,zone);
      preview.textContent = copyFor('Сегодня ','Today ')+angle+'°';
      return angle;
    } catch { /* The station time zone is being edited. */ }
  }
}
function pvRow(item, order, owners, meta) {
  const main = order == null;
  const field = (key, value) => main
    ? 'class="optinput" id="opt-panel_'+key+'" data-key="panel_'+key+'" data-type="'+(['inverter','name','mppt','start','tilt_schedule'].includes(key)?'str':'float')+'" data-original="'+esc(value)+'"'
    : 'data-field="'+key+'"';
  const numeric = (key, label, low, high) => {
    const m = meta['panel_'+key];
    const effective = main && m.effective != null ? '<small>'+esc(t('opt_effective',{v:m.effective}))+'</small>' : '';
    return '<label>'+esc(t(label))+'<input '+field(key,item[key])+' inputmode="decimal" data-min="'+low+'" data-max="'+high+
      '" value="'+esc(item[key])+'" required><small class="pv-error"></small>'+effective+'</label>';
  };
  const detected = meta.panel_start?.changes?.[item.mppt]?.date;
  const prior = (meta.pv_history?.value || []).filter(a=>(a.mppt||a.name)===(item.mppt||item.name)).map(a=>a.until).sort().at(-1);
  const start = item.start || '';
  const suggest = detected && !start && !prior;
  const owner = item.inverter || '';
  const missing = owner && !owners.includes(owner);
  const select = '<label '+(owners.length===1 && !missing?'hidden':'')+'>'+esc(t('arr_inverter'))+
    '<select '+field('inverter',owner)+' data-owner data-change="moveArray">'+
    (missing ? '<option selected value="'+esc(owner)+'">'+esc(owner)+' ?</option>' : '')+
    owners.map((name,i)=>'<option data-index="'+i+'" value="'+esc(i===0 && !owner?'':name)+'"'+
      ((owner || owners[0])===name?' selected':'')+'>'+esc(name)+'</option>').join('')+'</select><small class="pv-error"></small></label>';
  const dirs = copyFor(['Север','Северо-восток','Восток','Юго-восток','Юг','Юго-запад','Запад','Северо-запад'],
    ['North','Northeast','East','Southeast','South','Southwest','West','Northwest']);
  return '<div class="pv-row" '+(main?'':'data-order="'+order+'"')+'>'+
    '<div class="pv-identity"><label>'+(main?copyFor('Основной массив','Main array'):esc(t('arr_name')))+
    '<input data-array-name '+field('name',item.name)+' value="'+esc(item.name)+'" required><small class="pv-error"></small></label>'+
    select+(main?'':'<button type="button" class="pv-remove" data-click="removeArray" aria-label="'+esc(t('arr_remove'))+'">×</button>')+'</div>'+
    '<div class="pv-geometry">'+numeric('kwp','arr_kwp',main?0.5:0.1,100)+numeric('tilt_deg','arr_tilt',0,90)+
    numeric('azimuth_deg','arr_azimuth',0,360)+'</div>'+
    tiltEditor(item.tilt_schedule||'',field('tilt_schedule',meta.panel_tilt_schedule?.value||''))+
    '<label style="display:block;margin-top:10px">'+copyFor('Мощность MPPT · выработка и затенение','MPPT power · yield and shading')+
    '<input data-entity-picker autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="'+copyFor('Поиск по названию или ID','Search by name or ID')+'" '+field('mppt',item.mppt||'')+' value="'+esc(item.mppt||'')+'"><small class="pv-error"></small></label>'+
    '<div class="pv-dates"><label>'+copyFor('Работает с','In operation since')+
    '<input type="date" '+field('start',start)+' value="'+esc(start)+'"><small class="pv-error"></small>'+
    '<small>'+esc(prior ? copyFor('После замены с ','After replacement from ')+prior :
      copyFor('Пусто — автоматически по MPPT','Blank for automatic MPPT detection'))+'</small></label>'+
    '<button type="button" class="secondary" data-click="archiveArray">'+copyFor('Замена или демонтаж','Replace or retire')+'</button></div>'+
    (suggest?'<div class="bank-info" role="status"><b>'+copyFor('Возможное подключение · ','Possible installation · ')+esc(detected)+
      '</b>'+copyFor('По данным MPPT. Проверьте дату, особенно после ремонта.','Based on MPPT. Check this date, especially after repairs.')+
      '<div class="pv-dates"><button type="button" data-click="confirmStart">'+copyFor('Подтвердить дату','Confirm date')+
      '</button><button type="button" class="secondary" data-click="editStart">'+copyFor('Изменить дату','Edit date')+'</button></div></div>':'')+
    '<div class="pv-facing"><svg aria-hidden="true" viewBox="0 0 44 44"><circle cx="22" cy="22" r="19"/>'+
    '<path d="M22 3v5M22 36v5M3 22h5M36 22h5"/><path class="needle" d="M22 7 28 29 22 25 16 29Z"/></svg>'+
    '<label>'+copyFor('Направление','Facing')+'<select class="pv-dir" data-change="pointArray">'+
    dirs.map((d,i)=>'<option value="'+i*45+'">'+d+'</option>').join('')+'</select></label>'+
    '<svg class="pv-tilt" viewBox="0 0 64 44" aria-hidden="true"><path d="M4 39H60"/><g><path d="M10 36h34v-6H10zM19 30v6M27 30v6M35 30v6"/></g></svg>'+
    '</div></div>';
}

function jumpSettings(id) {
  if (setupStep>=0 && id!=='wiring') showSetupStep(-1);
  document.getElementById('settings-search').value = '';
  filterSettings();
  const target = document.getElementById(id);
  if (target.tagName === 'DETAILS') target.open = true;
  target.scrollIntoView({block:'start'});
}

function stationSummary() {
  return '<section class="station" id="wiring"><div class="wire-head"><h3>'+copyFor('Схема подключения','System connections')+'</h3>'+
    '<div class="wire-totals"><span id="arrays-total"></span><span id="station-inverters"></span><span id="station-banks"></span></div></div>'+
    '<div class="wire-board"><div class="wire-grid wire-labels"><span>'+copyFor('Панели','Arrays')+'</span><span>'+
    copyFor('Инверторы','Inverters')+'</span><span>'+copyFor('Батареи','Batteries')+'</span></div>'+
    '<div class="wire-grid wire-map"></div></div><div class="wire-foot"><span>'+
    copyFor('Нажмите на устройство, чтобы изменить настройки.','Select a device to edit its settings.')+
    '</span><button type="button" data-click="jumpTopology"></button></div></section>';
}

function wiringIcon(kind, charge) {
  const artwork = {
    pv: '<circle cx="69" cy="16" r="10" fill="#ffcb61"/><path stroke="#ffca61" stroke-width="2" stroke-linecap="round" d="M69 1v2m14 13h3M79 6l2-2M56 5l2 2M54 16h2M81 28l-2-2"/>'+
      '<path fill="#72879d" d="M33 49h8v10l14 4v3H16v-3l17-4z"/><path fill="#576e86" d="M6 52l13-32h54L63 55H6z"/>'+
      '<path fill="#28578c" stroke="#dfedff" stroke-width="2" d="M6 51l13-32h55L62 51z"/><path fill="#6aadf1" opacity=".4" d="M19 20h42L7 50z"/>'+
      '<path fill="none" stroke="#afdbff" d="M15 29h55M10 40h56M30 19 17 51M41 19 28 51M52 19 39 51M63 19 50 51"/>',
    inv: '<path stroke="#879bb2" stroke-width="3" d="M31 56v10m8-10v7m15-7v10"/><path fill="#8399ae" d="M25 7h38l6 5v44l-7 5H25z"/>'+
      '<rect x="20" y="7" width="43" height="54" rx="6" fill="#d8e5ef"/><path fill="#f6faff" d="M21 27V13q0-5 5-5h31q5 0 5 5v6z"/>'+
      '<rect x="21" y="24" width="41" height="18" rx="2" fill="#283c4d"/><rect x="30" y="28" width="18" height="9" rx="1" fill="#56c9ef"/>'+
      '<path d="M32 33h3l2-3 3 5 2-3h4" fill="none" stroke="#1d507c"/><circle cx="54" cy="33" r="2" fill="#6affc4"/><path stroke="#849db3" d="M34 49h15m-15 3h15"/>',
    bank: '<rect x="20" y="11" width="50" height="51" rx="6" fill="#7897a1"/><rect x="18" y="8" width="47" height="54" rx="6" fill="#d5e5ec"/>'+
      '<path d="M19 25v-11q0-5 5-5h35q5 0 5 5v5z" fill="#f2f9fd"/><rect x="26" y="17" width="31" height="10" rx="3" fill="#223a42"/>'+
      '<rect x="29" y="20" width="'+(charge==null?0:25*charge/100)+'" height="4" rx="2" fill="#49e5ac"/>'+
      '<path d="M44 33l-9 12h6l-2 8 10-13h-6z" fill="#5f8691"/><path stroke="#93aeba" stroke-width="2" d="M18 56h47"/>'
  };
  return '<svg aria-hidden="true" viewBox="0 0 90 70">'+artwork[kind]+'</svg>';
}

// Use actual node positions so stacked arrays and a shared pack stay connected at any width.
function drawConnections() {
  const map = document.querySelector('#wiring .wire-map');
  if (!map?.offsetWidth) return;
  const origin = map.getBoundingClientRect();
  const lines = [];
  function link(a,b,color) {
    const first=a.getBoundingClientRect(), second=b.getBoundingClientRect();
    const x=first.right-origin.left, y=first.top+first.height/2-origin.top;
    const end=second.left-origin.left, bottom=second.top+second.height/2-origin.top;
    const mid=(x+end)/2;
    lines.push('<g stroke="'+color+'" fill="var(--wire-pin)" stroke-width="1.6"><path fill="none" d="M'+x+' '+y+'H'+mid+'V'+bottom+'H'+end+
      '"/><circle cx="'+x+'" cy="'+y+'" r="3"/><circle cx="'+end+'" cy="'+bottom+'" r="3"/></g>');
  }
  const packs=map.querySelectorAll('.bank');
  map.querySelectorAll('.inv').forEach((inv,i)=>{
    inv.previousElementSibling.querySelectorAll('.pv').forEach(pv=>link(pv,inv,'var(--wire-pv)'));
    link(inv,packs[i] || packs[0],'var(--wire-battery)');
  });
  map.querySelector('.links').innerHTML=lines.join('');
}

let wireObserver;
function renderConnections(banks) {
  const map=document.querySelector('#wiring .wire-map');
  const cards=[...document.querySelectorAll('.pv-inverter')];
  const separate=document.getElementById('opt-battery_layout').value==='separate';
  const targets=[];
  function node(kind,title,value,detail,target,charge=null,style='') {
    const index=targets.push(target)-1;
    const bad=target.querySelector(':invalid');
    return '<button type="button" class="wire-node '+kind+(bad?' error':'')+'" style="'+style+'" data-port="'+index+'">'+
      wiringIcon(kind,charge)+'<span><strong>'+esc(title)+'</strong><b>'+esc(value)+'</b><small>'+
      esc(bad ? copyFor('Проверить','Check') : detail)+'</small></span></button>';
  }
  const rows=cards.map((card,i)=>{
    const panels=[...card.querySelectorAll('.pv-row')];
    const arrays=panels.map(row=>{
      const title=row.querySelector('[data-array-name]').value.trim() || '—';
      const [power,tilt,angle]=[...row.querySelectorAll('[data-min]')].map(input=>input.validity.valid ? displayNumber(Number(input.value.trim().replace(',','.')),3) : '—');
      const direction=row.querySelector('.pv-dir').selectedOptions[0]?.textContent || '—';
      const detail=direction+' '+angle+'°\n'+copyFor('Наклон ','Tilt ')+(row.dataset.tilt ?? tilt)+'°';
      return node('pv',title,power+' '+copyFor('кВтп','kWp'),detail,row);
    }).join('');
    const row=i+1;
    const ports='<div class="wire-ports" style="grid-area:'+row+' / 1">'+(arrays || '<button type="button" class="secondary" data-port="'+
      (targets.push(card.querySelector('.pv-add'))-1)+'">＋ '+esc(t('arr_add'))+'</button>')+'</div>';
    const inv=node('inv',card.querySelector('h4').textContent,card.querySelector('.pv-head b').textContent,
      copyFor('Массивы · ','Arrays · ')+panels.length,card.querySelector('.pv-quick'),null,'grid-area:'+row+' / 2');
    if (i && !separate) return ports+inv;
    const bank=banks[i];
    const battery=node('bank',separate ? copyFor('АКБ ','Battery ')+row : cards.length===1 ? copyFor('Батарея','Battery') : copyFor('Общая АКБ','Shared'),
      (bank.kwh==null?'—':displayNumber(bank.kwh,3))+' '+copyFor('кВт·ч','kWh'),
      bank.soc==null?copyFor('Нет данных','No data'):copyFor('Заряд ','Charge ')+displayNumber(bank.soc,1)+'%',
      separate ? card.querySelector('.bank-slot .bank-fields') : document.querySelector('#shared-bank .bank-fields'),
      bank.soc,'grid-area:'+row+' / 3 / span '+(separate?1:cards.length));
    return ports+inv+battery;
  });
  const html=rows.join('')+'<svg class="links" aria-hidden="true"></svg>';
  if (map.wiringMarkup!==html) {
    map.innerHTML=html;
    map.wiringMarkup=html;
    wireObserver?.disconnect();
    wireObserver ??= new ResizeObserver(drawConnections);
    wireObserver.observe(map);
    map.querySelectorAll('button').forEach(el=>wireObserver.observe(el));
  }
  const topology=document.getElementById('opt-inverter_topology');
  document.querySelector('#wiring .wire-foot button').textContent=topology.selectedOptions[0].textContent+' ↗';
  map.onclick=event=>{
    const button=event.target.closest('[data-port]');
    if (!button) return;
    const target=targets[button.dataset.port];
    if (setupStep>=0) {
      if (target.matches('.pv-quick')) { showSetupStep(0); return; }
      if (!target.getClientRects().length) showSetupStep(target.matches('.bank-fields') ? 2 : 1);
    }
    if (target.matches('.pv-add')) { target.click(); return; }
    document.querySelector('.wire-edit')?.classList.remove('wire-edit');
    document.querySelector('.wire-back')?.remove();
    if (target.matches('details')) target.open=true;
    target.classList.add('wire-edit');
    const back=document.createElement('button');
    back.type='button';
    back.className='wire-back';
    back.textContent=copyFor('↑ К схеме','↑ Connections');
    target.append(back);
    back.onclick=()=>{
      target.classList.remove('wire-edit');
      back.remove();
      jumpSettings('wiring');
      map.querySelector('[data-port="'+button.dataset.port+'"]')?.focus({preventScroll:true});
    };
    (target.querySelector(':invalid') || target.querySelector('input')).focus({preventScroll:true});
    target.scrollIntoView({block:'center'});
  };
}

function quickInverter(index, isNew) {
  const prefix = index ? 'extra_inverters.'+(index-1)+'.' : '';
  const field = (key,title) => '<label>'+title+'<input data-link="'+prefix+key+'" '+
    (key==='name' ? '' : 'data-entity-picker autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="'+copyFor('Поиск по названию или ID','Search by name or ID')+'"')+
    ' data-input="editLinkedField"><small></small></label>';
  return '<details class="pv-quick" '+(isNew?'open':'')+'><summary>'+
    (index ? copyFor('Название и датчик панелей','Name and PV sensor') : copyFor('Датчики панелей и дома','PV and load sensors'))+
    '</summary><div class="bank-fields">'+(index ? field('name',copyFor('Название','Name')) :
    field('entity_load_power',copyFor('Нагрузка, Вт','Load, W')))+field('entity_pv_power',copyFor('Мощность панелей, Вт','PV power, W'))+
    field('entity_pv_counter',copyFor('Счётчик выработки, кВт·ч','PV production meter, kWh'))+
    '</div><p>'+copyFor('Для сверки массивов выберите Total Production или Today Production этого инвертора.',
    'Select this inverter’s Total Production or Today Production to check array yields.')+
    '</p><p>'+copyFor('Если датчик уже измеряет всю станцию, укажите его один раз. Остальные показания складываются.',
      'Enter a site-wide meter only once. Readings from different inverters are added together.')+'</p></details>';
}

function updateQuickFields(card, names, index) {
  const quick = card.querySelector('.pv-quick');
  for (const input of quick.querySelectorAll('[data-link]')) {
    const source = linkedField(input);
    if (!source) continue;
    if (input.value !== source.value) input.value = source.value;
    const value = source.value.trim();
    let message = '';
    if (input.dataset.link.endsWith('.name')) {
      if (!value) message = copyFor('Укажите название','Name required');
      else if (names.some((name,i)=>i!==index && name===value)) message = copyFor('Название уже занято','Name already used');
    } else if (index && document.getElementById('opt-battery_layout').value === 'shared') {
      const prefix = 'extra_inverters.'+(index-1)+'.entity_';
      const hasPower = ['pv','load','battery','grid'].some(role=>{
        const field = document.querySelector('#ents [data-key="'+prefix+role+'_power"]');
        return field && !['','none'].includes(field.value.trim().toLowerCase());
      });
      if (!hasPower) message = copyFor('Добавьте датчик панелей или другой датчик мощности в «Датчиках».',
        'Choose a PV sensor or another power reading under Sensors.');
    }
    input.setCustomValidity(message);
    input.nextElementSibling.textContent = message;
    if (message) quick.open = true;
  }
}

function setArrayStart(button, confirm) {
  const row = button.closest('.pv-row');
  const field = row.querySelector('input[type=date]');
  if (confirm) {
    const meta = lastSetup.groups.flatMap(g=>g.items).find(i=>i.key==='panel_start');
    field.value = meta.changes[row.querySelector('[data-entity-picker]').value]?.date || '';
    onOptionInput();
  }
  field.focus();
  if (!confirm && field.showPicker) field.showPicker();
}
function pastArrayRow(a) {
  const input = (key,ru,en,type='text',optional=false) => '<label>'+copyFor(ru,en)+'<input data-past="'+key+
    '" type="'+type+'" '+(optional?'':'required ')+(type==='number'?'step="any" ':'')+'value="'+esc(a[key]??'')+'"></label>';
  return '<div class="pv-row">'+input('name','Массив','Array')+input('mppt','Датчик MPPT','MPPT sensor','text',true)+
    input('inverter','Инвертор','Inverter','text',true)+input('kwp','Мощность, кВтп','Capacity, kWp','number')+
    input('tilt_deg','Наклон, °','Tilt, °','number')+input('azimuth_deg','Азимут, °','Azimuth, °','number')+
    input('start','Работал с','From','date',true)+input('until','Дата изменения','Change date','date')+
    tiltEditor(a.tilt_schedule||'','data-past="tilt_schedule"')+
    '<button class="secondary" type="button" data-click="removeArray">'+copyFor('Убрать запись','Remove record')+'</button></div>';
}
function addPastArray(a) {
  const box = document.getElementById('opt-pv_history');
  box.insertAdjacentHTML('beforeend',pastArrayRow(a));
  box.parentElement.open = true;
  box.lastElementChild.querySelector('[data-past=until]').focus();
  onOptionInput();
}
function archiveArray(button) {
  const row = button.closest('.pv-row');
  const values = Object.fromEntries([...row.querySelectorAll('[data-field],[data-key]')].map(i=>[i.dataset.field || i.dataset.key.slice(6),i.value]));
  const start = row.querySelector('input[type=date]');
  const prior = optionValue(document.getElementById('opt-pv_history')).filter(a=>(a.mppt||a.name)===(values.mppt||values.name));
  values.start ||= prior.map(a=>a.until).sort().at(-1) || lastSetup.groups.flatMap(g=>g.items).find(i=>i.key==='panel_start')?.changes?.[values.mppt]?.date || '';
  start.value = '';
  addPastArray(values);
}
function savedMainArray(meta) {
  const main = {name:meta.panel_name?.value || 'Поле 1'};
  if (meta.panel_tilt_schedule?.value) main.tilt_schedule = meta.panel_tilt_schedule.value;
  for (const key of ['kwp','tilt_deg','azimuth_deg','inverter','mppt','start'])
    main[key] = meta['panel_'+key]?.value ?? '';
  return main;
}
function pvPeriodChanges(meta, options, orders) {
  const changes = [];
  const number = v=>Number(String(v).replace(',','.'));
  function check(old, next, index) {
    if (!old) return; // Newly added array.
    const angle = ['tilt_deg','azimuth_deg'].some(k=>number(old[k])!==number(next[k]));
    const schedule = (old.tilt_schedule||'')!==(next.tilt_schedule||'');
    if (!angle && !schedule && !(old.mppt && old.mppt!==next.mppt)) return;
    const same = a=>(a.mppt||a.name)===(old.mppt||old.name);
    const prior = (meta.pv_history.value || []).filter(same).map(a=>a.until).sort().at(-1);
    const start = old.start || prior || meta.panel_start?.changes?.[old.mppt]?.date || '';
    if (options.pv_history?.some(a=>same(a) && a.until>start)) return;
    changes.push({old:{...old,start},index,date:next.start && next.start>start ? next.start : ''});
  }
  const main = savedMainArray(meta);
  const next = {...main};
  next.tilt_schedule = options.panel_tilt_schedule ?? main.tilt_schedule;
  for (const k of Object.keys(main)) next[k] = options['panel_'+k] ?? main[k];
  check(main,next,-1);
  options.extra_pv_arrays?.forEach((a,i)=>check(meta.extra_pv_arrays.value?.[orders[i]],a,i));
  return changes;
}
async function confirmPvPeriods(options) {
  if (PanelState.stationCheck(lastSetup).fresh) return true;
  const meta = Object.fromEntries(lastSetup.groups.flatMap(g=>g.items).map(m=>[m.key,m]));
  const changes = pvPeriodChanges(meta,options,pvRows().map(row=>row.dataset.order));
  if (!changes.length) return true;
  const dialog = document.getElementById('pv-change');
  const seasonal = changes.some(c=>c.old.tilt_schedule) || options.panel_tilt_schedule || options.extra_pv_arrays?.some(a=>a.tilt_schedule);
  dialog.innerHTML = '<form method="dialog"><h2 id="pv-change-title">'+(seasonal ? copyFor('Когда изменились настройки панелей?', 'When did the panel settings change?') : copyFor('Панели переставили?', 'Did the panels move?'))+
    '</h2><p>'+copyFor('Для каждого массива укажите первый день с новым углом или подключением MPPT по времени станции. Прежние настройки сохранятся в истории.',
      'Enter the first day with the new orientation or MPPT connection in station time. The previous settings will be saved in PV history.')+'</p>'+
    (seasonal ? '<p class="muted">'+copyFor('Если расписание уже действовало весь текущий период, выберите «Только исправить настройки».',
      'If this schedule already applied throughout the current period, choose “Just correct settings”.')+'</p>' : '')+
    changes.map(({old,date})=>{
      const min = old.start ? new Date(Date.parse(old.start)+86400000).toISOString().slice(0,10) : '';
      return '<label>'+esc(old.name)+'<input type="date" required min="'+esc(min)+'" value="'+esc(date)+'"></label>';
    }).join('')+
    '<button value="archive">'+copyFor('Сохранить с историей','Save with history')+'</button>'+
    '<button value="correct" class="secondary" formnovalidate>'+copyFor('Только исправить настройки','Just correct settings')+'</button>'+
    '<button value="cancel" class="secondary" formnovalidate>'+copyFor('Отмена','Cancel')+'</button></form>';
  dialog.returnValue = '';
  await new Promise(resolve=>{
    dialog.addEventListener('close',resolve,{once:true});
    dialog.showModal();
  });
  if (dialog.returnValue!=='archive') return dialog.returnValue==='correct';
  const dates = dialog.querySelectorAll('input');
  options.pv_history = [...(options.pv_history || meta.pv_history.value || [])];
  changes.forEach(({old,index},i)=>{
    const until = dates[i].value;
    options.pv_history.push({...old,until});
    if (index<0) options.panel_start = until;
    else options.extra_pv_arrays[index].start = until;
  });
  return true;
}
function renderArrays(items, pending) {
  const root = document.getElementById('pv-editor');
  const orders = pvRows().map(row=>row.dataset.order);
  const meta = Object.fromEntries(items.map(m=>[m.key,m]));
  wireObserver?.disconnect();
  root.replaceChildren();
  if (!meta.extra_pv_arrays || !meta.panel_kwp) return;
  root.dataset.search = 'инверторы и массивы inverters and arrays аккумулятор батарея батареи акб battery soc capacity_kwh солнечные панели solar panels panel_kwp panel_tilt_deg panel_azimuth_deg panel_inverter extra_pv_arrays';
  const owners = pvOwners();
  const edits = Object.fromEntries(pending.map(e=>[e.key,e.value]));
  const main = savedMainArray(meta);
  const arrays = meta.extra_pv_arrays.value || [];
  const notices = document.getElementById('pv-start-notice');
  const changes = meta.panel_start?.changes || {};
  const pendingStarts = [main,...arrays].filter(a=>changes[a.mppt]);
  notices.hidden = !pendingStarts.length;
  notices.innerHTML = pendingStarts.map(a=>{
    const {date,before,after} = changes[a.mppt];
    return '<b>'+copyFor('Возможное подключение массива','Possible array installation')+
      ' · '+esc(a.name)+' · '+esc(date)+' · '+displayNumber(before,2)+' → '+displayNumber(after,2)+
      copyFor(' кВтп',' kWp')+'</b>';
  }).join('')+
    '<button class="secondary" data-open-arrays>'+
    copyFor('Проверить даты','Review dates')+'</button>';
  const original = arrays.map(a=>({name:a.name,inverter:a.inverter||'',kwp:a.kwp,tilt_deg:a.tilt_deg,azimuth_deg:a.azimuth_deg,tilt_schedule:a.tilt_schedule||'',mppt:a.mppt||'',start:a.start||''}));
  root.innerHTML = stationSummary()+
    '<p class="muted">'+copyFor('Добавляйте массив к тому инвертору, куда подключены панели. Для каждой ориентации создайте отдельный массив.',
      'Add each array to the inverter it connects to. Use a separate array for each orientation.')+'</p>'+
    '<div id="pv-topology"></div><div id="pv-topology-error" class="field-error" hidden></div><div id="bank-summary" class="bank-info"><b></b><span></span><div id="shared-bank"></div></div>'+
    '<div id="opt-extra_pv_arrays" class="optinput" data-key="extra_pv_arrays" data-type="arrays">'+
    owners.map((name,i)=>'<section class="pv-inverter"><div class="pv-head"><div><small>'+ (i===0?copyFor('Основной','Primary'):copyFor('Дополнительный','Additional'))+
      '</small><h4>'+esc(name)+'</h4></div><b></b></div>'+quickInverter(i,pendingInverter && i===owners.length-1)+
      '<div class="bank-slot"></div><div class="pv-rows" data-empty="'+copyFor('Нет массивов. Добавьте панели, если они подключены к этому инвертору.','No arrays. Add panels if connected to this inverter.')+'"></div>'+
      '<button class="pv-add" type="button" data-click="addArray">＋ '+esc(t('arr_add'))+'</button>'+
      '<button type="button" class="pv-sensors" data-click="editSensors" data-index="'+i+'">'+copyFor('Датчики','Sensors')+' ↗</button></section>').join('')+'</div>'+
    '<div class="pv-foot"><span>'+copyFor('Наклон от горизонтали. Азимут от севера по часовой стрелке.','Tilt from horizontal. Azimuth clockwise from north.')+
    '</span><button class="secondary" type="button" data-click="addInverter" '+(pendingInverter?'disabled':'')+'>＋ '+(pendingInverter ? copyFor('Сначала сохраните инвертор','Save this inverter first') : esc(t('inv_add')))+'</button></div>';
  const history = meta.pv_history?.value || [];
  root.insertAdjacentHTML('beforeend','<details id="pv-archive"><summary>'+copyFor('История панелей','PV history')+' · '+history.length+'</summary>'+
    '<p class="muted">'+copyFor('Укажите прежние параметры и первый день работы в новом составе. В карточке выше измените параметры массива или удалите его при демонтаже. Для замены на том же входе сохраните ID датчика MPPT.',
    'Enter the old settings and the first day with the new setup. Update the array above or remove it if retired. Keep the MPPT ID for replacements on the same input.')+
    '</p><div id="opt-pv_history" class="optinput" data-type="history" data-key="pv_history"></div>'+
    '<button type="button" class="secondary" data-click="addPastArray">'+copyFor('Добавить прошлый период','Add previous period')+'</button></details>');
  const past = document.getElementById('opt-pv_history');
  past.innerHTML = history.map(pastArrayRow).join('');
  past.dataset.original = optionSnapshot(past);
  if (edits.pv_history) {
    past.innerHTML = edits.pv_history.map(pastArrayRow).join('');
    past.parentElement.open = true;
  }
  const topology = document.getElementById('opt-inverter_topology')?.closest('.optrow');
  if (topology) root.querySelector('#pv-topology').append(topology);
  const layout = document.getElementById('opt-battery_layout')?.closest('.optrow');
  if (layout) root.querySelector('#pv-topology').append(layout);
  const slotsForBanks = root.querySelectorAll('.bank-slot');
  slotsForBanks.forEach((slot,i)=>{
    const prefix = i ? 'extra_inverters.'+(i-1)+'.' : '';
    const key = prefix+'capacity_kwh';
    const value = (i ? meta.battery_layout?.capacities?.[i-1] : meta.capacity_kwh?.value) ?? '';
    slot.innerHTML = '<div class="bank-fields"><label>'+copyFor('АКБ, кВт·ч','Battery, kWh')+
      '<input class="optinput" id="opt-'+key+'" data-key="'+key+'" data-type="float" inputmode="decimal" data-original="'+esc(value)+'" value="'+esc(value)+'">'+
      '<small></small></label><label>'+copyFor('Датчик заряда, %','SOC sensor, %')+
      '<input data-soc="'+prefix+'entity_battery_soc" data-entity-picker autocomplete="off" autocapitalize="none" spellcheck="false" data-input="editLinkedField"><small></small><small class="reading"></small></label></div>';
  });
  root.querySelector('#opt-extra_pv_arrays').dataset.original = JSON.stringify(original);
  const slots = root.querySelectorAll('.pv-rows');
  const append = (a,order) => slots[Math.max(0,owners.indexOf(a.inverter))].insertAdjacentHTML('beforeend',pvRow(a,order,owners,meta));
  if ('panel_tilt_schedule' in edits) main.tilt_schedule = edits.panel_tilt_schedule;
  append(main,null);
  if (edits.extra_pv_arrays) edits.extra_pv_arrays.forEach((a,i)=>append(a,orders[i] ?? i));
  else arrays.forEach(append);
}

function editSensors(index) {
  if (setupStep>=0) showSetupStep(-1);
  document.getElementById('settings-search').value = '';
  filterSettings();
  document.getElementById('entscard').open = true;
  const input = document.querySelector('#ents [data-key="'+(index?'extra_inverters.'+(index-1)+'.name':'entity_pv_power')+'"]');
  input?.focus();
  input?.scrollIntoView({block:'center'});
}
function addArray(button) {
  const slots = [...document.querySelectorAll('.pv-rows')];
  const slot = button.previousElementSibling;
  const owners = pvOwners();
  const rows = pvRows();
  const names = [document.getElementById('opt-panel_name').value.trim(), ...readArrays().map(a=>a.name)];
  let n = 2;
  const name = () => copyFor('Массив ','Array ')+n;
  while (names.includes(name())) n++;
  const item = {name:name(),inverter:owners[slots.indexOf(slot)],kwp:1,tilt_deg:30,azimuth_deg:180};
  const saved = JSON.parse(document.getElementById('opt-extra_pv_arrays').dataset.original);
  const order = Math.max(saved.length,Number(rows.at(-1)?.dataset.order ?? -1)+1);
  slot.insertAdjacentHTML('beforeend',pvRow(item,order,owners,{}));
  onOptionInput();
  slot.lastElementChild.querySelector('input').select();
}
function removeArray(button) {
  button.closest('.pv-row').remove();
  onOptionInput();
}
function moveArray(select) {
  const row = select.closest('.pv-row');
  const target = document.querySelectorAll('.pv-rows')[select.selectedOptions[0].dataset.index];
  if (target) {
    target.append(row);
    select.focus();
    row.scrollIntoView({block:'nearest'});
  }
  onOptionInput();
}
function pointArray(select) {
  select.closest('.pv-row').querySelector('[data-max="360"]').value = select.value;
  onOptionInput();
}

function linkedField(input) {
  return document.querySelector('#ents [data-key="'+(input.dataset.soc || input.dataset.link)+'"]');
}

function editLinkedField(input) {
  const original = linkedField(input);
  if (original) {
    original.value = input.value;
    onEntityInput();
  }
}

function updateBanks() {
  const layout = document.getElementById('opt-battery_layout');
  if (!layout) return;
  const slots = document.querySelectorAll('.bank-slot');
  layout.disabled = slots.length === 1 && layout.value === 'shared';
  const separate = layout.value === 'separate';
  const first = document.getElementById('opt-capacity_kwh').closest('.bank-fields');
  const target = separate ? slots[0] : document.getElementById('shared-bank');
  if (first.parentElement !== target) target.append(first);
  const summary = document.getElementById('bank-summary');
  const sensors = new Set();
  const banks = [];
  function error(input, message) {
    input.setCustomValidity(message);
    input.nextElementSibling.textContent = message;
  }
  slots.forEach((slot,i)=>{
    const fields = i ? slot.firstElementChild : first;
    const active = !i || separate;
    fields.hidden = !active;
    const capacity = fields.querySelector('.optinput');
    const soc = fields.querySelector('[data-soc]');
    capacity.disabled = !active;
    const source = linkedField(soc);
    soc.disabled = !active || !source;
    if (source && soc.value !== source.value) soc.value = source.value;
    const raw = capacity.value.trim().replace(',','.');
    const valid = /^(?:\d+\.?\d*|\.\d+)$/.test(raw) && +raw>=1 && +raw<=200;
    error(capacity, active && !valid ? copyFor('От 1 до 200','From 1 to 200') : '');
    const id = soc.value.trim();
    error(soc, separate && !/^[a-z_][a-z0-9_]*\.[a-z0-9_]+$/.test(id) ? copyFor('Выберите датчик SOC','Select SOC sensor') :
      separate && sensors.has(id) ? copyFor('Этот датчик уже выбран','Sensor already used') : '');
    const reading = fields.querySelector('.reading');
    const saved = lastSetup.checks.find(c=>c.key===soc.dataset.soc && c.entity===id);
    const value = saved?.state;
    const known = saved?.status==='ok' && value!=null && value!=='' && Number(value)>=0 && Number(value)<=100;
    reading.classList.toggle('unknown', !known);
    reading.textContent = !id ? '' : known ? copyFor('При проверке ','Last check ')+displayNumber(+value,1)+'%' :
      saved ? copyFor('Нет показаний','No reading') : copyFor('Проверим после сохранения','Checked after saving');
    if (active) banks.push({kwh:valid ? +raw : null, sensor:id, soc:known ? +value : null});
    sensors.add(id);
  });
  const {capacity:total, soc:charge} = PanelState.bankSummary(banks);
  document.getElementById('station-banks').textContent = (Number.isFinite(total) ? displayNumber(total,3) : '—')+' '+copyFor('кВт·ч','kWh');
  document.getElementById('station-inverters').textContent = copyFor('Инверторы · ','Inverters · ')+slots.length;
  summary.querySelector('b').textContent = (separate ? copyFor('Отдельные АКБ · общий план','Separate batteries · one plan') : copyFor('Общая АКБ','Shared battery'));
  if (charge != null) summary.querySelector('b').textContent += copyFor(' · заряд ', ' · charge ')+displayNumber(charge,1)+'%';
  summary.querySelector('span').textContent = separate
    ? copyFor('Одна нагрузка и одинаковые цели заряда. Общий SOC учитывает ёмкость каждой АКБ. Для каждого инвертора укажите свой датчик.',
      'One load and common targets. SOC is weighted by capacity. Choose a different sensor for each battery.')
    : copyFor('Укажите ёмкость всей батареи один раз и выберите датчик основного инвертора.',
      'Enter the full capacity once and select the primary inverter’s SOC sensor.');
  if (layout.value !== layout.dataset.original) {
    summary.querySelector('span').textContent += separate
      ? copyFor(' Проверьте ёмкость первой АКБ. Раньше здесь была ёмкость всей системы.',
        ' Check the first pack capacity. This used to be the total for the site.')
      : copyFor(' Проверьте общую ёмкость. Раньше здесь была ёмкость первой АКБ.',
        ' Check the total capacity. This used to be the first pack capacity.');
  }
  return banks;
}

function updateArrayTotal() {
  const box = document.getElementById('arrays-total');
  if (!box) return;
  const banks = updateBanks();
  const owners = pvOwners();
  const topology = document.getElementById('opt-inverter_topology');
  if (topology) {
    const mismatch = (topology.value === 'single') !== (owners.length === 1);
    const message = owners.length === 1
      ? copyFor('Сначала добавьте второй инвертор.', 'Add a second inverter first.')
      : copyFor('Для нескольких инверторов выберите параллельную или независимую схему.', 'Choose parallel or independent for multiple inverters.');
    topology.setCustomValidity(mismatch ? message : '');
    const note = document.getElementById('pv-topology-error');
    note.textContent = topology.validationMessage;
    note.hidden = !mismatch;
  }
  const names = owners.map((name,i)=>document.querySelector('#ents [data-key="extra_inverters.'+(i-1)+'.name"]')?.value.trim() || name);
  const labels = [...document.querySelectorAll('#pv-editor [data-array-name]')].map(el=>el.value.trim());
  function check(el, message) {
    el.setCustomValidity(message);
    el.nextElementSibling.textContent = message;
    el.setAttribute('aria-invalid',String(!!message));
  }
  let total = 0;
  document.querySelectorAll('.pv-inverter').forEach((card,i)=>{
    card.querySelector('h4').textContent = names[i] || t('inv_new');
    updateQuickFields(card,names,i);
    let capacity = 0;
    for (const row of card.querySelectorAll('.pv-row')) {
      const label = row.querySelector('[data-array-name]');
      if (label) {
        const name = label.value.trim();
        check(label,!name ? copyFor('Укажите название','Name required') :
          labels.filter(n=>n===name).length>1 ? copyFor('Название уже занято','Name already used') : '');
      }
      const select = row.querySelector('[data-owner]');
      for (const opt of select.options) {
        const idx = opt.dataset.index;
        if (idx == null) continue;
        opt.textContent = names[idx];
        if (pendingInverter && +idx === owners.length-1) opt.value = owners[idx];
      }
      check(select,select.selectedOptions[0]?.dataset.index == null ? copyFor('Выберите инвертор','Select an inverter') : '');
      const values = [...row.querySelectorAll('[data-min]')].map(el=>{
        const raw = el.value.trim().replace(',','.');
        const value = Number(raw);
        const valid = /^(?:\d+\.?\d*|\.\d+)$/.test(raw) && value>=+el.dataset.min && value<=+el.dataset.max;
        check(el,valid?'':copyFor('Введите от ','Enter ')+el.dataset.min+copyFor(' до ',' to ')+el.dataset.max);
        return valid ? value : null;
      });
      const [power,tilt,angle] = values;
      capacity += power ?? NaN;
      row.querySelector('.pv-dir').value = angle == null ? '' : Math.round(angle/45)%8*45;
      row.querySelector('.needle').setAttribute('transform','rotate('+(angle||0)+' 22 22)');
      row.querySelector('.pv-tilt g').setAttribute('transform','rotate('+(-(row.dataset.tilt ?? tilt))+' 10 36)');
    }
    card.querySelector('b').textContent = (Number.isFinite(capacity) ? displayNumber(capacity,3) : '—')+' '+copyFor('кВтп','kWp');
    total += capacity;
  });
  box.textContent = (Number.isFinite(total) ? displayNumber(total,3) : '—')+' '+copyFor('кВтп','kWp');
  if (banks) renderConnections(banks);
}

function optionValue(element) {
  if (element.dataset.type === "loads") return readFlexibleLoads(element);
  if (element.dataset.type === "arrays") return readArrays();
  if (element.dataset.type === "history") return [...element.children].map(row=>Object.fromEntries(
    [...row.querySelectorAll('[data-past]')].map(el=>[el.dataset.past,el.value.trim()])));
  return element.type === "checkbox" ? element.checked : element.value.trim();
}

function optionSnapshot(element) {
  const value = optionValue(element);
  return element.dataset.type === "loads" || ["arrays","history"].includes(element.dataset.type) ? JSON.stringify(value) : typeof value === "boolean" ? (value ? "1" : "0") : value;
}

function renderOptions(groups) {
  // Don't clobber unsaved edits with the periodic refresh.
  const pending = captureEdits(".optinput");
  const expanded = new Set([...document.querySelectorAll('.optgroup[open]')].map(g=>g.dataset.group));
  const fields = groups.map(group=>({...group, items:group.items.map(item=>item.type==='loads'
    ? {...item,value:(item.value||[]).map(normalizedLoad)} : item)}));
  mountOptions(fields,expanded);
  renderArrays(groups.flatMap(g=>g.items),pending);
  restoreEdits(pending, ".optinput");
  const owner = document.getElementById('opt-panel_inverter');
  if (owner && owner.selectedOptions[0]?.dataset.index != null) {
    const row = owner.closest('.pv-row');
    document.querySelectorAll('.pv-rows')[owner.selectedOptions[0].dataset.index].prepend(row);
  }
  onOptionInput(); filterSettings();
}

function onOptionInput() {
  updateTiltPreviews();
  document.querySelectorAll(".optinput").forEach(el => {
    const now = optionSnapshot(el);
    const dirty = !el.disabled && now !== el.dataset.original;
    el.classList.toggle("changed", dirty);
  });
  document.getElementById("optssave").style.display = "none";
  updateSavebar();
  scheduleValidation();
}

function updateTiltPreviews() {
  document.querySelectorAll('#pv-editor .pv-season').forEach(editor=>{
    const tilt = updateTiltEditor(editor);
    const row = editor.closest('.pv-row');
    if (tilt == null) delete row.dataset.tilt;
    else row.dataset.tilt = tilt;
  });
  updateArrayTotal();
}

async function saveOptions() { return saveSettings(); }


let addonInfo = {};
async function loadAddonInfo() {
  try {
    addonInfo = await fetch("api/addon").then(r => r.ok ? r.json() : {});
    renderAddonInfo(addonInfo);
  } catch (e) { console.error(e); }
}

function renderAddonInfo(info) {
  document.getElementById("addoncard").hidden = !info.slug;
  if (!info.slug) return;
  document.getElementById("sidebar-link").checked = !!info.ingress_panel;
  document.getElementById("sidebar-link").disabled = !info.ingress;
  document.getElementById("addon-instance").textContent =
    t("addon_instance", {name: info.name || "", slug: info.slug, version: info.version || ""});
}

async function setSidebarLink(box) {
  box.disabled = true;
  try {
    const response = await fetch("api/addon/sidebar", {method: "POST",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({enabled: box.checked})});
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || response.status);
  } catch (e) { alert(t("save_failed") + e.message); }
  await loadAddonInfo();
}

async function loadSetup() {
  try {
    const readSetup = async url => {
      const response = await fetch(url);
      if (!response.ok) throw new Error("Settings: " + response.status);
      const data = await response.json();
      if (data.error) throw new Error(data.error);
      return data;
    };
    const [ents, opts] = await Promise.all([
      readSetup("api/entities"),
      readSetup("api/options"),
    ]);
    if (!Array.isArray(ents.checks) || !Array.isArray(opts.groups)) throw new Error("Invalid settings response");
    lastSetup = {checks: ents.checks, groups: opts.groups};
    renderEntities(lastSetup.checks);
    renderOptions(lastSetup.groups);
    setupError = false;
    renderGuide();
    if (!offeredSetup && lastSetup.groups.length && lastSetup.checks.length) {
      offeredSetup = true;
      if (PanelState.stationCheck(lastSetup).fresh && !document.getElementById('view-now').hidden) {
        selectTab('settings');
        showSetupStep(0);
      }
    }
    renderOverview();
  } catch (e) { console.error(e); setupError = true; renderOverview(); }
}


// Dynamic editor rows can move between banks without losing the current input.
// Delegate within Settings only. Never evaluate actions from the station.
function settingsAction(event){
 const el=event.target.closest('[data-'+event.type+']')
 if (!el || !event.currentTarget.contains(el)) return
 const i=Number(el.dataset.index)
 switch(el.dataset[event.type]){
 case 'removeTilt':el.parentElement.remove();return onOptionInput()
 case 'confirmStart':return setArrayStart(el,true)
 case 'editStart':return setArrayStart(el,false)
 case 'jumpTopology':return jumpSettings('pv-topology')
 case 'removeInverter':return removeInverter(i,el)
 case 'advanceSetup':return advanceSetup(i)
 case 'showSetupStep':return showSetupStep(i)
 case 'openSetting':return openSetting(el.dataset.target)
 case 'editSensors':return editSensors(i)
 case 'addPastArray':return addPastArray({})
 case 'addFlexibleLoad':return changeLoads()
 case 'addInverter':return addInverter()
 case 'onEntityInput':return onEntityInput()
 case 'onOptionInput':return onOptionInput()
 case 'renderDiscoveryPreview':return renderDiscoveryPreview()
 case 'returnToArrays':return returnToArrays()
 case 'onDiscoveryMaster':return onDiscoveryMaster(el)
 case 'removeFlexibleLoad':return changeLoads(el.closest('.flexload-row'))
 case 'addTilt':return addTilt(el)
 case 'pointArray':return pointArray(el)
 case 'archiveArray':return archiveArray(el)
 case 'moveArray':return moveArray(el)
 case 'editLinkedField':return editLinkedField(el)
 case 'removeArray':return removeArray(el)
 case 'addArray':return addArray(el)
 }
}

export { addInverter, addonInfo, cancelSettings, discoverySyncSave, filterSettings, focusSettingError, initEntityPicker, jumpSettings, lastSetup, loadAddonInfo, loadSetup, onOptionInput, renderAddonInfo, renderDiscoveryPreview, renderEntities, renderOptions, saveDiscovery, saveEntities, saveOptions, saveSettings, searchEntities, setSidebarLink, settingsAction, setupError, updateTiltPreviews };
