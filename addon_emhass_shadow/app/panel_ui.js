/* Navigation and presentation only. Settings use the existing Supervisor API. */
// The stored master names are Russian constants; English shows them translated (display only).
const MASTER_NAMES_EN = {'Инвертор 1': 'Inverter 1', 'Поле 1': 'Array 1'};
const dispName = name => (LANG === 'en' && MASTER_NAMES_EN[name]) || name;
const PANEL_I18N = {
  ru: {
    journal_title:'Журнал команд инвертора', journal_time:'Время', journal_parameter:'Параметр',
    journal_change:'Было → цель', journal_result:'Проверка через 6 минут', journal_none:'Команд пока нет',
    journal_top:'Чаще всего за 24 часа меняли {id} · попыток {n}', journal_soc:'Цель SOC', journal_flag:'Заряд из сети',
    reason_bms:'Калибровка BMS', reason_charging:'Перед зарядом из сети', reason_plan:'План батареи', reason_reserve:'Резерв на отключение',
    check_pending:'Ждём повторной проверки', check_failed:'Не подтверждено', check_verified:'Совпало при повторном чтении',
    check_changed:'Значение изменилось', check_superseded:'Заменено новой командой',
    conflict:'Значение повторно изменилось после команды. Проверьте другие автоматизации для {id}.',
    application_held:'Часть целей отложена по правилам записи', zone_held:'{v}% · пока не записано',
    saved_title:'Экономия на импорте за 24 часа', saved_note:'Оценка в единицах тарифа по сравнению с домом без батареи. Только полные интервалы с сетью. Пересчёт использует измеренные солнце и нагрузку. Остаток включает изменения плана и работу инвертора. Изменение заряда батареи за это время в деньги не переведено.',
    saved_empty:'Пока нет 24 часов с полными замерами и сетью.', saved_plan:'План', saved_actual:'По счётчику',
    saved_impact:'Поправка прогноза', saved_rest:'Остаток', saved_from:'Начало', saved_replay:'Пересчёт', saved_soc:'Заряд батареи, п.п.',
    weather_title:'Сравнение источников солнца', weather_on:'Смесь улучшила прогноз на проверке на {gain}%.',
    weather_off:'Смесь пока не улучшила прогноз. Используется Auto.', weather_collecting:'Копим данные за 7 дней и 24 солнечных часа.',
    weather_unavailable:'Недостаточно свежих данных. Сравнение пропущено.', weather_weight:'Вес', weather_model:'Модель',
    weather_error:'Средняя ошибка, кВт', weather_samples:'Сравнимых часов {h} за {d} дн.',
    horizons_title:'Средняя ошибка по часам', horizons_note:'Последние 14 дней · кВт и число измеренных часов',
    band_next4:'Ближайшие 4 часа', band_today:'До полуночи', band_tomorrow:'Завтра', band_night:'Перед дешёвым тарифом',
    band_label:'Прогноз', band_pv:'Солнце', band_load:'Дом',
    shadow_plan_title:'Теневой план батареи',
    tab_now:'Сейчас', tab_history:'История', tab_settings:'Настройки',
    overview_battery:'Батарея', autonomy_unknown:'Недостаточно данных для оценки',
    snapshot_at:'Снимок при расчёте: {v}',
    plan_details:'Подробности плана', plan_full:'Полный отчёт', opt_effective:'Сейчас используется {v} — выучено автонастройкой',
    chart_expand:'Развернуть', chart_close:'Закрыть ✕',
    settings_search:'Поиск настроек', settings_advanced:'Расширенные',
    settings_shared:'Изменения сохраняются в общую конфигурацию аддона.',
    addon_title:'Аддон в Home Assistant', sidebar_link:'Ссылка в боковом меню Home Assistant',
    addon_instance:'Настройки сохраняются в аддон «{name}» (slug {slug}, версия {version}).',
    settings_no_results:'Настройки не найдены. Измените запрос.', settings_unsaved:'Есть несохранённые изменения',
    settings_load_error:'Не удалось обновить настройки. Ваши правки сохранены в форме; попробуйте позже.',
    btn_cancel:'Отменить', setting_help:'Подробнее', open_settings:'Открыть настройки',
    empty_now:'Первого плана ещё нет. Проверьте сенсоры в настройках и запустите расчёт.',
    grid_on:'Сеть есть', grid_off:'Сеть отключена', grid_unknown:'Состояние сети неизвестно',
    mode_unknown:'Режим загружается', report_time:'Расчёт: {v}', report_missing:'Расчёта ещё нет',
    application_verified:'Home Assistant принял команды', application_unchanged:'По последнему расчёту изменений не требовалось', application_paused:'Сети нет — в инвертор не пишем',
    application_error:'Есть неподтверждённые изменения', application_pending:'Ожидается расчёт в режиме управления',
    application_unknown:'Подтверждение применения недоступно', application_shadow:'План только для ознакомления',
    plan_stale:'План устарел — требуется пересчёт. Показан последний доступный снимок.',
    connection_lost:'Нет связи с аддоном. Показаны последние полученные данные.',
    panel_error:'Страница не смогла показать данные ({v}). Обновите страницу без кэша; если не помогло — перезапустите аддон и пришлите этот текст.',
    reserve_shortfall:'Резерв не помещается в батарею: не хватает {v} кВт·ч.',
    floor_relaxed:'Расчёт не смог обеспечить требуемый резерв. Проверьте подробности плана.',
    outage_alert:'Электросеть отключена. Автономия — оценка по нагрузке на момент расчёта.',
    write_alert:'Не все изменения подтверждены инвертором. Проверьте отчёт и привязки управления.',
    weather_archived:'Погода взята из архива; прогноз может быть менее актуальным.',
    weather_none:'Данных погоды нет (ни из интернета, ни из архива): солнце в плане принято нулевым.',
    snow_closed:'Прогноз солнца обнулён: панели почти ничего не дают, на них лежит снег. Вернётся сам, когда выработка покажет, что панели чистые.',
    snow_reduced:'Ожидаемый прогноз солнца на 24 часа снижен на {p}%: на панелях может лежать снег{d}. Толщина слоя неизвестна, поэтому сценарии разведены: «пасмурно» — без солнца, пока снег не сойдёт, «ясно» — как без снега. Сход считается по погоде и наклону панелей; выработка уточнит раньше.',
    snow_layer:' (слой ≈{v} см)',
    snow_since:' Снег шёл {t}; светлых часов с тех пор: {n}.', snow_best:' Лучший час дал {v} кВт — этого мало для подтверждения.',
    snow_unmeasured:'Шёл снег, но выработка панелей не измеряется — проверить, чисты ли они, нечем. Прогноз солнца оставлен как есть; проверьте датчики мощности солнца у каждого инвертора.',
    decision_title:'Что запланировано', ser_load_actual:'Потребление — факт', ser_load_forecast:'Потребление — прогноз',
    ser_solcast:'Солнце — Solcast',
    th_curtailment_loss:'Ограничение солнца, оценка',
    overview_battery:'Батарея сейчас', battery_autonomy:'Без сети хватит на ≈{h} ч',
    battery_spend:'Можно потратить ≈{v} кВт·ч', battery_floor_hint:'Нижний предел {f}% (оранжевая метка): ниже него батарея не разряжается, «можно потратить» считается до него.',
    battery_note:'«Без сети хватит» — если сеть пропадёт прямо сейчас: расчёт для важных приборов ({kw} кВт), без подзарядки от солнца.',
    solar_range_hint:'Пасмурно и ясно — границы прогноза: в 8 случаях из 10 выработка окажется между ними.', range_low:'пасмурно', range_mid:'ожидаем', range_high:'ясно',
    application_deferred:'Изменений ждут записи: {n}', writes_count:'Команд HA: сегодня {d}, за 7 дней {w}',
    q_outage:'Если отключат свет', q_solar:'Солнце на 24 часа', q_solar_today:'Солнце сегодня',
    when_today:'Сегодня, {d}', when_24h:'{a} → {b}', when_calc:'По расчёту {t}', when_night:'Ночь {a} → {b}',
    battery_today:'Сегодня, {d}: заряд от {min}% до {max}% (факт и план)',
    outage_today_none:'Сегодня, {d}: сеть не пропадала', outage_today_hours:'Сегодня, {d}: без сети ≈{h} ч', q_night:'Ночной заряд из сети',
    outage_reserve:'Резерв {v} кВт·ч', outage_none:'Резерв не держим',
    outage_covered:'В батарее он есть: доступно ≈{v} кВт·ч, хватит на ≈{h} ч',
    outage_short:'Сейчас в батарее меньше: доступно ≈{v} кВт·ч, хватит на ≈{h} ч',
    outage_unknown:'Сколько доступно в батарее — неизвестно',
    outage_quiet_ok:'Отключений давно не было. Если отключат сейчас — батареи хватит на ≈{h} ч',
    outage_quiet:'Отключений давно не было — держим только минимальный заряд',
    outage_why_series:'Идёт серия отключений: {kw} кВт критической нагрузки × {h} ч', outage_until:', держим до {v}',
    outage_why_baseline:'Постоянный запас: {kw} кВт критической нагрузки × {h} ч',
    outage_now_enough:'Отключение идёт: батареи хватит ещё на ≈{h} ч, этого достаточно',
    outage_now_short:'Отключение идёт: батареи хватит на ≈{h} ч, не хватает {v} кВт·ч — снизьте нагрузку на {kw} кВт',
    outage_not_fit:'Резерв не помещается в батарею: не хватает {v} кВт·ч',
    solar_value:'≈{v} кВт·ч', solar_unknown:'Прогноза нет', solar_forecast:'Прогноз {v} кВт·ч',
    solar_now:'Выработано {done} · с учётом факта ожидаем за день ≈{pv} кВт·ч',
    solar_split:'В дом ≈{home}, в батарею ≈{batt}, некуда деть ≈{lost} кВт·ч',
    solar_vs_load:'Потребление за то же время ≈{v} кВт·ч', solar_vs_load_today:'Потребление за сегодня ≈{v} кВт·ч',
    solar_split_today:'До конца дня: в дом ≈{home}, в батарею ≈{batt}, некуда деть ≈{lost} кВт·ч',
    solar_today_done:'С полуночи выработано ≈{done} кВт·ч, до конца дня ожидается ≈{ahead} кВт·ч',
    solar_range_hint_today:'Пасмурно и ясно — уже выработанное плюс границы прогноза на остаток дня: в 8 случаях из 10 итог дня окажется между ними.', solar_room:'Батарея опустится до {v}% к {t} — это место под солнце',
    solar_tomorrow_short:'Завтра: солнце ≈{pv}, потребление ≈{load} кВт·ч — не хватит ≈{gap} кВт·ч',
    solar_tomorrow_ok:'Завтра: солнце ≈{pv}, потребление ≈{load} кВт·ч — солнца хватит',
    night_charge:'≈{v} кВт·ч', night_charge_to:'≈{v} кВт·ч, до {pct}%', night_none:'Не нужен', night_no_tariff:'Тариф не задан', night_no_plan:'Плана нет',
    night_why_gap:'Завтра солнца не хватит на ≈{v} кВт·ч — докупаем ночью по дешёвому тарифу',
    night_why_charge:'Ночью дешевле: батарея покроет дорогие часы',
    night_why_none:'План ничего не докупает ночью: батареи и солнца хватает на дорогие часы',
    night_why_no_tariff:'Цена одинаковая весь день — батарея заряжается только от солнца',
    night_why_no_plan:'Оптимизатор не рассчитал план — действуют только резервные пороги',
    night_margin:'из них запас на пасмурный день ≈{v} кВт·ч',
    night_cost:'Сутки обойдутся в {cost}, без батареи было бы {base} — экономия {save} (в единицах тарифа)',
    night_scenario_p10:'Расчёт на пасмурный день', night_scenario_p50:'Расчёт на средний день', night_scenario_p90:'Расчёт на солнечный день',
    night_calibration:'Калибровка батареи: заряд до 100% в {v}',
    head_outage_now:'Сеть отключена — батарея питает дом.',
    head_night_charge:'Ночью докупим из сети ≈{v} кВт·ч по дешёвому тарифу.', head_night_charge_to:'Ночью зарядим батарею из сети до {pct}% (≈{v} кВт·ч по дешёвому тарифу).',
    head_night_none:'Ночной заряд из сети не нужен.', head_no_tariff:'Батарея заряжается только от солнца.',
    head_no_plan:'Оптимизатор не рассчитал план — держим резервные пороги.',
    head_solar:'Солнце за 24 часа даст ≈{pv} кВт·ч при потреблении ≈{load} кВт·ч.',
    head_solar_today:'С учётом уже выработанного солнце сегодня даст ≈{pv} кВт·ч при потреблении ≈{load} кВт·ч.',
    head_solar_today_lost:'С учётом уже выработанного солнце сегодня даст ≈{pv} кВт·ч при потреблении ≈{load} кВт·ч; ≈{lost} кВт·ч некуда деть.',
    head_solar_lost:'Солнце за 24 часа даст ≈{pv} кВт·ч при потреблении ≈{load} кВт·ч; ≈{lost} кВт·ч некуда деть.',
    head_reserve_ok:'На случай отключения держим {v} кВт·ч (≈{h} ч) — в батарее они есть.',
    head_reserve_short:'На случай отключения нужно {v} кВт·ч (≈{h} ч) — сейчас в батарее меньше.',
    head_reserve:'На случай отключения держим {v} кВт·ч (≈{h} ч).',
    head_quiet:'Отключений давно не было — резерв не держим.',
    head_written:'Записано в инвертор: {v}', head_shadow:'В инвертор ничего не пишется: это совет. Включить запись — в настройках.',
    head_deferred_plain:'Изменений ждут следующей записи: {n}.',
    head_errors:'Не записано: {v}', head_unchanged:'В инверторе уже стоят значения плана.', head_paused:'Сети нет: в инвертор не пишем — без сети он не смотрит на зоны. Запишем, когда сеть вернётся.',
    zones_title:'Зоны инвертора по времени', th_cur_soc:'Сейчас в инверторе', th_zone_plan:'По плану', th_zone_charge:'Заряд из сети',
    hint_zone_plan:'Значение, которое аддон запишет в зону (в теневом режиме — записал бы). Это и нижний порог разряда, и цель заряда из сети, если заряд из сети в зоне включён.',
    hint_zone_charge:'Будет ли в этой зоне включён заряд батареи из сети.',
    zones_note_apply:'Одно значение на зону — то, что аддон записывает в инвертор.', zones_note_shadow:'Одно значение на зону — то, что аддон записал бы в инвертор.',
    zones_note_fallback:'Оптимизатор не рассчитал план: показаны резервные пороги. Аддон только поднимает зоны до них.',
    zone_same:'{v}% — без изменений', zone_unknown:'—', charge_on:'включён', charge_off:'выключен', charge_none:'не управляется',
    zone_why_reserve:'резерв на отключения', zone_why_min:'минимальный заряд', zone_why_plan:'по плану оптимизатора', zone_why_night:'цель заряда в дешёвые часы',
    group_attention:'Требует внимания', group_forecast:'Прогнозы', group_reserve:'Резерв и отключения',
    group_plan:'План и запись в инвертор', group_learning:'Обучение и точность', group_other:'Прочее',
  },
  en: {
    journal_title:'Inverter commands', journal_time:'Time', journal_parameter:'Setting', journal_change:'Before → target',
    journal_result:'Check after 6 minutes', journal_none:'No commands yet', journal_top:'Most frequent in 24 h · {id} · {n} attempts',
    journal_soc:'SOC target', journal_flag:'Grid charge', reason_bms:'BMS calibration', reason_charging:'Before grid charging',
    reason_plan:'Battery plan', reason_reserve:'Outage reserve', check_pending:'Awaiting recheck', check_failed:'Unconfirmed',
    check_verified:'Matched on recheck', check_changed:'Value changed', check_superseded:'Replaced by a new command',
    conflict:'Value changed repeatedly after commands. Check other automations for {id}.',
    application_held:'Write rules held some changes', zone_held:'{v}% · not written yet',
    saved_title:'24-hour import savings', saved_note:'Estimated in tariff units against the same home without a battery. Only complete windows with grid power. Replay uses measured solar and demand. The remainder includes replanning and inverter operation. The change in battery charge over the window is not priced.',
    saved_empty:'Waiting for 24 complete hours with grid power.', saved_plan:'Plan', saved_actual:'Metered', saved_impact:'Forecast adjustment',
    saved_rest:'Remainder', saved_from:'Start', saved_replay:'Replay', saved_soc:'Battery charge, pp',
    weather_title:'Solar weather sources', weather_on:'The blend improved validation error by {gain}%.',
    weather_off:'No proven gain from blending. Using Auto.', weather_collecting:'Collecting 7 days and 24 daylight hours.',
    weather_unavailable:'Fresh data unavailable. Comparison skipped.', weather_weight:'Weight', weather_model:'Model',
    weather_error:'Mean error, kW', weather_samples:'{h} comparable hours over {d} days.',
    horizons_title:'Mean hourly error', horizons_note:'Last 14 days · kW and measured hours',
    band_next4:'Next 4 hours', band_today:'Until midnight', band_tomorrow:'Tomorrow', band_night:'Before cheap rate',
    band_label:'Forecast', band_pv:'Solar', band_load:'Home',
    shadow_plan_title:'Battery shadow plan',
    tab_now:'Now', tab_history:'History', tab_settings:'Settings',
    overview_battery:'Battery', autonomy_unknown:'Not enough data to estimate',
    snapshot_at:'Snapshot at calculation: {v}',
    plan_details:'Plan details', plan_full:'Full report', opt_effective:'In use now: {v} — learned by autotune',
    chart_expand:'Expand', chart_close:'Close ✕',
    settings_search:'Search settings', settings_advanced:'Advanced',
    addon_title:'Add-on in Home Assistant', sidebar_link:'Link in the Home Assistant sidebar',
    addon_instance:'Settings are saved to the add-on “{name}” (slug {slug}, version {version}).',
    settings_shared:'Changes are saved to the shared add-on configuration.',
    settings_no_results:'No matching settings. Try another search.', settings_unsaved:'You have unsaved changes',
    settings_load_error:'Could not refresh settings. Your edits remain in the form; try again later.',
    btn_cancel:'Cancel', setting_help:'Details', open_settings:'Open settings',
    empty_now:'No plan yet. Check the sensors in Settings, then run a calculation.',
    grid_on:'Grid available', grid_off:'Grid outage', grid_unknown:'Grid state unknown',
    mode_unknown:'Loading mode', report_time:'Calculated: {v}', report_missing:'No calculation yet',
    application_verified:'Home Assistant accepted commands', application_unchanged:'No changes needed in the last calculation', application_paused:'No grid — nothing is written to the inverter',
    application_error:'Some changes are unconfirmed', application_pending:'Waiting for a calculation in control mode',
    application_unknown:'Application confirmation unavailable', application_shadow:'Advisory plan only',
    plan_stale:'Plan is overdue for recalculation. Showing the last available snapshot.',
    connection_lost:'Cannot reach the add-on. Showing the last received data.',
    panel_error:'The page could not show the data ({v}). Reload it without the cache; if that does not help, restart the add-on and send this text.',
    reserve_shortfall:'Reserve exceeds battery capacity by {v} kWh.',
    floor_relaxed:'The calculation could not provide the required reserve. Check Plan details.',
    outage_alert:'The grid is down. Autonomy is estimated using the load at calculation time.',
    write_alert:'Some changes were not confirmed by the inverter. Check the report and control bindings.',
    weather_archived:'Weather comes from an archive; the forecast may be less current.',
    weather_none:'No weather data (neither online nor archived): the plan assumes no sun.',
    snow_closed:'The solar forecast is set to zero: the panels produce next to nothing, they are under snow. It returns by itself once production shows clear panels.',
    snow_reduced:'The expected 24-hour solar forecast is cut by {p}%: the panels may be under snow{d}. Its depth is unknown, so the scenarios part ways: overcast has no sun until the snow is gone, clear has no snow at all. The shedding follows the weather and the panel tilt; production settles it sooner.',
    snow_layer:' (a layer of ≈{v} cm)',
    snow_since:' Snow fell {t}; daylight hours since then: {n}.', snow_best:' The best hour gave {v} kW, too little to confirm.',
    snow_unmeasured:'Snow fell, but panel production is not measured, so clear panels cannot be confirmed. The solar forecast is left as it is; check the PV power sensor of every inverter.',
    decision_title:'The plan', ser_load_actual:'Consumption — actual', ser_load_forecast:'Consumption — forecast',
    ser_solcast:'Solar — Solcast',
    th_curtailment_loss:'Solar clipping, estimate',
    overview_battery:'Battery now', battery_autonomy:'Lasts ≈{h} h without the grid',
    battery_spend:'≈{v} kWh can be used', battery_floor_hint:'Lower limit {f}% (the orange mark): the battery is not discharged below it; the usable energy is counted down to it.',
    battery_note:'"Lasts without the grid": if the grid goes down right now, counted for the essential appliances ({kw} kW) without any solar top-up.',
    solar_range_hint:'Overcast and clear are the bounds of the forecast: in 8 cases out of 10 the production falls between them.', range_low:'overcast', range_mid:'expected', range_high:'clear',
    application_deferred:'Changes waiting to be written: {n}', writes_count:'HA commands: today {d}, last 7 days {w}',
    q_outage:'If the grid goes down', q_solar:'Solar, next 24 hours', q_solar_today:'Solar today',
    when_today:'Today, {d}', when_24h:'{a} → {b}', when_calc:'As of the calculation at {t}', when_night:'Night {a} → {b}',
    battery_today:'Today, {d}: charge from {min}% to {max}% (measured and planned)',
    outage_today_none:'Today, {d}: the grid stayed up', outage_today_hours:'Today, {d}: ≈{h} h without the grid', q_night:'Night charge from the grid',
    outage_reserve:'Reserve {v} kWh', outage_none:'No reserve held',
    outage_covered:'The battery has it: ≈{v} kWh available, enough for ≈{h} h',
    outage_short:'The battery holds less now: ≈{v} kWh available, enough for ≈{h} h',
    outage_unknown:'Energy available in the battery is unknown',
    outage_quiet_ok:'No outages for a while. If the grid went down now, the battery would last ≈{h} h',
    outage_quiet:'No outages for a while — only the minimum charge is kept',
    outage_why_series:'An outage series is live: {kw} kW of critical load × {h} h', outage_until:', held until {v}',
    outage_why_baseline:'Standing reserve: {kw} kW of critical load × {h} h',
    outage_now_enough:'Outage in progress: the battery lasts ≈{h} h more, which is enough',
    outage_now_short:'Outage in progress: the battery lasts ≈{h} h, {v} kWh short — shed {kw} kW of load',
    outage_not_fit:'The reserve does not fit in the battery: {v} kWh short',
    solar_value:'≈{v} kWh', solar_unknown:'No forecast', solar_forecast:'Forecast {v} kWh',
    solar_now:'Produced {done} · with that, ≈{pv} kWh expected for the day',
    solar_split:'To the house ≈{home}, to the battery ≈{batt}, nowhere to go ≈{lost} kWh',
    solar_vs_load:'Consumption over the same time ≈{v} kWh', solar_vs_load_today:'Consumption today ≈{v} kWh',
    solar_split_today:'Rest of the day: to the house ≈{home}, to the battery ≈{batt}, nowhere to go ≈{lost} kWh',
    solar_today_done:'Produced since midnight ≈{done} kWh, ≈{ahead} kWh still expected today',
    solar_range_hint_today:'Overcast and clear are what was produced plus the bounds of the forecast for the rest of the day: in 8 cases out of 10 the day ends between them.', solar_room:'The battery goes down to {v}% by {t} — that is room for the sun',
    solar_tomorrow_short:'Tomorrow: solar ≈{pv}, consumption ≈{load} kWh — ≈{gap} kWh short',
    solar_tomorrow_ok:'Tomorrow: solar ≈{pv}, consumption ≈{load} kWh — the sun covers it',
    night_charge:'≈{v} kWh', night_charge_to:'≈{v} kWh, up to {pct}%', night_none:'Not needed', night_no_tariff:'No tariff set', night_no_plan:'No plan',
    night_why_gap:'Tomorrow the sun falls ≈{v} kWh short — bought at night at the cheap rate',
    night_why_charge:'Cheaper at night: the battery covers the expensive hours',
    night_why_none:'The plan buys nothing at night: the battery and the sun cover the expensive hours',
    night_why_no_tariff:'One price all day — the battery charges from the sun only',
    night_why_no_plan:'The optimizer made no plan — only the reserve floors apply',
    night_margin:'of which a dull-day margin ≈{v} kWh',
    night_cost:'The day costs {cost}, without the battery it would be {base} — saving {save} (tariff units)',
    night_scenario_p10:'Sized for a dull day', night_scenario_p50:'Sized for an average day', night_scenario_p90:'Sized for a sunny day',
    night_calibration:'Battery calibration: charge to 100% in {v}',
    head_outage_now:'The grid is down — the battery powers the house.',
    head_night_charge:'Tonight ≈{v} kWh are bought from the grid at the cheap rate.', head_night_charge_to:'Tonight the battery is charged from the grid to {pct}% (≈{v} kWh at the cheap rate).',
    head_night_none:'No night charge from the grid is needed.', head_no_tariff:'The battery charges from the sun only.',
    head_no_plan:'The optimizer made no plan — the reserve floors are kept.',
    head_solar:'The sun gives ≈{pv} kWh over 24 hours against ≈{load} kWh of consumption.',
    head_solar_today:'With what is already produced, the sun gives ≈{pv} kWh today against ≈{load} kWh of consumption.',
    head_solar_today_lost:'With what is already produced, the sun gives ≈{pv} kWh today against ≈{load} kWh of consumption; ≈{lost} kWh have nowhere to go.',
    head_solar_lost:'The sun gives ≈{pv} kWh over 24 hours against ≈{load} kWh of consumption; ≈{lost} kWh have nowhere to go.',
    head_reserve_ok:'{v} kWh (≈{h} h) are kept for an outage — the battery has them.',
    head_reserve_short:'{v} kWh (≈{h} h) are needed for an outage — the battery holds less now.',
    head_reserve:'{v} kWh (≈{h} h) are kept for an outage.',
    head_quiet:'No outages for a while — no reserve is held.',
    head_written:'Written to the inverter: {v}', head_shadow:'Nothing is written to the inverter: this is advice. Turn writing on in Settings.',
    head_deferred_plain:'Changes waiting for the next write: {n}.',
    head_errors:'Not written: {v}', head_unchanged:'The inverter already holds the plan’s values.', head_paused:'No grid: nothing is written — without the grid the inverter ignores the zones. We write once the grid is back.',
    zones_title:'Inverter time-of-use zones', th_cur_soc:'In the inverter now', th_zone_plan:'Plan', th_zone_charge:'Grid charge',
    hint_zone_plan:'The value the add-on writes to the zone (would write, in shadow mode). It is both the lower discharge threshold and the grid-charge target when grid charging is on in the zone.',
    hint_zone_charge:'Whether charging the battery from the grid is on in this zone.',
    zones_note_apply:'One value per zone: what the add-on writes to the inverter.', zones_note_shadow:'One value per zone: what the add-on would write to the inverter.',
    zones_note_fallback:'The optimizer made no plan: the reserve floors are shown. The add-on only raises zones to them.',
    zone_same:'{v}% — no change', zone_unknown:'—', charge_on:'on', charge_off:'off', charge_none:'not controlled',
    zone_why_reserve:'outage reserve', zone_why_min:'minimum charge', zone_why_plan:'the optimizer’s plan', zone_why_night:'charge target for the cheap hours',
    group_attention:'Needs attention', group_forecast:'Forecasts', group_reserve:'Reserve and outages',
    group_plan:'Plan and inverter writes', group_learning:'Learning and accuracy', group_other:'Other',
  }
};
let lastReport = null, lastStatus = {}, lastToday = null, panelOnline = true, panelError = '';
// Last resort when even the overview cannot be drawn.
function showPanelError() {
  document.getElementById('alerts').innerHTML = `<div class='notice error'>${esc(t('panel_error',{v:panelError}))}</div>`;
}
let chartDay = 0, chartDayRange = [0, 1];  // the day chart: 0 today, 1 tomorrow, <0 past
let lastSetup = {checks: [], groups: []};
// An inverter block being added in the entities card, not saved yet.
let pendingInverter = false;
let setupError = false;
const basicSettings = new Set(['open_meteo_model','latitude','longitude','time_zone',
  'panel_kwp','panel_tilt_deg','panel_azimuth_deg',
  'inverter_topology','panel_inverter','extra_pv_arrays','capacity_kwh','min_soc_pct','max_soc_pct',
  'max_charge_kw','max_discharge_kw','apply_mode','tariff_enabled','tariff_normal_price',
  'tariff_cheap_price','tariff_cheap_windows','priority_mode','reserve_cold_start_hours',
  'outage_memory_days','deferrable_loads','notifications']);
const displayNumber = (v, digits=1) => v == null ? '—' : Number(v).toLocaleString(locale(), {maximumFractionDigits:digits});
function reportTime(value) {
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleString(locale(), {
    timeZone: lastReport?.site?.time_zone || undefined, day:'2-digit', month:'2-digit', hour:'2-digit', minute:'2-digit'
  }) : '—';
}
// A date (dd.mm) in the site's time zone, `days` after the instant.
function siteDate(ms, days = 0) {
  return new Date(ms + days * 86400e3).toLocaleDateString(locale(), {
    timeZone: lastReport?.site?.time_zone || undefined, day:'2-digit', month:'2-digit'});
}
// The site's local hour of an instant, 0-23.
function siteHour(ms) {
  return Number(new Date(ms).toLocaleString('en-GB', {
    timeZone: lastReport?.site?.time_zone || undefined, hour:'2-digit', hourCycle:'h23'}));
}
const todayLabel = () => lastToday ? t('when_today',{d:lastToday.date}) : '';
function renderOverview() {
  const s = PanelState.summary(lastReport, lastStatus);
  const badge = document.getElementById('modebadge');
  badge.textContent = t(s.mode === 'apply' ? 'badge_apply' : s.mode === 'shadow' ? 'badge_shadow' : 'mode_unknown');
  badge.style.cssText = s.mode === 'apply' ? 'color:var(--warn);border-color:var(--warn)' : '';
  const grid = panelOnline ? s.grid : 'unknown';
  const items = [
    `<strong class='${grid === 'on' ? 'ok' : grid === 'off' ? 'warning' : ''}'>${esc(t('grid_'+grid))}</strong>`,
    `<span>${esc(s.application === 'deferred'
      ? t('application_deferred',{n:s.deferredCount})
      : t('application_'+s.application))}</span>`,
    `<span>${esc(s.hasReport ? t('report_time',{v:reportTime(lastReport.issue_utc)}) : t('report_missing'))}</span>`
  ];
  if (s.writesToday != null && s.writesWeek != null)
    items.push(`<span>${esc(t('writes_count',{d:s.writesToday, w:s.writesWeek}))}</span>`);
  if (lastStatus.running) items.push(`<span>${esc(t('st_running'))}</span>`);
  const inverters = lastReport?.data?.inverters || [];
  if (inverters.length > 1 || inverters.some(i=>!i.available)) {
    // Available but with notes: a set-level check (e.g. zone times) blocks writes.
    const invState = i => !i.available ? 'inv_unavailable' : i.notes.length ? 'inv_blocked' : 'inv_available';
    items.push(...inverters.map(i=>`<span class='${invState(i) === 'inv_available' ? 'ok' : 'warning'}'>${esc(dispName(i.name))}: ${esc(t(invState(i)))}${i.notes.length ? ' ('+esc(i.notes.map(n=>n.replace(i.name+': ','')).join('; '))+')' : ''}</span>`));
  }
  document.getElementById('health').innerHTML = items.join('');
  const alerts = [];
  for (const id of PanelState.journalSummary(lastStatus.write_journal || []).conflicts)
    alerts.push(t('conflict',{id}));
  if (!panelOnline) alerts.push(t('connection_lost'));
  if (panelError) alerts.push(t('panel_error',{v:panelError}));
  if (setupError) alerts.push(t('settings_load_error'));
  if (grid === 'off') alerts.push(t('outage_alert'));
  if (s.hasWriteErrors) alerts.push(t('write_alert'));
  if (s.reserveShortfallKwh > 0) alerts.push(t('reserve_shortfall',{v:displayNumber(s.reserveShortfallKwh)}));
  if (s.floorRelaxed) alerts.push(t('floor_relaxed'));
  if (s.stale) alerts.push(t('plan_stale'));
  if (lastStatus.last_error) alerts.push(t('last_error')+' '+lastStatus.last_error.trim().split('\n').at(-1));
  // weather_archive is the archived file used; none means there was no weather at all.
  if (lastReport?.data?.weather_stale) alerts.push(t(lastReport.data.weather_archive ? 'weather_archived' : 'weather_none'));
  const snowState = lastReport?.data?.snow || {};
  // Reports older than the coverage model carry no loss_pct: a cover was a full closure.
  const snowFull = snowState.held || (snowState.covered && snowState.loss_pct == null);
  if (snowState.applied !== false && (snowFull || snowState.loss_pct > 0)) alerts.push(
    (snowFull ? t('snow_closed') : t('snow_reduced',{p:snowState.loss_pct,
      d:snowState.depth_cm > 0 && snowState.depth_cm < 90 ? t('snow_layer',{v:displayNumber(snowState.depth_cm,1)}) : ''}))
    + (snowState.last_snowfall_utc && snowState.daylight_hours != null ? t('snow_since',{t:reportTime(snowState.last_snowfall_utc), n:snowState.daylight_hours}) : '')
    + (snowState.best_kw != null ? t('snow_best',{v:displayNumber(snowState.best_kw,2)}) : ''));
  else if (snowState.unmeasured) alerts.push(t('snow_unmeasured'));
  document.getElementById('alerts').innerHTML = alerts.map(text=>`<div class='notice error'>${esc(text)}</div>`).join('');
  document.getElementById('empty-now').hidden = s.hasReport;
  document.getElementById('content').style.display = s.hasReport ? 'block' : 'none';
  document.getElementById('battery-value').textContent = s.batteryPct == null ? '—' : displayNumber(s.batteryPct,0)+'%';
  const floorPct = Number((lastReport?.advisory || {}).current_floor_soc) * 100;
  const hasFloor = Number.isFinite(floorPct) && floorPct > 0 && floorPct < 100;
  document.getElementById('battery-energy').textContent = s.energyKwh == null ? t('autonomy_unknown')
    : t('battery_spend',{v:displayNumber(s.energyKwh)});
  document.getElementById('battery-meter').hidden = s.batteryPct == null;
  document.getElementById('battery-fill').style.width = (s.batteryPct || 0)+'%';
  document.getElementById('battery-floor').style.cssText = hasFloor ? 'left:'+floorPct+'%' : 'display:none';
  setInfo('battery', [
    hasFloor ? t('battery_floor_hint',{f:Math.round(floorPct)}) : '',
    s.autonomyHours == null ? '' : t('battery_note',{kw:displayNumber(s.criticalKw,2)}),
    s.hasReport ? t('snapshot_at',{v:reportTime(lastReport.issue_utc)}) : '']);
  document.getElementById('battery-autonomy').textContent = s.autonomyHours == null ? ''
    : t('battery_autonomy',{h:displayNumber(s.autonomyHours)});
  // The figures above are the last calculation's; the day's range is fact and plan.
  document.getElementById('battery-when').textContent = s.hasReport ? t('when_calc',{t:reportTime(lastReport.issue_utc)}) : '';
  const range = PanelState.todayBattery(lastToday);
  document.getElementById('battery-today').textContent = range && lastToday
    ? t('battery_today',{d:lastToday.date, min:Math.round(range.minPct), max:Math.round(range.maxPct)}) : '';
  renderPlan(s);
}
const kwhText = v => displayNumber(v);
function localTime(value) {
  const stamp = Date.parse(value);
  return Number.isFinite(stamp) ? new Date(stamp).toLocaleTimeString(locale(), {
    timeZone: lastReport?.site?.time_zone || undefined, hour:'2-digit', minute:'2-digit'
  }) : '—';
}
// The card's ⓘ: details that explain the answer, shown on hover or tap by the
// panel's own tooltip (applyHints); hidden when there is nothing to add.
function setInfo(id, lines) {
  const el = document.getElementById(id+'-info'), text = lines.filter(Boolean).join('\n\n');
  el.hidden = !text;
  el.classList.toggle('hint', !!text);
  el.dataset.hintText = text;
}
function setAnswer(id, tone, value, lines) {
  const card = document.getElementById('card-'+id);
  card.classList.remove('good','warn','bad');
  if (tone) card.classList.add(tone);
  document.getElementById(id+'-value').textContent = value;
  return lines;
}
// The Now tab's answers: what happens in an outage, what the sun brings and
// whether the night buys from the grid, then one value per inverter zone.
function renderPlan(s) {
  if (!s.hasReport) { document.getElementById('decision').innerHTML = ''; return; }
  const r = lastReport, p = PanelState.plan(r, lastToday), o = p.outage, sun = p.solar, night = p.night;
  const head = [];

  // 1. An outage.
  const hoursOf = v => v == null ? '—' : displayNumber(v);
  let tone = '', status, why = '';
  const holds = o.reserveKwh != null && o.reserveKwh > 0;
  if (o.now) {
    tone = o.now.enough ? 'warn' : 'bad';
    status = o.now.enough ? t('outage_now_enough',{h:hoursOf(o.now.autonomy_h)})
      : t('outage_now_short',{h:hoursOf(o.now.autonomy_h), v:kwhText(o.now.shortfall_kwh), kw:displayNumber(o.now.cut_kw,2)});
    head.push(t('head_outage_now'));
  } else if (!holds) {
    tone = 'good';
    status = o.autonomyHours == null ? t('outage_quiet') : t('outage_quiet_ok',{h:hoursOf(o.autonomyHours)});
    head.push(t('head_quiet'));
  } else if (o.covered == null) {
    status = t('outage_unknown');
    head.push(t('head_reserve',{v:kwhText(o.reserveKwh), h:hoursOf(o.reserveHours)}));
  } else {
    tone = o.covered ? 'good' : 'warn';
    status = t(o.covered ? 'outage_covered' : 'outage_short',{v:kwhText(o.availableKwh), h:hoursOf(o.autonomyHours)});
    head.push(t(o.covered ? 'head_reserve_ok' : 'head_reserve_short',{v:kwhText(o.reserveKwh), h:hoursOf(o.reserveHours)}));
  }
  if (holds && o.criticalKw != null && o.reserveHours != null) {
    why = t(o.active ? 'outage_why_series' : 'outage_why_baseline',{kw:displayNumber(o.criticalKw,2), h:hoursOf(o.reserveHours)})
      + (o.active && o.holdUntil ? t('outage_until',{v:o.holdUntil}) : '');
  }
  if (o.shortfallKwh > 0) { tone = 'bad'; why = t('outage_not_fit',{v:kwhText(o.shortfallKwh)}); }
  setAnswer('outage', tone, holds ? t('outage_reserve',{v:kwhText(o.reserveKwh)}) : t('outage_none'));
  document.getElementById('outage-status').textContent = status;
  document.getElementById('outage-when').textContent = t('when_calc',{t:reportTime(r.issue_utc)});
  const down = PanelState.todayGridDown(lastToday);
  document.getElementById('outage-today').textContent = down == null || !lastToday ? ''
    : down ? t('outage_today_hours',{d:lastToday.date, h:down}) : t('outage_today_none',{d:lastToday.date});
  setInfo('outage', [why]);

  // 2. The sun: today from midnight, or the next 24 hours while today is unknown.
  const lost = sun.curtailedKwh;
  const today = sun.window === 'today';
  const title = document.querySelector('#card-solar h3 [data-i18n]');
  title.dataset.i18n = today ? 'q_solar_today' : 'q_solar';
  title.textContent = t(title.dataset.i18n);
  const issue = Date.parse(r.issue_utc);
  document.getElementById('solar-when').textContent = today ? todayLabel()
    : Number.isFinite(issue) ? t('when_24h',{a:reportTime(r.issue_utc), b:reportTime(new Date(issue + 864e5).toISOString())}) : '';
  setAnswer('solar', lost != null && lost >= 0.5 ? 'warn' : sun.pvKwh == null ? '' : 'good',
    sun.forecastKwh != null ? t('solar_forecast',{v:kwhText(sun.forecastKwh)})
      : sun.pvKwh == null ? t('solar_unknown') : t('solar_value',{v:kwhText(sun.pvKwh)}));
  const soFar = document.getElementById('solar-now');
  soFar.hidden = sun.forecastKwh == null;
  soFar.textContent = soFar.hidden ? '' : t('solar_now',{done:kwhText(sun.producedKwh), pv:kwhText(sun.pvKwh)})
    + (sun.forecastFrom ? ' · '+t('forecast_from',{h:sun.forecastFrom}) : '');
  const range = document.getElementById('solar-range');
  range.hidden = sun.pvLowKwh == null || sun.pvHighKwh == null || sun.pvKwh == null;
  if (!range.hidden) range.innerHTML = [['low',sun.pvLowKwh],['mid',sun.pvKwh],['high',sun.pvHighKwh]]
    .map(([k,v])=>`<span class='${k}'>${esc(t('range_'+k))}<b>${esc(kwhText(v))} ${esc(t('unit_kwh'))}</b></span>`).join('');
  document.getElementById('solar-split').textContent = sun.toHomeKwh == null
    ? (sun.loadKwh == null ? '' : t(today ? 'solar_vs_load_today' : 'solar_vs_load',{v:kwhText(sun.loadKwh)}))
    : t(today ? 'solar_split_today' : 'solar_split',{home:kwhText(sun.toHomeKwh), batt:kwhText(sun.toBatteryKwh), lost:kwhText(lost)});
  const gap = night.tomorrowGapKwh;
  setInfo('solar', [
    today ? t('solar_today_done',{done:kwhText(sun.producedKwh), ahead:kwhText(sun.aheadKwh)}) : '',
    range.hidden ? '' : t(today ? 'solar_range_hint_today' : 'solar_range_hint'),
    sun.lowestSocPct == null ? '' : t('solar_room',{v:sun.lowestSocPct, t:localTime(sun.lowestSocUtc)}),
    gap == null ? '' : t(gap >= 0.5 ? 'solar_tomorrow_short' : 'solar_tomorrow_ok',
      {pv:kwhText(sun.tomorrowPvKwh), load:kwhText(sun.tomorrowLoadKwh), gap:kwhText(gap)})]);
  if (sun.pvKwh != null && sun.loadKwh != null) {
    head.push(t((today ? 'head_solar_today' : 'head_solar') + (lost != null && lost >= 0.5 ? '_lost' : ''),
      {pv:kwhText(sun.pvKwh), load:kwhText(sun.loadKwh), lost:kwhText(lost)}));
  }

  // 3. The night charge.
  let nightValue, nightWhy, nightTone = '';
  if (night.state === 'charge') {
    const vars = {v:kwhText(night.chargeKwh), pct:night.targetPct};
    nightValue = t(night.targetPct == null ? 'night_charge' : 'night_charge_to', vars);
    nightWhy = gap != null && gap >= 0.5 ? t('night_why_gap',{v:kwhText(gap)}) : t('night_why_charge');
    if (night.marginKwh >= 0.3) nightWhy += ' ('+t('night_margin',{v:kwhText(night.marginKwh)})+')';
    head.push(t(night.targetPct == null ? 'head_night_charge' : 'head_night_charge_to', vars));
  } else if (night.state === 'none') {
    nightValue = t('night_none'); nightWhy = t('night_why_none'); nightTone = 'good';
    head.push(t('head_night_none'));
  } else if (night.state === 'no_tariff') {
    nightValue = t('night_no_tariff'); nightWhy = t('night_why_no_tariff');
    head.push(t('head_no_tariff'));
  } else {
    nightValue = t('night_no_plan'); nightWhy = t('night_why_no_plan'); nightTone = 'warn';
    head.push(t('head_no_plan'));
  }
  if (s.calibrationWindow) nightWhy += ' '+t('night_calibration',{v:s.calibrationWindow})+'.';
  setAnswer('night', nightTone, nightValue);
  // The plan's night: tonight once past noon, the night just ending before it.
  const planIssue = Date.parse(r.issue_utc);
  const nightStart = Number.isFinite(planIssue) ? planIssue - (siteHour(planIssue) < 12 ? 864e5 : 0) : null;
  document.getElementById('night-when').textContent = nightStart == null ? ''
    : t('when_night',{a:siteDate(nightStart), b:siteDate(nightStart, 1)});
  document.getElementById('night-why').textContent = nightWhy;
  const base = night.costDay != null && night.savingsDay != null ? night.costDay + night.savingsDay : null;
  const scenario = night.scenario && night.state !== 'no_plan' && night.state !== 'no_tariff' ? t('night_scenario_'+night.scenario)+'. ' : '';
  setInfo('night', [scenario + (base == null ? ''
    : t('night_cost',{cost:displayNumber(night.costDay), base:displayNumber(base), save:displayNumber(night.savingsDay)}))]);

  // The headline: the three answers in one breath, then what reached the inverter.
  const a = r.advisory || {};
  let applied;
  if (s.mode === 'shadow' || r.apply_mode !== true) applied = t('head_shadow');
  else if (s.hasWriteErrors) applied = t('head_errors',{v:a.apply_errors.join('; ')});
  else if (s.application === 'paused') applied = t('head_paused');
  else if (Array.isArray(a.applied) && a.applied.length) applied = t('head_written',{v:a.applied.join(', ')});
  else if (s.application === 'held') applied = t('application_held');
  else applied = s.deferredCount > 0 ? '' : t('head_unchanged');
  if (s.deferredCount > 0 && r.apply_mode === true) {
    applied += (applied ? ' ' : '') + t('head_deferred_plain',{n:s.deferredCount});
  }
  document.getElementById('decision').innerHTML = `<h2>${esc(t('decision_title'))}</h2><ul>`
    + head.map(line=>`<li>${esc(line)}</li>`).join('') + `</ul><div class='applied'>${esc(applied)}</div>`;

  // One value per zone: what is (or would be) written, and why.
  const minPct = Math.min(...p.zones.map(z=>z.target).filter(v=>v != null));
  const reservePct = typeof (r.reserve || {}).floor_soc === 'number' ? Math.round(r.reserve.floor_soc * 100) : null;
  document.getElementById('zones-note').textContent = t(!p.fromOptimizer && p.hasPlan ? 'zones_note_fallback'
    : r.apply_mode === true ? 'zones_note_apply' : 'zones_note_shadow');
  document.getElementById('zones').innerHTML = p.zones.map(z => {
    const now = z.current == null ? '—' : Math.round(z.current)+'%';
    const planCell = z.target == null ? t('zone_unknown')
      : z.change === 'held' ? esc(t('zone_held',{v:z.target}))
      : z.change === 'raise' ? `<span class='zone-up'>↑ ${z.target}%</span>`
      : z.change === 'lower' ? `<span class='zone-down'>↓ ${z.target}%</span>`
      : esc(t('zone_same',{v:z.target}));
    // The flag's own reason (the tariff, the reserve) belongs to the flag;
    // "why" explains the zone's value.
    const flagWhy = (LANG === 'en' && z.reasonEn) || z.reason;
    const charge = z.gridCharge == null ? t('charge_none')
      : t(z.gridCharge ? 'charge_on' : 'charge_off') + (flagWhy ? ' — ' + flagWhy : '');
    const reason = z.target == null ? '' : z.gridCharge ? t('zone_why_night')
      : !p.fromOptimizer || (reservePct != null && holds && z.target >= reservePct) ? t('zone_why_reserve')
      : z.target <= minPct ? t('zone_why_min') : t('zone_why_plan');
    return `<tr><td>${esc(t('zone_n',{n:z.n}))}</td><td>${esc(z.from)}</td><td>${now}</td><td>${planCell}</td>`
      + `<td>${esc(charge)}</td><td>${esc(reason)}</td></tr>`;
  }).join('');
}
// The full report under "Plan details": its lines by subject, attention first.
function renderReportGroups(text) {
  const {groups} = PanelState.reportGroups(text);
  document.getElementById('noticefulltext').innerHTML = groups.map(g =>
    `<h4>${esc(t('group_'+g.key))}</h4><ul>${g.lines.map(line=>`<li>${esc(line)}</li>`).join('')}</ul>`).join('');
}
function dayChartGrid(height, narrow, expanded) {
  const top = narrow ? 100 : 72;
  if (!expanded) return [{left:44, right:16, top, height:150},
    {left:44, right:16, top:288, height:62}];
  const available = Math.max(0, height - top - 35 - 36);
  return [{left:44, right:16, top, height:available * .72},
    {left:44, right:16, top:top + available * .72 + 36, height:available * .28}];
}
function resizeCharts() {
  document.querySelectorAll('.echart').forEach(el => {
    if (!el.getClientRects().length) return;
    const chart = echarts.getInstanceByDom(el);
    if (!chart) return;
    if (el.id === 'daychart0') {
      const expanded = !!el.closest('#chart-dialog');
      const grid = dayChartGrid(el.clientHeight, el.clientWidth < 520, expanded);
      const previous = chart.getOption().grid;
      // Do not re-render unchanged custom series immediately after a data refresh.
      if (grid.some((area,i)=>area.top !== previous[i].top || area.height !== previous[i].height)) {
        chart.setOption({grid, animationDurationUpdate:expanded ? 0 : 600}, {silent:true});
      }
    }
    chart.resize();
  });
}
let expandedChart = null;
function expandChart(button) {
  const dialog = document.getElementById('chart-dialog');
  if (dialog.open) return;
  const el = document.getElementById(button.dataset.expandChart);
  document.getElementById('chart-dialog-title').textContent = el.id === 'daychart0'
    ? document.getElementById('day-label').textContent+' · '+document.getElementById('dayhead0').textContent
    : el.closest('.card').querySelector('h3').textContent;
  const placeholder = document.createComment('expanded chart');
  el.before(placeholder);
  expandedChart = {el, placeholder, button};
  // Move the existing canvas so zoom, legend selection and live updates survive.
  dialog.append(el);
  document.body.classList.add('chart-open');
  dialog.showModal();
  resizeCharts();
}
function restoreChart() {
  if (!expandedChart) return;
  const {el, placeholder, button} = expandedChart;
  placeholder.replaceWith(el);
  expandedChart = null;
  document.body.classList.remove('chart-open');
  resizeCharts();
  button.focus({preventScroll:true});
}
function selectTab(name, focus=false) {
  for (const key of ['now','history','settings']) {
    const selected = key === name;
    document.getElementById('view-'+key).hidden = !selected;
    const button = document.getElementById('tab-'+key);
    button.setAttribute('aria-selected',String(selected)); button.tabIndex = selected ? 0 : -1;
    if (selected && focus) button.focus();
  }
  resizeCharts();
}
function stepDay(delta) {
  const day = PanelState.clampDay(chartDay, delta, chartDayRange);
  if (day === chartDay) return;
  chartDay = day;
  loadDayChart();
}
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
    if (el.dataset.type === 'loads') el.querySelector('#flexible-load-rows').innerHTML = edit.value.map(flexibleLoadRow).join('');
    else if (LIST_KINDS[el.dataset.type]) el.querySelector('#list-rows-'+el.dataset.type).innerHTML = edit.value.map(row=>listRow(el.dataset.type,row)).join('');
    else if (el.type === 'checkbox') el.checked = edit.value;
    else el.value = edit.value;
  }
}
function updateSavebar() {
  document.getElementById('savebar').hidden = !document.querySelector('.optinput.changed,.entinput.changed');
  if (!savingSettings) document.getElementById('save-settings').disabled = !!document.querySelector('.invalid');
}
function filterSettings() {
  const query = document.getElementById('settings-search').value.trim().toLocaleLowerCase();
  const advanced = document.getElementById('settings-advanced').checked;
  document.querySelectorAll('.optrow').forEach(row=>{
    const key = row.querySelector('.optinput').dataset.key;
    const matches = !query || row.dataset.search.includes(query);
    row.hidden = !row.querySelector('.changed') && !(matches && (query || advanced || basicSettings.has(key)));
  });
  document.querySelectorAll('.optgroup').forEach(group=>{group.hidden = ![...group.querySelectorAll('.optrow')].some(row=>!row.hidden);});
  document.querySelectorAll('#ents tr:not(.entitygroup)').forEach(row=>{
    row.hidden = !row.querySelector('.changed') && !!query && !row.dataset.search.includes(query);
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
  document.getElementById('settings-no-results').hidden = !!document.querySelector('.optrow:not([hidden]),#ents tr:not(.entitygroup):not([hidden])');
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
    const message = el.classList.contains('changed') ? fieldErrors[el.dataset.key] || '' : '';
    el.classList.toggle('invalid', !!message);
    el.setAttribute('aria-invalid', String(!!message));
    let note = document.getElementById('err-'+el.dataset.key);
    if (!note && message) {
      note = document.createElement('div');
      note.className = 'field-error'; note.id = 'err-'+el.dataset.key; note.setAttribute('role','alert');
      el.parentElement.appendChild(note); el.setAttribute('aria-describedby',note.id);
    }
    if (note) { note.textContent = message; note.hidden = !message; }
    if (message) el.closest('details.card')?.setAttribute('open','');
  });
  updateSavebar();
}
function scheduleValidation() {
  showFieldErrors(fieldErrors);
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
  const inputs = [...document.querySelectorAll('.optinput.changed,.entinput.changed')];
  if (!inputs.length) return;
  const options = {}, snapshots = new Map();
  inputs.forEach(el=>{
    options[el.dataset.key] = el.classList.contains('entinput') ? el.value.trim() : optionValue(el);
    snapshots.set(el.dataset.key,el.classList.contains('entinput') ? el.value.trim() : optionSnapshot(el));
  });
  const button = document.getElementById('save-settings'), cancel = document.getElementById('cancel-settings');
  button.disabled = cancel.disabled = true; button.textContent = t('btn_saving'); savingSettings = true;
  try {
    const response = await fetch('api/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({options,lang:LANG})});
    const result = await response.json();
    if (!response.ok && result.errors && Object.keys(result.errors).length) { savingSettings = false; showFieldErrors(result.errors); return; }
    if (!response.ok || result.error) throw new Error(result.error || response.status);
    if (result.rejected?.length) alert(t('saved_rejected')+result.rejected.join(', '));
    inputs.forEach(el=>{
      const key = el.dataset.key;
      const current = el.classList.contains('entinput') ? el.value.trim() : optionSnapshot(el);
      if ((Object.hasOwn(result.saved || {},key) || (result.cleared || []).includes(key)) && current === snapshots.get(key)) {
        el.dataset.original = current; el.classList.remove('changed');
      }
    });
    pendingInverter = false;
    await loadSetup(); await load();
  } catch (e) { alert(t('save_failed')+e.message); }
  finally { savingSettings = false; button.disabled = cancel.disabled = false; button.textContent=t('btn_save'); onEntityInput(); onOptionInput(); }
}
function initPanelNavigation() {
  document.querySelectorAll('[data-expand-chart]').forEach(button=>{
    button.addEventListener('click',()=>expandChart(button));
  });
  const dialog = document.getElementById('chart-dialog');
  document.getElementById('chart-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',restoreChart);
  document.querySelector('.tabs').addEventListener('keydown',event=>{
    if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
    event.preventDefault();
    const keys=['now','history','settings'];
    const active = keys.findIndex(key=>document.getElementById('tab-'+key).getAttribute('aria-selected') === 'true');
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? 2 : (active+(event.key === 'ArrowRight' ? 1 : 2))%3;
    selectTab(keys[index],true);
  });
  document.getElementById('plan-details').addEventListener('toggle',resizeCharts);
  window.addEventListener('beforeunload',event=>{
    if (!document.querySelector('.optinput.changed,.entinput.changed')) return;
    event.preventDefault(); event.returnValue='';
  });
  renderOverview();
}

// Every cell is plain text, including entity names and states supplied by HA.
function renderReview(data, days, journal) {
  const row = cells => '<tr>' + cells.map(v => '<td>' + esc(String(v)) + '</td>').join('') + '</tr>';
  const table = (headers, rows) => '<table><thead><tr>' +
    headers.map(k => '<th>' + esc(t(k)) + '</th>').join('') +
    '</tr></thead><tbody>' + rows.map(row).join('') + '</tbody></table>';
  const title = key => '<h3>' + esc(t(key)) + '</h3>';
  const note = text => '<p class="sub">' + esc(text) + '</p>';
  const info = PanelState.journalSummary(journal);
  document.getElementById('journal-info').textContent = info.top
    ? t('journal_top',{id:info.top,n:info.count}) : journal.length ? '' : t('journal_none');
  document.getElementById('journal-rows').innerHTML = journal.slice().reverse().map(item => {
    const soc = typeof item.expected === 'number';
    const format = v => String(v) + (soc ? '%' : '');
    const reason = soc ? t('reason_' + item.reason) : pick(item,'reason');
    const label = [dispName(item.inverter), t('zone_n',{n:item.n}), t(soc?'journal_soc':'journal_flag')].join(' · ');
    const change = format(item.before) + ' → ' + format(item.expected) + (item.attempts > 1 ? ' ×' + item.attempts : '');
    const result = t('check_' + item.status) + (item.status === 'changed' ? ' · ' + format(item.observed) : '');
    return row([reportTime(item.time), label, change, reason, result]);
  }).join('');

  const savings = days.filter(d => d.savings).reverse();
  document.getElementById('savings').innerHTML = savings.length
    ? table(['saved_from','saved_plan','saved_replay','saved_actual','saved_impact','saved_rest','saved_soc'],
      savings.map(d => [reportTime(d.issue_utc), ...['planned','hindsight','actual','forecast_delta','execution_delta','soc_change_pct']
        .map(k => displayNumber(d.savings[k],2))])) : note(t('saved_empty'));

  const w = data.weather_comparison, weather = document.getElementById('weather-comparison');
  weather.hidden = !w;
  if (w) {
    weather.innerHTML = title('weather_title') + note(t('weather_' + w.status,{gain:displayNumber(100*w.gain)}))
      + (w.hours == null ? '' : note(t('weather_samples',{h:w.hours,d:w.days})))
      + table(['weather_model','weather_error','weather_weight'], ['auto','ecmwf','icon','gfs'].map(m =>
          [m.toUpperCase(), displayNumber(w.mae_kw?.[m],3), displayNumber(100*(w.weights[m] || 0))+'%']));
  }
  const score = v => v ? displayNumber(v.mae_kw,3) + ' (' + v.hours + ')' : '—';
  document.getElementById('horizons').innerHTML = title('horizons_title') + note(t('horizons_note'))
    + table(['band_label','band_pv','band_load'], ['next4','today','tomorrow','night'].map(k => {
      const group = data.forecast_horizons?.[k];
      return [t('band_' + k), score(group?.pv), score(group?.load)];
    }));
}
