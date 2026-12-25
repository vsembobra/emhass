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
    application_ample:'Заряда достаточно, лишней записи нет', zone_ample:'{v}% · подниму, если заряд снизится',
    application_held:'Часть целей отложена по правилам записи', zone_held:'{v}% · пока не записано',
    flag_held_on:'Включение отложено', flag_held_off:'Отключение отложено',
    held_zones:'Зоны {n}', held_soc:'{zones} — изменение SOC отложено.', held_flag:'{zones} — переключение заряда от сети отложено.',
    held_ample:'{zones} — заряда достаточно, пока не поднимаем минимум SOC.',
    saved_title:'Экономия на импорте за 24 часа', saved_note:'Оценка в единицах тарифа по сравнению с домом без батареи. Только полные интервалы с сетью. Пересчёт использует измеренные солнце и нагрузку. Остаток включает изменения плана и работу инвертора. Изменение заряда батареи за это время в деньги не переведено.',
    saved_empty:'Пока нет 24 часов с полными замерами и сетью.', saved_plan:'План', saved_actual:'По счётчику',
    saved_impact:'Поправка прогноза', saved_rest:'Остаток', saved_from:'Начало', saved_replay:'Пересчёт', saved_soc:'Заряд батареи, п.п.',
    shadow_plan_title:'Теневой план батареи',
    energy_stats:'Статистика', tab_now:'Обзор', tab_plan:'План', chart_layers:'Слои графика', tab_forecast:'Прогноз',
    battery_at_plan:'При расчёте ≈{v} кВт·ч', power_live:'Онлайн · {v}', power_poll:'Опрос · {v}', battery_snapshot:'Батарея · отчёт',
    power_title:'Потоки энергии', power_solar:'Панели', power_home:'Дом', power_grid:'Сеть', power_battery:'АКБ',
    power_caption:'Сейчас в кВт · За сегодня в кВт·ч', total_solar:'Выработка', total_home:'Расход',
    total_import:'Из сети', total_export:'В сеть', total_charge:'Приняла', total_discharge:'Отдала',
    totals_partial:'≈ В истории есть пропуски. Учтены только интервалы с показаниями.',
    power_source:'Генерация', power_load:'Потребление', power_import:'Импорт', power_export:'Экспорт',
    power_charge:'Заряд', power_discharge:'Разряд', power_idle:'Нет потока', power_unknown:'Нет данных', power_outage:'Нет сети',
    power_partial:'Часть данных · {v}', power_missing:'Нет текущих показаний',
    loading_now:'Загружаем расчёт…', reserve_line:'Резерв', ready:'Резерв обеспечен', insufficient:'Недостаточно резерва',
    energy_produced:'Выработано', energy_day_forecast:'Прогноз на день', energy_remaining:'Осталось выработать',
    energy_today:'Энергия сегодня', chart_more:'Подробный график →', energy_hours:'Солнце за завершённые часы · {n} ч', energy_actual:'Факт', energy_expected:'Прогноз', energy_live:'Солнце сейчас',
    flow_title:'Солнечная энергия', flow_today:'По плану до конца дня', flow_next:'Ближайшие 24 часа',
    flow_home:'В дом', flow_battery:'В батарею', flow_lost:'Излишки', quantiles:'Прогноз выработки',
    risk_title:'Когда дольше всего не было света', risk_none:'Нет часов с повышенным риском.',
    risk_stats:'За {d} · {n} · в среднем по {v}', risk_total:'≈ {v} без сети за {d}',
    risk_outages:{one:'отключение',few:'отключения',many:'отключений',other:'отключения'},
    risk_caption:'Всего без сети по часам суток', risk_max:'До {v}', risk_missing:'Нет почасовых данных.',
    risk_local:'Местное время станции', risk_window:'Интервал',
    risk_peaks:['Пик ночью','Пик утром','Пик днём','Пик вечером'], risk_minutes:'мин',
    limits:'Инвертор {f}% · Рекомендация {p}%', required:'Нужно {h} ч · {v} кВт·ч', critical:'При нагрузке {kw} кВт без солнца',
    bought:'Из сети {v} кВт·ч', zone_goal:'Цель зоны {p}%', produced:'Выработано ≈{v} кВт·ч', hours_unit:'ч', tab_history:'История', tab_settings:'Настройки',
    overview_battery:'Батарея', autonomy_unknown:'Недостаточно данных для оценки',
    snapshot_at:'Снимок при расчёте: {v}',
    why_title:'Почему именно такой план?', plan_details:'Подробности плана', plan_full:'Полный отчёт', opt_effective:'Сейчас используется {v} — выучено автонастройкой',
    chart_expand:'Развернуть', chart_close:'Закрыть ✕',
    settings_search:'Поиск настроек',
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
    connection_lost:'Не удалось обновить данные. Восстанавливаем связь с аддоном…',
    connection_login:'Home Assistant запросил повторный вход. Откройте аддон заново через Home Assistant.',
    connection_denied:'Home Assistant отклонил доступ к аддону. Проверьте права пользователя.',
    retry_connection:'Повторить сейчас',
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
    battery_spend:'Доступно ≈{v} кВт·ч', battery_floor_hint:'Нижний предел {f}% (оранжевая метка): автономность рассчитана до минимального SOC из настроек.',
    application_deferred:'Изменений ждут записи: {n}', writes_count:'Команд HA: сегодня {d}, за 7 дней {w}',
    q_outage:'Автономность', q_solar:'Солнце на 24 часа', q_solar_today:'Солнце сегодня',
    when_today:'Сегодня, {d}', when_24h:'{a} → {b}', when_calc:'По расчёту {t}', when_night:'Ночь {a} → {b}',
    battery_today:'Сегодня, {d}: заряд от {min}% до {max}% (факт и план)',
    outage_today_none:'Сегодня, {d}: сеть не пропадала', outage_today_hours:'Сегодня, {d}: без сети ≈{h} ч', q_night:'Ночной заряд',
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
    solar_value:'≈{v} кВт·ч', solar_unknown:'Прогноза нет', solar_forecast:'Прогноз до восхода {v} кВт·ч (расчёт {h})', solar_forecast_first:'Первый прогноз дня {v} кВт·ч (расчёт {h})',
    solar_expected:'Сейчас ожидаем за весь день, уже выработано {v} кВт·ч',
    solar_vs_load:'Потребление за то же время ≈{v} кВт·ч', solar_vs_load_today:'Потребление за сегодня ≈{v} кВт·ч',
    solar_today_done:'С полуночи выработано ≈{done} кВт·ч, до конца дня ожидается ≈{ahead} кВт·ч',
    solar_room:'Батарея опустится до {v}% к {t} — это место под солнце',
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
    night_scenario_p10:'Прогноз P10', night_scenario_p50:'Прогноз P50', night_scenario_p90:'Прогноз P90',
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
    all_zones:'Все зоны и параметры', zones_title:'Зоны инвертора по времени', th_cur_soc:'Сейчас в инверторе', th_zone_plan:'По плану', th_zone_charge:'Заряд из сети',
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
    application_ample:'Plenty of charge, no write needed', zone_ample:'{v}% · raised if charge drops',
    application_held:'Write rules held some changes', zone_held:'{v}% · not written yet',
    flag_held_on:'Switch-on deferred', flag_held_off:'Switch-off deferred',
    held_zones:'Zones {n}', held_soc:'{zones} — SOC changes deferred.', held_flag:'{zones} — grid charging changes deferred.',
    held_ample:'{zones} — charge is ample, so the SOC floor stays unchanged.',
    saved_title:'24-hour import savings', saved_note:'Estimated in tariff units against the same home without a battery. Only complete windows with grid power. Replay uses measured solar and demand. The remainder includes replanning and inverter operation. The change in battery charge over the window is not priced.',
    saved_empty:'Waiting for 24 complete hours with grid power.', saved_plan:'Plan', saved_actual:'Metered', saved_impact:'Forecast adjustment',
    saved_rest:'Remainder', saved_from:'Start', saved_replay:'Replay', saved_soc:'Battery charge, pp',
    shadow_plan_title:'Battery shadow plan',
    energy_stats:'Statistics', tab_now:'Overview', tab_plan:'Plan', chart_layers:'Chart layers', tab_forecast:'Forecast',
    battery_at_plan:'At plan time ≈{v} kWh', power_live:'Live · {v}', power_poll:'Polling · {v}', battery_snapshot:'Battery · report',
    power_title:'Power flow', power_solar:'Panels', power_home:'Home', power_grid:'Grid', power_battery:'Battery',
    power_caption:'Now in kW · Today in kWh', total_solar:'Generated', total_home:'Used',
    total_import:'Imported', total_export:'Exported', total_charge:'Charged', total_discharge:'Discharged',
    totals_partial:'≈ History has gaps. Only measured intervals are included.',
    power_source:'Generating', power_load:'Consumption', power_import:'Importing', power_export:'Exporting',
    power_charge:'Charging', power_discharge:'Discharging', power_idle:'Idle', power_unknown:'Unavailable', power_outage:'Grid off',
    power_partial:'Partial readings · {v}', power_missing:'No current readings',
    loading_now:'Loading plan…', reserve_line:'Reserve', ready:'Reserve covered', insufficient:'Reserve shortfall',
    energy_produced:'Generated', energy_day_forecast:'Day forecast', energy_remaining:'Still expected',
    energy_today:'Energy today', chart_more:'Detailed chart →', energy_hours:'Solar over completed hours · {n} h', energy_actual:'Actual', energy_expected:'Forecast', energy_live:'Solar now',
    flow_title:'Solar allocation', flow_today:'Remaining plan hours today', flow_next:'Next 24 hours',
    flow_home:'Home', flow_battery:'Battery', flow_lost:'Surplus', quantiles:'Solar forecast',
    risk_title:'When the grid was down longest', risk_none:'No higher-risk hours in this period.',
    risk_stats:'Over {d} · {n} · {v} on average', risk_total:'≈ {v} offline over {d}',
    risk_outages:{one:'outage',other:'outages'},
    risk_caption:'Total time offline by hour', risk_max:'Up to {v}', risk_missing:'Hourly data unavailable.',
    risk_local:'Station local time', risk_window:'Time range',
    risk_peaks:['Night peak','Morning peak','Afternoon peak','Evening peak'], risk_minutes:'min',
    limits:'Inverter {f}% · Suggested {p}%', required:'Required {h} h · {v} kWh', critical:'At {kw} kW without solar',
    bought:'Grid purchase {v} kWh', zone_goal:'Zone target {p}%', produced:'Generated ≈{v} kWh', hours_unit:'h', tab_history:'History', tab_settings:'Settings',
    overview_battery:'Battery', autonomy_unknown:'Not enough data to estimate',
    snapshot_at:'Snapshot at calculation: {v}',
    why_title:'Why this plan?', plan_details:'Plan details', plan_full:'Full report', opt_effective:'In use now: {v} — learned by autotune',
    chart_expand:'Expand', chart_close:'Close ✕',
    settings_search:'Search settings',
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
    connection_lost:'Could not refresh data. Reconnecting to the add-on…',
    connection_login:'Home Assistant requires a new session. Reopen the add-on from Home Assistant.',
    connection_denied:'Home Assistant denied access to the add-on. Check user permissions.',
    retry_connection:'Retry now',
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
    battery_spend:'≈{v} kWh can be used', battery_floor_hint:'Lower limit {f}% (the orange mark): backup time uses the configured minimum SOC.',
    application_deferred:'Changes waiting to be written: {n}', writes_count:'HA commands: today {d}, last 7 days {w}',
    q_outage:'Backup time', q_solar:'Solar, next 24 hours', q_solar_today:'Solar today',
    when_today:'Today, {d}', when_24h:'{a} → {b}', when_calc:'As of the calculation at {t}', when_night:'Night {a} → {b}',
    battery_today:'Today, {d}: charge from {min}% to {max}% (measured and planned)',
    outage_today_none:'Today, {d}: the grid stayed up', outage_today_hours:'Today, {d}: ≈{h} h without the grid', q_night:'Night charge',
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
    solar_value:'≈{v} kWh', solar_unknown:'No forecast', solar_forecast:'Forecast before sunrise {v} kWh (made {h})', solar_forecast_first:'First forecast of the day {v} kWh (made {h})',
    solar_expected:'Expected now for the whole day, {v} kWh already produced',
    solar_vs_load:'Consumption over the same time ≈{v} kWh', solar_vs_load_today:'Consumption today ≈{v} kWh',
    solar_today_done:'Produced since midnight ≈{done} kWh, ≈{ahead} kWh still expected today',
    solar_room:'The battery goes down to {v}% by {t} — that is room for the sun',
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
    night_scenario_p10:'P10 forecast', night_scenario_p50:'P50 forecast', night_scenario_p90:'P90 forecast',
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
    all_zones:'All zones and settings', zones_title:'Inverter time-of-use zones', th_cur_soc:'In the inverter now', th_zone_plan:'Plan', th_zone_charge:'Grid charge',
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
let panelLoaded = false, panelAccess = 0;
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
function renderOverview() {
  const s = PanelState.summary(lastReport, lastStatus);
  const badge = document.getElementById('modebadge');
  badge.textContent = t(s.mode === 'apply' ? 'badge_apply' : s.mode === 'shadow' ? 'badge_shadow' : 'mode_unknown');
  badge.style.cssText = s.mode === 'apply' ? 'color:var(--warn);border-color:var(--warn)' : '';
  if (livePower?.grid_state) s.grid = livePower.grid_state;
  const grid = livePower?.grid_state || (panelOnline ? s.grid : 'unknown');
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
    items.push(...inverters.map(i=>`<span class='${invState(i) === 'inv_available' ? 'ok' : 'warning'}'>${esc(dispName(i.name))}: ${esc(t(invState(i)))}${i.soc_pct != null ? ' · '+displayNumber(i.soc_pct,1)+'%' : ''}${i.notes.length ? ' ('+esc(i.notes.map(n=>n.replace(i.name+': ','')).join('; '))+')' : ''}</span>`));
  }
  document.getElementById('health').innerHTML = items.join('');
  const alerts = [];
  for (const id of PanelState.journalSummary(lastStatus.write_journal || []).conflicts)
    alerts.push(t('conflict',{id}));
  const connection = document.getElementById('connection-notice');
  connection.hidden = panelOnline;
  if (!panelOnline) connection.querySelector('span').textContent = t(
    panelAccess === 401 ? 'connection_login' : panelAccess === 403 ? 'connection_denied' : 'connection_lost');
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
  document.getElementById('loading-now').hidden = panelLoaded;
  document.getElementById('empty-now').hidden = !panelLoaded || !panelOnline || s.hasReport;
  document.getElementById('content').style.display = s.hasReport ? 'block' : 'none';
  document.getElementById('overview-details').hidden = !s.hasReport;
  document.getElementById('optimization-content').hidden = !s.hasReport;
  document.getElementById('optimization-empty').hidden = s.hasReport;
  renderBatteryLevel(s);
  const floorPct = Number((lastReport?.advisory || {}).current_floor_soc) * 100;
  const hasFloor = lastReport?.advisory?.current_floor_soc != null && floorPct >= 0 && floorPct <= 100;
  document.getElementById('battery-floor').style.cssText = hasFloor ? 'left:'+floorPct+'%' : 'display:none';
  const recommended = lastReport?.advisory?.recommended_floor_soc;
  const planPct = Number.isFinite(recommended) ? Math.round(recommended * 100) : null;
  document.getElementById('battery-plan').style.cssText = planPct == null ? 'display:none' : 'background:var(--text);left:'+planPct+'%';
  document.getElementById('battery-limits').textContent = t('limits',{f:hasFloor ? Math.round(floorPct) : '—',p:planPct ?? '—'});
  const range = PanelState.todayBattery(lastToday);
  setInfo('battery', [
    hasFloor ? t('battery_floor_hint',{f:Math.round(floorPct)}) : '',
    range ? t('battery_today',{d:lastToday.date, min:Math.round(range.minPct), max:Math.round(range.maxPct)}) : '',
    s.hasReport ? t('snapshot_at',{v:reportTime(lastReport.issue_utc)}) : '']);
  renderPlan(s);
  if (!document.getElementById('view-now').hidden && s.hasReport) renderEnergy(lastToday, livePower);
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
  el.setAttribute('aria-label',text);
}
function renderBatteryLevel(s = PanelState.summary(lastReport,lastStatus)) {
  const measured = Number.isFinite(livePower?.soc);
  const pct = measured ? livePower.soc : s.batteryPct;
  document.querySelector('#card-battery h3 span').textContent = t(measured ? 'overview_battery' : 'battery_snapshot');
  document.getElementById('battery-value').textContent = pct == null ? '—' : displayNumber(pct,0)+'%';
  document.getElementById('cell-level').setAttribute('y',(100-(pct ?? 0))+'%');
  document.querySelector('#card-battery .scene').style.visibility = pct == null ? 'hidden' : '';
  document.getElementById('battery-meter').hidden = pct == null;
  document.getElementById('battery-fill').style.width = (pct || 0)+'%';
  document.getElementById('battery-energy').textContent = s.energyKwh == null ? t('autonomy_unknown')
    : t(measured ? 'battery_at_plan' : 'battery_spend',{v:displayNumber(s.energyKwh)});
  renderBatteryGauge(pct, measured);
}

function renderLoadControl(rows) {
  const tr = copyFor;
  const container = document.getElementById('load-control');
  container.hidden = !rows.length;
  if (!rows.length) return;
  const labels = {
    grid:tr('Сеть недоступна','Grid unavailable'), plan:tr('Нет актуального плана','No current plan'),
    missing:tr('Нет свежих показаний','Stale readings'), device:tr('Проверьте прибор и связь с HA','Check device and HA connection'),
    duration:tr('Суточное время исчерпано','Daily duration reached'), window:tr('Вне окна','Outside window'),
    cooldown:tr('Пауза после отключения','Cooldown'), reserve:tr('Сохраняем резерв','Protecting reserve'),
    import:tr('Потребление из сети','Importing power'), limit:tr('Лимит мощности АКБ','Battery power limit'),
    budget:tr('Лимит энергии АКБ','Battery energy limit'), bridge:tr('Краткий разряд АКБ','Brief battery support'),
    deficit:tr('Длительный дефицит','Sustained deficit'), running:tr('Включено','Enabled'),
    waiting:tr('Ждём устойчивой мощности','Waiting for stable power'), shortfall:tr('Мало солнца','Insufficient solar'),
    pending:tr('Ждём подтверждения HA','Awaiting HA'), manual:tr('Ручное управление','Manual control'),
    busy:tr('Работает другой прибор','Another device is active'), disabled:tr('Автоматика отключена','Control disabled')
  };
  container.innerHTML = rows.map(r=>{
    const observe = r.mode === 'observe';
    const reason = r.reason === 'start' ? (observe ? tr('Можно включить','Ready to start') : tr('Отправлен пуск','Start sent')) : labels[r.reason];
    return '<span><b>'+esc(r.name)+'</b> · '+(observe ? tr('Наблюдение','Observe') : tr('Авто','Auto'))+' · '+(reason || '—')+
      (r.floor != null ? ' · '+tr('Порог ','Floor ')+displayNumber(r.floor,1)+'%' : '')+
      (r.used_kwh != null ? ' · '+tr('Разряд ','Discharge ')+displayNumber(r.used_kwh,2)+' / '+displayNumber(r.budget_kwh,2)+' '+t('unit_kwh') : '')+'</span>';
  }).join('');
}

function renderBatteryGauge(pct, measured) {
  const tr = copyFor, kw = t('unit_kw'), kwh = t('unit_kwh');
  const set = (id,text) => { document.getElementById('soc-'+id).textContent = text; };
  const load = measured ? PanelState.backupLoad(livePower) : null;
  const g = PanelState.batteryGauge(lastReport, pct, load);
  const port = PanelState.powerPort('battery', livePower?.battery);
  const arc = document.getElementById('soc-arc');
  arc.style.visibility = pct > 0 ? '' : 'hidden';
  arc.setAttribute('stroke-dasharray', (pct || 0)+' 100');
  set('title', measured ? tr('Аккумулятор','Battery') : t('battery_snapshot'));
  set('pct', pct == null ? '—' : displayNumber(pct,0)+'%');
  set('energy', g.stored == null ? '—' : displayNumber(g.stored,2)+' / '+displayNumber(g.capacity,2)+' '+kwh);
  set('power', port.kw == null ? t('power_unknown') : t('power_'+port.direction)+(port.kw ? ' '+flowNumber(port.kw)+' '+kw : ''));
  set('floor', tr('Выше резерва','Above reserve')+(g.aboveFloor == null ? '' : ' '+displayNumber(g.floor*100,0)+'%'));
  set('above', g.aboveFloor == null ? '—' : displayNumber(g.aboveFloor,2)+' '+kwh);
  set('min', g.min == null ? '' : tr('Минимум АКБ ','Battery minimum ')+displayNumber(g.min,0)+'%');
  set('offgrid', tr('Без солнца и сети','No solar or grid'));
  set('duration', g.minutes == null ? '—' : '≈ '+Math.floor(g.minutes/60)+' '+t('hours_unit')+' '+g.minutes%60+tr(' мин',' min'));
  set('load', g.limited ? tr('Выше лимита разряда','Above discharge limit') :
    load > 0 ? (livePower.non_backup != null ? 'UPS ' : tr('При нагрузке ','At '))+flowNumber(load)+' '+kw : tr('Нет нагрузки для оценки','Load unavailable'));
}

let totalsTimer, totalsRequest;
const flowNumber = value => value.toLocaleString(locale(), {
  minimumFractionDigits:2, maximumFractionDigits:value > 0 && value < .01 ? 3 : 2
});

async function refreshTotals() {
  clearTimeout(totalsTimer);
  totalsRequest?.abort();
  totalsRequest = null;
  if (document.hidden || !lastReport || document.getElementById('view-now').hidden) return;
  const request = new AbortController();
  totalsRequest = request;
  const timeout = setTimeout(()=>request.abort(), 20000);
  let data = {};
  try {
    const response = await fetch('api/power_today', {signal:request.signal, cache:'no-store'});
    if (response.ok) data = await response.json();
  } catch {
    // Leave missing readings blank instead of showing a previous day's energy.
  } finally {
    clearTimeout(timeout);
  }
  if (totalsRequest !== request) return;
  totalsRequest = null;
  for (const el of document.querySelectorAll('[data-total]')) {
    const value = data[el.dataset.total];
    const partial = data.partial_fields?.includes(el.dataset.total) ??
      data.partial?.includes(el.closest('.power-node').dataset.port);
    el.textContent = Number.isFinite(value) ? (partial ? '≈' : '') + flowNumber(value) : '—';
  }
  document.getElementById('totals-partial').hidden = !data.partial?.length;
  totalsTimer = setTimeout(refreshTotals, 30000);
}

let powerStream, powerTimer, powerRequest, livePower;
function refreshPower() {
  refreshTotals();
  clearTimeout(powerTimer);
  powerStream?.close();
  powerStream = null;
  powerRequest?.abort();
  powerRequest = null;
  if (document.hidden || !lastReport || (document.getElementById('view-now').hidden &&
      (document.getElementById('view-forecast').hidden || chartDay !== 0))) {
    renderPower({});
    return;
  }
  if (!window.EventSource) {
    pollPower();
    return;
  }
  const stream = new EventSource('api/power_flow?stream=1');
  powerStream = stream;
  const fallback = () => {
    if (powerStream !== stream) return;
    stream.close();
    powerStream = null;
    clearTimeout(powerTimer);
    renderPower({});
    pollPower();
  };
  const heartbeat = () => {
    if (powerStream !== stream) return;
    clearTimeout(powerTimer);
    powerTimer = setTimeout(fallback, 20000);
  };
  stream.onmessage = event => {
    if (powerStream !== stream) return;
    heartbeat();
    renderPower(JSON.parse(event.data), true);
  };
  stream.addEventListener('ping', heartbeat);
  stream.onerror = fallback;
  powerTimer = setTimeout(fallback, 8000);
}

async function pollPower() {
  const request = new AbortController();
  powerRequest = request;
  const timeout = setTimeout(()=>request.abort(), 12000);
  let power = {};
  try {
    const response = await fetch('api/power_flow', {signal:request.signal, cache:'no-store'});
    if (response.ok) power = await response.json();
  } catch {
    // Missing readings stop the animation, even when the plan is still visible.
  } finally {
    clearTimeout(timeout);
  }
  if (powerRequest !== request) return;
  powerRequest = null;
  renderPower(power);
  powerTimer = setTimeout(refreshPower, 15000);
}

let powerAt, powerLive;
function renderPower(power, live = false, at = new Date()) {
  powerAt = at;
  powerLive = live;
  const previous = livePower;
  const previousGrid = previous?.grid_state, previousSoc = previous?.soc, previousPv = previous?.solar;
  livePower = power;
  const split = document.getElementById('power-split');
  const kw = t('unit_kw');
  split.hidden = power.non_backup == null || power.backup == null;
  split.innerHTML = '';
  if (!split.hidden) {
    split.innerHTML = '<span>UPS <b>'+flowNumber(power.backup)+' '+kw+'</b></span><span>'+
      copyFor('Вне UPS','Outside UPS')+' <b>'+flowNumber(power.non_backup)+' '+kw+'</b></span>';
    if (power.phases?.length && power.grid_state === 'on') {
      const ok = power.phases.every(x=>Number.isFinite(x) && x >= -.05) &&
        Math.abs(power.phases.reduce((a,b)=>a+b,0)-power.non_backup) <= .15;
      const note = document.createElement('span');
      note.textContent = ok ? power.phases.map((x,i)=>'L'+(i+1)+' '+flowNumber(Math.max(0,x))).join(' · ')+' '+kw
        : copyFor('Проверьте показания CT','Check CT readings');
      split.append(note);
    }
  }
  if (power.grid_state !== previousGrid) renderOverview();
  else {
    if (previousSoc !== power.soc) renderBatteryLevel();
    else if (previous?.home !== power.home || previous?.backup !== power.backup || previous?.battery !== power.battery)
      renderBatteryGauge(power.soc ?? PanelState.summary(lastReport,lastStatus).batteryPct, Number.isFinite(power.soc));
    if ((previousPv !== power.solar || previousSoc !== power.soc) && !document.getElementById('view-now').hidden)
      renderEnergy(lastToday, power);
  }

  if (!document.getElementById('view-forecast').hidden && chartDay === 0 && displayedDay) {
    if (previousGrid && previousGrid !== power.grid_state) loadDayChart();
    const h = displayedDay.hours.find(x=>x.current);
    const redrawSun = h && (h.live_kw !== power.solar || h.load_actual_kw !== power.home);
    if (h && updateCurrentReadings(displayedDay,power)) {
      if (redrawSun) renderSunStory(displayedDay);
      const el = document.getElementById('daychart0');
      const opt = dayOption(displayedDay, (Date.now()-Date.parse(h.start_utc))/3600000,
        el.offsetWidth<520, !!el.closest('#chart-dialog'), el.clientHeight);
      chartOf('daychart0').setOption({series:opt.series,animationDurationUpdate:0});
    }
  }

  document.getElementById('power-soc').textContent = Number.isFinite(power.soc) ? ' · '+Math.round(power.soc)+'%' : '';
  let available = 0;
  for (const node of document.querySelectorAll('.power-node')) {
    const port = node.dataset.port;
    const wire = document.querySelector(`.power-links [data-port="${port}"]`);
    const {kw, direction, reverse} = PanelState.powerPort(port, power[port], power.grid_state);
    const outage = direction === 'outage';
    node.classList.toggle('grid-off', outage);
    const value = node.querySelector('b');
    value.textContent = outage ? t('power_outage') : '—';
    if (outage || kw != null) available++;
    if (kw != null) {
      const unit = document.createElement('small');
      unit.textContent = ' '+t('unit_kw');
      value.textContent = flowNumber(kw);
      value.append(unit);
    }
    value.title = direction ? t('power_'+direction) : t('power_unknown');
    value.dataset.arrow = ({charge:'↘ ', discharge:'↖ ', import:'↗ ', export:'↙ '})[direction] || '';
    wire.classList.toggle('moving',kw > 0);
    wire.classList.toggle('reverse',reverse);
    wire.style.setProperty('--duration', kw >= 4 ? '.6s' : kw >= 2 ? '.75s' : kw >= 1 ? '1s' : '1.5s');
  }
  const time = document.getElementById('power-time');
  time.classList.toggle('active',available === 4);
  const stamp = at.toLocaleTimeString(locale(), {
    timeZone:lastReport?.site?.time_zone || undefined, hour:'2-digit',minute:'2-digit',second:'2-digit'
  });
  time.textContent = available ? t(available < 4 ? 'power_partial' : live ? 'power_live' : 'power_poll',{v:stamp}) : t('power_missing');
}

function renderFlow(sun) {
  const el = document.getElementById('solar-split');
  const rows = [
    ['flow_home',sun.toHomeKwh,'var(--sun)'],
    ['flow_battery',sun.toBatteryKwh,'var(--accent)'],
    ['flow_lost',sun.curtailedKwh,'var(--warn)'],
  ];
  if (rows.some(([,v])=>v == null)) {
    el.textContent = t('no_data');
    return;
  }
  const total = rows.reduce((sum,[,v])=>sum+v,0);
  const bars = rows.filter(([,v])=>v>0).map(([,v,color])=>`<i style="flex:${v};background:${color}"></i>`);
  el.innerHTML = `<div class="sub">${t(sun.window === 'today' ? 'flow_today' : 'flow_next')}</div>`
    + (total ? `<div class="flow-bar">${bars.join('')}</div>` : '')
    + rows.map(([key,v,color])=>`<div class="flow-row"><span style="--dot:${color}">${t(key)}</span>
      <b>${kwhText(v)} ${t('unit_kwh')}${total ? ' · '+displayNumber(100*v/total,0)+'%' : ''}</b></div>`).join('');
}

function tiltDate(day, year=false) {
  return new Date(day+'T00:00:00Z').toLocaleDateString(LANG==='ru'?'ru-RU':'en-GB',
    {day:'numeric',month:'long',year:year?'numeric':undefined,timeZone:'UTC'});
}

function renderTilt(state) {
  const card = document.getElementById('tilt-reminder');
  const log = document.getElementById('tilt-log');
  if (document.querySelector('#pv-editor .tilt-manual input:checked')) updateTiltPreviews();
  const rows = (state?.rows || []).filter(r=>r.pending || r.soon);
  const due = rows.filter(r=>r.pending);
  card.hidden = !rows.length;
  log.hidden = !state?.journal?.length;
  log.querySelector('summary').textContent = copyFor('Журнал изменений наклона','Tilt change log');
  if (!log.hidden) {
    log.querySelector('div').innerHTML = state.journal.map(e=>
      '<div class="tilt-record"><span class="muted">'+tiltDate(e.date,true)+'</span><span>'+esc(e.name)+
      '</span><b>'+e.before+'° → '+e.angle+'°</b></div>').join('');
  }
  if (card.hidden || card.dataset.key===LANG+state.revision) return;
  card.dataset.key = LANG+state.revision;
  card.querySelector('h2 span').textContent = due.length ? copyFor('Пора изменить наклон панелей','Time to adjust panel tilt') :
    copyFor('Скоро нужно изменить наклон панелей','Panel tilt change coming up');
  card.querySelector('.sub').textContent = copyFor('До подтверждения прогноз учитывает прежний угол каждого массива.',
    'The forecast uses each array’s previous tilt until you confirm the change.');
  const confirm = copyFor('Изменил','Changed');
  const list = card.querySelector('.tilt-items');
  list.innerHTML = rows.map((r,i)=>
    '<div class="tilt-action"><svg viewBox="0 0 56 56" aria-hidden="true" fill="none" stroke-linecap="round">'+
    '<path d="M4 51H53" stroke="#69778b"/><g transform="translate(5 50)">'+
    '<path d="M0 0h46" stroke="#9aa3b2" stroke-dasharray="3 4" stroke-width="2" transform="rotate(-'+r.angle+')"/>'+
    '<path d="M0 0h46" stroke="var(--sun)" stroke-width="4" transform="rotate(-'+r.target+')"/></g></svg>'+
    '<div><b>'+esc(r.name)+'</b><div class="muted">'+copyFor('По плану ','Scheduled for ')+tiltDate(r.due)+'</div></div>'+
    '<span>'+r.angle+'° → <strong>'+r.target+'°</strong></span>'+
    (r.pending ? '<button data-index="'+i+'" aria-label="'+esc(confirm+' · '+r.name)+'">✓　'+confirm+'</button>' : '')+'</div>').join('');
  const actions = card.querySelector('.tilt-actions');
  actions.hidden = !due.length;
  if (!due.length) return;
  const day = actions.querySelector('input');
  day.min = due.map(r=>r.earliest).sort()[0];
  day.value = day.max = state.today;
  day.setAttribute('aria-label',copyFor('Фактическая дата изменения','Actual change date'));
  day.onchange = ()=>{
    actions.querySelector('span').textContent = day.value===state.today ?
      copyFor('Сегодня, ','Today, ')+tiltDate(state.today) : day.value ? tiltDate(day.value,true) : copyFor('Выбрать дату','Choose date');
  };
  day.onchange();
  const all = actions.querySelector('button');
  all.hidden = due.length<2;
  all.textContent = copyFor('Изменил на всех','Changed all');
  all.onclick = ()=>submit(due);
  list.onclick = event=>{
    const button = event.target.closest('button');
    if (button) submit([rows[button.dataset.index]]);
  };
  async function submit(selected) {
    const message = document.getElementById('tilt-message');
    const min = selected.map(r=>r.earliest).sort().at(-1);
    if (!day.value || day.value<min || day.value>state.today) {
      message.textContent = copyFor('Выберите дату в пределах ','Choose a date within ')+tiltDate(min,true)+' – '+tiltDate(state.today,true);
      return;
    }
    const buttons = card.querySelectorAll('button');
    buttons.forEach(b=>b.disabled=true);
    message.textContent = '';
    try {
      const response = await fetch('api/tilt/confirm',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({date:day.value,ids:selected.map(r=>r.id),revision:state.revision})});
      if (response.status===409) {
        message.textContent = copyFor('Данные изменились. Проверьте дату и массивы.','Data changed. Check the date and arrays.');
        await load();
        return;
      }
      if (!response.ok) throw Error();
      lastStatus.tilt = await response.json();
      renderTilt(lastStatus.tilt);
      shadeData = null; shadeUntil = 0; shadeRequest++;
      message.textContent = copyFor('Изменение записано. Обновляем прогноз…','Change saved. Refreshing forecast…');
      setTimeout(()=>{message.textContent='';load();},5000);
    } catch {
      message.textContent = copyFor('Не удалось подтвердить запись. Обновите страницу и проверьте журнал.',
        'Could not verify the change. Refresh and check the log.');
    } finally { buttons.forEach(b=>b.disabled=false); }
  }
}

function riskDuration(minutes) {
  if (minutes == null) return '—';
  const hours = Math.floor(minutes/60), rest = minutes%60;
  return [hours && hours+' '+t('hours_unit'), (rest || !hours) && rest+' '+t('risk_minutes')].filter(Boolean).join(' ');
}

function renderRisk(risk, reason) {
  const el = document.getElementById('risk');
  el.hidden = !Array.isArray(risk?.risk_hours);
  if (el.hidden) { delete el.dataset.start; return; }
  const windows = PanelState.riskPeriods(risk);
  const list = document.getElementById('risk-windows');
  const bars = document.getElementById('risk-hours');
  const summary = document.getElementById('risk-peak');
  const minutes = PanelState.hourlyOutageMinutes(risk);
  const max = Math.max(0,...minutes);
  const note = document.getElementById('risk-reason');
  note.textContent = reason || '';
  note.hidden = !reason;
  const mean = Number.isFinite(risk.mean_duration_hours) ? Math.round(60*risk.mean_duration_hours) : null;
  const days = Number.isFinite(risk.days_observed) ? risk.days_observed.toLocaleString(locale(),{
    style:'unit',unit:'day',unitDisplay:'long',maximumFractionDigits:1
  }) : '—';
  const count = risk.outages_count;
  const outages = t('risk_outages')[new Intl.PluralRules(locale()).select(count)];
  document.getElementById('risk-detail').textContent = t('risk_stats',{
    d:days,n:displayNumber(count)+' '+outages,v:riskDuration(mean).replaceAll(' ',' ')
  });
  list.hidden = !windows.length;
  el.querySelector('.risk-body').hidden = !max;
  document.getElementById('risk-max').textContent = t('risk_max',{v:riskDuration(max)});
  const pad = h=>String(h).padStart(2,'0');
  const range = (a,b)=>pad(a)+':00–'+pad(b)+':00';
  const label = hours=>range(hours[0],hours.at(-1)+1);
  const total = value=>t('risk_total',{v:riskDuration(value),d:days});
  bars.innerHTML = minutes.map((value,h)=>{
    const i = windows.findIndex(w=>w.hours.includes(h));
    const text = esc(range(h,h+1)+' · '+total(value)+' · '+t('risk_local'));
    return '<i role="img" aria-label="'+text+'" title="'+text+'" '+(i<0?'':'data-window="'+i+'" ')+
      'class="'+(value?'':'empty')+'" style="height:'+(max ? value/max*100 : 0)+'%"></i>';
  }).join('');
  if (!windows.length) {
    delete el.dataset.start;
    list.replaceChildren();
    summary.textContent = t(minutes.length ? 'risk_none' : 'risk_missing');
    return;
  }
  const icons = [
    'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z M17 3v6 M14 6h6',
    'M2 18h20 M5 21h14 M6 15a6 6 0 0 1 12 0 M12 2v4 M3.5 7l2 2 M20.5 7l-2 2 M1 14h2 M21 14h2',
    'M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5L19 19 M5 19l1.5-1.5 M17.5 6.5L19 5',
    'M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z'
  ];
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.window : null;
  list.innerHTML = windows.map(({hours,peak,minutes},i)=>{
    const path = icons[Math.floor((peak ?? hours[0])/6)];
    const text = esc(label(hours)+(minutes==null ? '' : ' · '+total(minutes))+' · '+t('risk_local'));
    return '<button type="button" data-window="'+i+'" aria-controls="risk-hours risk-peak" title="'+text+'" aria-label="'+text+'">'+
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="'+path+'"/></svg>'+label(hours)+'</button>';
  }).join('');
  function select(i) {
    const {hours,peak} = windows[i];
    [...bars.children].forEach((bar,h)=>{
      bar.classList.toggle('selected',hours.includes(h));
      bar.classList.toggle('peak',h===peak);
    });
    [...list.children].forEach((button,index)=>button.setAttribute('aria-pressed',String(index===i)));
    const showPeak = max && peak!=null;
    const name = showPeak ? t('risk_peaks')[Math.floor(peak/6)] : t('risk_window');
    const value = showPeak ? range(peak,peak+1) : label(hours);
    const detail = showPeak ? total(minutes[peak]) : t(minutes.length ? 'risk_none' : 'risk_missing');
    summary.innerHTML = '<span>'+name+' · <strong>'+value+'</strong></span><span>'+detail+'</span>';
  }
  list.onclick = bars.onclick = event=>{
    const target = event.target.closest('[data-window]');
    if (!target) return;
    const i = +target.dataset.window;
    el.dataset.start = windows[i].hours[0];
    select(i);
  };
  let chosen = windows.findIndex(w=>w.hours[0]===Number(el.dataset.start));
  if (chosen<0) {
    delete el.dataset.start;
    const peaks = windows.map(w=>w.peak==null ? -1 : risk.hourly_probability[w.peak]);
    chosen = peaks.indexOf(Math.max(...peaks));
  }
  select(chosen);
  if (focused != null) list.children[focused]?.focus({preventScroll:true});
}

function renderEnergy(day, power) {
  const card = document.getElementById('energy-card');
  card.hidden = !day?.hours?.length;
  if (card.hidden) return;
  const hours = day.hours;
  const labels = hours.map(h=>h.label+':00');
  const line = (name,axis,color,planned,value) => ({
    name:t(name), type:'line', xAxisIndex:axis, yAxisIndex:axis, showSymbol:false,
    itemStyle:{color}, lineStyle:{width:2,type:planned ? 'dashed' : 'solid'},
    data:hours.map(h=>value(h) ?? null),
  });
  const metric = (key,value,digits=1)=>{
    const reading = Number.isFinite(value)
      ? '<strong>'+displayNumber(value,digits)+'</strong> <span>'+t('unit_kwh')+'</span>'
      : '<strong>—</strong>';
    return '<div><small>'+t(key)+'</small>'+reading+'</div>';
  };
  document.getElementById('energy-totals').innerHTML =
    metric('energy_produced',day.actual_kwh,2)+metric('energy_day_forecast',day.forecast_kwh)+
    metric('energy_remaining',PanelState.remainingSolar(day));

  // Compare like-for-like hours. The unfinished hour's actual_kw is energy so far, not power.
  const baseline = h=>h.day_forecast?.p50 ?? h.forecast?.p50;
  const completed = hours.filter(h=>h.past && Number.isFinite(h.actual_kw) && Number.isFinite(baseline(h)));
  const summary = document.getElementById('energy-comparison');
  const actualKwh = completed.reduce((sum,h)=>sum+h.actual_kw,0);
  // Ignore overnight standby readings that round to 0.00 kWh.
  summary.hidden = Math.round(actualKwh*100) <= 0;
  if (!summary.hidden) {
    const predictedKwh = completed.reduce((sum,h)=>sum+baseline(h),0);
    const total = value=>displayNumber(value,2)+' '+t('unit_kwh');
    summary.innerHTML = '<span>'+t('energy_hours',{n:completed.length})+'</span><strong>'
      +t('energy_actual')+' '+total(actualKwh)+'</strong><b>'+t('energy_expected')+' '+total(predictedKwh)+'</b>';
  }
  const forecast = (h,key)=>h.past ? null : h.forecast?.[key];
  const measured = h=>h.current ? power?.solar ?? h.live_kw : h.past ? h.actual_kw : null;
  const actual = (key,axis,color,read)=>({
    ...line(key,axis,color,false,read),markLine:marker,showSymbol:true,showAllSymbol:true,
    symbol:'circle',symbolSize:5,lineStyle:{width:2.5,color},areaStyle:{opacity:.10},z:5,
  });
  const band = (value,opacity)=>({
    type:'line',stack:'range',silent:true,symbol:'none',lineStyle:{opacity:0},
    areaStyle:{color:'#eab83d',opacity},tooltip:{show:false},data:hours.map(value),
  });
  const now = hours.findIndex(h=>h.current);
  const marker = now < 0 ? undefined : {symbol:'none',silent:true,label:{show:false},
    lineStyle:{type:'dotted',color:EC.ink},data:[{xAxis:now}]};
  chartOf('energy-chart').setOption({
    animation:false, axisPointer:{link:[{xAxisIndex:'all'}]},
    tooltip:{...TOOLTIP,trigger:'axis',formatter:items=>{
      const h = hours[items[0].dataIndex];
      return [esc(labels[items[0].dataIndex]), ...items.filter(i=>Number.isFinite(i.value))
        .map(i=>i.marker+esc(h.current && i.seriesName===t('ser_actual') ? t('energy_live') : i.seriesName)+' '+displayNumber(i.value,2)+(i.axisIndex === 1 ? '%' : ' '+t('unit_kw'))),
        h.forecast && !h.past ? 'P10–P90 · '+displayNumber(h.forecast.p10,2)+'–'+displayNumber(h.forecast.p90,2)+' '+t('unit_kw') : ''].filter(Boolean).join('<br>');
    }},
    grid:[{left:36,right:16,top:24,height:112},{left:36,right:16,top:170,height:60}],
    xAxis:[0,1].map(i=>({...axisX(labels),gridIndex:i,boundaryGap:false,axisLabel:{show:!!i,color:EC.ink,hideOverlap:true}})),
    yAxis:[axisY(0,undefined,t('unit_kw')),{...axisY(0,100,'%'),gridIndex:1,interval:50}],
    series:[
      band(h=>forecast(h,'p10') ?? null,0),
      band(h=>forecast(h,'p90') == null || forecast(h,'p10') == null ? null : h.forecast.p90-h.forecast.p10,.16),
      actual('ser_actual',0,'#56dba5',measured),
      line('ser_forecast',0,'#eab83d',true,h=>h.past ? baseline(h) : h.forecast?.p50),
      actual('ser_soc_actual',1,'#58cbff',h=>h.current ? power?.soc ?? h.soc_pct : h.past ? h.soc_pct : null),
      line('ser_soc_plan',1,'#b8adff',true,h=>h.soc_plan_pct),
      {...line('ser_floor_plan',1,EC.ink,true,h=>h.floor_plan_pct),step:'middle'},
    ],
  },true);
}

function setAnswer(id, tone, value) {
  const card = document.getElementById('card-'+id);
  card.classList.remove('good','warn','bad');
  if (tone) card.classList.add(tone);
  const output = document.getElementById(id+'-value');
  output.textContent = value;
  output.classList.toggle('long', value.length > 10 || (id === 'night' && value.length > 9 && /[0-9]/.test(value)));
}
// The Now tab's answers: what happens in an outage, what the sun brings and
// whether the night buys from the grid, then one value per inverter zone.
function renderPlan(s) {
  if (!s.hasReport) { renderRisk(null); document.getElementById('decision').innerHTML = ''; return; }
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
  } else if (o.reserveKwh == null) {
    status = t('outage_unknown');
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
  const autonomy = o.now ? o.now.autonomy_h : o.autonomyHours;
  setAnswer('outage', tone, autonomy == null ? '—' : hoursOf(autonomy)+' '+t('hours_unit'));
  const shield = document.getElementById('shield-mark');
  shield.style.display = !panelOnline || s.stale || o.covered == null || !holds ? 'none' : '';
  shield.setAttribute('d',tone === 'good' && !s.floorRelaxed && s.grid !== 'off' ? 'M-10 0-3 7 11-8' : 'M0-10V2M0 10v1');
  const required = holds ? t('required',{h:hoursOf(o.reserveHours),v:kwhText(o.reserveKwh)}) : t('outage_none');
  document.getElementById('outage-status').textContent = o.now || o.reserveKwh == null ? status
    : o.shortfallKwh > 0 ? why : required;
  if (holds && s.grid !== 'off' && !o.now && o.covered != null && !s.stale && panelOnline && !o.shortfallKwh && !s.floorRelaxed) {
    const readiness = document.createElement('strong');
    readiness.className = o.covered ? 'ok' : 'warning';
    readiness.textContent = t(o.covered ? 'ready' : 'insufficient');
    document.getElementById('health').append(readiness);
  }
  document.getElementById('outage-load').textContent = !o.now && o.criticalKw > 0 ? t('critical',{kw:displayNumber(o.criticalKw,2)}) : '';
  const down = PanelState.todayGridDown(lastToday);
  setInfo('outage', [status,why,down == null ? '' : down ? t('outage_today_hours',{d:lastToday.date,h:down}) : t('outage_today_none',{d:lastToday.date})]);
  renderRisk(r.outage_risk, why);

  // 2. The sun: today from midnight, or the next 24 hours while today is unknown.
  const lost = sun.curtailedKwh;
  const today = sun.window === 'today';
  const title = document.querySelector('#card-solar h3 [data-i18n]');
  title.dataset.i18n = today ? 'q_solar_today' : 'q_solar';
  title.textContent = t(title.dataset.i18n);
  const issue = Date.parse(r.issue_utc);
  setAnswer('solar', '', sun.pvKwh == null ? t('solar_unknown') : kwhText(sun.pvKwh));
  if (sun.pvKwh != null) {
    const unit = document.createElement('small');
    unit.textContent = ' '+t('unit_kwh');
    document.getElementById('solar-value').append(unit);
  }
  document.getElementById('solar-now').textContent = today ? t('solar_expected',{v:kwhText(sun.producedKwh)})
    : sun.loadKwh == null ? '' : t('solar_vs_load',{v:kwhText(sun.loadKwh)});
  document.getElementById('solar-fixed').textContent = sun.forecastKwh == null ? ''
    : t(sun.forecastFrom ? 'solar_forecast_first' : 'solar_forecast',{v:kwhText(sun.forecastKwh),h:sun.forecastFrom || sun.forecastIssued});
  const range = document.getElementById('solar-range');
  range.hidden = sun.pvLowKwh == null || sun.pvHighKwh == null || sun.pvKwh == null;
  document.getElementById('solar-band').textContent = range.hidden ? '' : 'P10–P90 · '+kwhText(sun.pvLowKwh)+'–'+kwhText(sun.pvHighKwh)+' '+t('unit_kwh');
  if (!range.hidden) range.innerHTML = `<div class="sub">${t('quantiles')}, ${t('unit_kwh')}</div><div class="quantiles">`
    + [sun.pvLowKwh,sun.pvKwh,sun.pvHighKwh].map((v,i)=>`<span>P${10+i*40}<b>${kwhText(v)}</b></span>`).join('')+'</div>';
  renderFlow(sun);
  const gap = night.tomorrowGapKwh;
  setInfo('solar', [
    today ? t('solar_today_done',{done:kwhText(sun.producedKwh), ahead:kwhText(sun.aheadKwh)}) : '',
    !today && Number.isFinite(issue) ? t('when_24h',{a:reportTime(r.issue_utc),b:reportTime(new Date(issue+864e5).toISOString())}) : '',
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
    nightValue = t('night_charge', vars);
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

  setAnswer('night', nightTone, nightValue);
  // The plan's night: tonight once past noon, the night just ending before it.
  const planIssue = Date.parse(r.issue_utc);
  const nightStart = Number.isFinite(planIssue) ? planIssue - (siteHour(planIssue) < 12 ? 864e5 : 0) : null;
  document.getElementById('night-when').textContent = nightStart == null ? ''
    : t('when_night',{a:siteDate(nightStart), b:siteDate(nightStart, 1)});
  document.getElementById('night-why').textContent = night.state === 'no_plan' || night.state === 'no_tariff' ? nightWhy
    : [night.state === 'none' ? t('bought',{v:kwhText(night.chargeKwh)}) : '',
       night.targetPct == null ? '' : t('zone_goal',{p:night.targetPct})].filter(Boolean).join(' · ');
  if (s.calibrationWindow) document.getElementById('night-when').textContent += ' · '+t('night_calibration',{v:s.calibrationWindow});
  const base = night.costDay != null && night.savingsDay != null ? night.costDay + night.savingsDay : null;
  const scenario = night.scenario && night.state !== 'no_plan' && night.state !== 'no_tariff' ? t('night_scenario_'+night.scenario)+'. ' : '';
  const riskLabels = {outage:copyFor('серия отключений','outage series'),low_soc:copyFor('заряд близок к резерву','charge near reserve'),
    uncertain:copyFor('неопределённый прогноз','uncertain forecast')};
  const risks = (r.advisory?.optimizer?.night_scenario?.risks || []).map(k=>riskLabels[k]).filter(Boolean);
  if (risks.length) document.getElementById('night-why').textContent += ' · '+scenario+risks.join(', ');
  setInfo('night', [nightWhy,scenario + (base == null ? ''
    : t('night_cost',{cost:displayNumber(night.costDay), base:displayNumber(base), save:displayNumber(night.savingsDay)}))]);

  // The headline: the three answers in one breath, then what reached the inverter.
  const a = r.advisory || {};
  let applied;
  if (s.mode === 'shadow' || r.apply_mode !== true) applied = t('head_shadow');
  else if (s.hasWriteErrors) applied = t('head_errors',{v:a.apply_errors.join('; ')});
  else if (s.application === 'paused') applied = t('head_paused');
  else if (Array.isArray(a.applied) && a.applied.length) applied = t('head_written',{v:a.applied.join(', ')});
  else if (a.held_commands?.length) applied = '';
  else if (s.application === 'held' || s.application === 'ample') applied = t('application_'+s.application);
  else applied = s.deferredCount > 0 ? '' : t('head_unchanged');
  if (a.held_commands?.length && s.mode === 'apply' && r.apply_mode === true) {
    const groups = new Map();
    for (const {inverter,kind,n} of a.held_commands) {
      const key = kind+'|'+inverter;
      if (!groups.has(key)) groups.set(key,{inverter,kind,zones:[]});
      groups.get(key).zones.push(n);
    }
    for (const {inverter,kind,zones} of groups.values()) {
      const label = t(zones.length === 1 ? 'zone_n' : 'held_zones',{n:zones.join(', ')});
      applied += (applied ? ' ' : '') + (inverter ? inverter+' · ' : '') + t('held_'+kind,{zones:label});
    }
  } else if (s.deferredCount > 0 && r.apply_mode === true) {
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
      : z.change === 'held' || z.change === 'ample' ? esc(t('zone_'+z.change,{v:z.target}))
      : z.change === 'raise' ? `<span class='zone-up'>↑ ${z.target}%</span>`
      : z.change === 'lower' ? `<span class='zone-down'>↓ ${z.target}%</span>`
      : esc(t('zone_same',{v:z.target}));
    // The flag's own reason (the tariff, the reserve) belongs to the flag;
    // "why" explains the zone's value.
    const flagWhy = (LANG === 'en' && z.reasonEn) || z.reason;
    const charge = z.gridCharge == null ? t('charge_none')
      : t((z.flagHeld ? 'flag_held_' : 'charge_') + (z.gridCharge ? 'on' : 'off')) + (flagWhy ? ' — ' + flagWhy : '');
    const reason = z.target == null ? '' : z.gridCharge ? t('zone_why_night')
      : !p.fromOptimizer || (reservePct != null && holds && z.target >= reservePct) ? t('zone_why_reserve')
      : z.target <= minPct ? t('zone_why_min') : t('zone_why_plan');
    return `<tr><td>${esc(t('zone_n',{n:z.n}))}</td><td>${esc(z.from)}</td><td data-label="${t('th_cur_soc')}">${now}</td><td data-label="${t('th_zone_plan')}">${planCell}</td>`
      + `<td data-label="${t('th_zone_charge')}">${esc(charge)}</td><td data-label="${t('th_why')}">${esc(reason)}</td></tr>`;
  }).join('');
  renderZoneTrack(p.zones);
  const strategyTitle = night.state === 'charge' ? t('head_night_charge',{v:kwhText(night.chargeKwh)})
    : night.state === 'none' ? t('head_night_none') : nightValue;
  renderStrategy(r,strategyTitle,nightWhy,s.batteryPct);
  renderReasons(r,s,nightWhy,applied);
}
// Keep the reasoning tied to the report, even when the live meter has moved on.
function renderReasons(r,s,nightWhy,applied) {
  const {solar,outage,night,fromOptimizer} = PanelState.plan(r);
  const tr = copyFor, v = displayNumber, unit = t('unit_kwh');
  const rows = [];
  const add = (tone,path,title,body)=>{
    const text = esc(body).replace(/(≈?\d+(?:[.,]\d+)?(?:%| (?:кВт·ч|кВт|ч|kWh|kW|h)))/gu,'<b>$1</b>');
    rows.push(`<article style="--tone:var(--${tone})"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path}"/></svg>
      <div><h3>${esc(title)}</h3><p>${text}</p></div></article>`);
  };
  const alerts = PanelState.reportGroups(r.summary).groups.find(g=>g.key==='attention')?.lines || [];
  const warning = document.getElementById('why-alert');
  warning.hidden = !alerts.length;
  warning.textContent = alerts.join('\n');
  document.getElementById('why-when').textContent = t('report_time',{v:reportTime(r.issue_utc)});

  if (solar.pvKwh != null && solar.loadKwh != null) {
    const gap = solar.loadKwh-solar.pvKwh;
    const amount = v(Math.abs(gap))+' '+unit;
    const title = Math.abs(gap)<.05 ? tr('Генерация близка к расходу','Solar matches demand')
      : gap>0 ? tr('Дефицит солнечной энергии ','Solar shortfall of ')+amount : tr('Избыток ','Surplus of ')+amount;
    add('sun','M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0',
      title,t('head_solar',{pv:v(solar.pvKwh),load:v(solar.loadKwh)}));
  }
  if (outage.reserveKwh != null) {
    const held = outage.reserveKwh>0;
    let body = t('outage_none');
    if (held) {
      body = outage.active ? tr('Сейчас действует резерв на серию отключений.','A reserve for recurring outages is active.') : tr('На случай отключения сети.','For a grid outage.');
      if (outage.reserveHours != null && outage.criticalKw != null)
        body += tr(' При нагрузке ',' At ')+v(outage.criticalKw,2)+' '+t('unit_kw')
          +tr(' запас рассчитан на ',' the target covers ')+v(outage.reserveHours)+' '+t('hours_unit')+'.';
      if (outage.shortfallKwh > 0) body += ' '+t('outage_not_fit',{v:v(outage.shortfallKwh)});
    }
    add('good','M12 2 4 5v6q0 7 8 11 8-4 8-11V5Z M9 12l2 2 4-5',
      held ? t('outage_reserve',{v:v(outage.reserveKwh)}) : tr('Резерв','Reserve'),body);
  }
  const charge = night.state==='charge';
  const nightTitle = charge ? tr('Из сети ночью ≈','Overnight grid charge ≈')+v(night.chargeKwh)+' '+unit
    : night.state==='none' ? tr('Без ночной зарядки','No overnight charge') : tr('Заряд батареи','Battery charging');
  if (night.state==='none' && night.chargeKwh != null) {
    nightWhy = tr('По расчёту, батареи и солнца хватит на часы дорогого тарифа.',
      'The battery and solar generation should cover peak-rate hours.');
  }
  add('night','M20.5 14A9 9 0 0 1 10 3.5 9 9 0 1 0 20.5 14Z',
    fromOptimizer && night.chargeKwh != null ? nightTitle : tr('План зарядки','Charging plan'),
    r.advisory.optimizer?.floor_relaxed ? t('opt_floor_relaxed')
      : night.state==='none' && night.chargeKwh == null ? t('night_why_no_plan') : nightWhy);

  let changes = applied;
  if (s.application==='unchanged') changes = tr('В этом расчёте новых записей не было.','No writes during this run.');
  if (s.application==='held' && !r.advisory.held_commands?.length && Array.isArray(r.advisory.held_zones)) {
    const zones = r.advisory.held_zones.join(', ');
    changes = tr('По правилам записи пока не меняем настройки зон ','Write rules kept the settings for zones ')+zones+'.';
  }
  const floor = r.advisory.recommended_floor_soc;
  const floorText = Number.isFinite(floor) ? tr('Рекомендуемый минимум заряда ','Recommended charge floor ')+v(floor*100,0)+'%. ' : '';
  add(s.hasWriteErrors?'warn':'accent','M5 3h14v18H5Z M8 7h8v4H8Z M9 16h.1M12 16h.1M15 16h.1',
    tr('Инвертор','Inverter'),floorText+(changes || t('application_'+s.application)));
  document.getElementById('why-reasons').innerHTML = rows.join('');
}

// The full report groups its lines by subject, attention first.
function renderReportGroups(text) {
  const {groups} = PanelState.reportGroups(text);
  document.getElementById('noticefulltext').innerHTML = groups.map(g =>
    `<h4>${esc(t('group_'+g.key))}</h4><ul>${g.lines.map(line=>`<li>${esc(line)}</li>`).join('')}</ul>`).join('');
}
function dayChartGrid(height, narrow, expanded) {
  const top = 32;
  const available = Math.max(0, (height || 390) - top - 35 - 36);
  const power = Math.round(available * (expanded ? .72 : .68));
  const left = narrow ? 34 : 44;
  return [{left, right:16, top, height:power},
    {left, right:16, top:top + power + 36, height:available - power}];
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
      if (grid.some((area,i)=>area.left !== previous[i].left || area.top !== previous[i].top || area.height !== previous[i].height)) {
        chart.setOption({grid, xAxis:[{}, {axisLabel:{interval:el.clientWidth < 520 ? 5 : 2}}], animationDurationUpdate:expanded ? 0 : 600}, {silent:true});
      }
    }
    chart.resize();
    if (el.id === 'sun-curve') drawHourAxis(chart);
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
  if (el.id === 'daychart0') dialog.append(document.getElementById('layer-controls'));
  dialog.append(el);
  document.body.classList.add('chart-open');
  dialog.showModal();
  resizeCharts();
}
function restoreChart() {
  if (!expandedChart) return;
  const {el, placeholder, button} = expandedChart;
  if (el.id === 'daychart0') placeholder.before(document.getElementById('layer-controls'));
  placeholder.replaceWith(el);
  expandedChart = null;
  document.body.classList.remove('chart-open');
  resizeCharts();
  button.focus({preventScroll:true});
}
const tabs = ['now','forecast','optimization','history','learning','settings'];
function selectTab(name, focus=false) {
  for (const key of tabs) {
    const selected = key === name;
    document.getElementById('view-'+key).hidden = !selected;
    const button = document.getElementById('tab-'+key);
    button.setAttribute('aria-selected',String(selected)); button.tabIndex = selected ? 0 : -1;
    if (selected && focus) button.focus();
  }
  if (window.matchMedia('(max-width:640px)').matches) window.scrollTo(0,0);
  refreshPower();
  if (name === 'forecast') { positionHours(); loadShadeMap(); }
  if (name === 'learning') renderLearning(lastReport || {});
  if (name === 'history') { loadHistory(); EnergyStats.load(); loadArrayEnergy(); }
  if (name === 'now' && lastReport) renderEnergy(lastToday, livePower);
  resizeCharts();
}
function stepDay(delta) {
  const day = PanelState.clampDay(chartDay, delta, chartDayRange);
  if (day === chartDay) return;
  chartDay = day;
  displayedDay = null;
  refreshPower();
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
  const action = (step,label)=>'<button type="button" onclick="advanceSetup('+step+')">'+label+'</button>';
  root.hidden = false;
  if (setupStep<0) {
    root.innerHTML = '<div class="guide-entry"><div><strong>'+tr('Настройка станции','Station setup')+'</strong><small>'+
      (s.missing.length ? tr('Обязательные датчики · ','Required sensors · ')+(s.required.length-s.missing.length)+'/'+s.required.length :
       tr('Все пять основных датчиков доступны','All five core sensors available'))+'</small></div>'+
      action(0,tr('Открыть мастер','Start setup'))+action(4,title)+'</div>';
    return;
  }
  const nav = steps.map((name,i)=>'<button type="button" '+(i===setupStep?'aria-current="step" ':'')+
    'onclick="advanceSetup('+i+')" '+(i===4 && setupStep!==4?'disabled':'')+'><b>'+(i+1)+'</b>'+name+'</button>').join('');
  root.innerHTML = '<nav aria-label="'+tr('Шаги настройки','Setup steps')+'">'+nav+'</nav>';
  const header = document.getElementById('guide-header');
  header.innerHTML = '<div><h2>'+(setupStep===4?title:steps[setupStep])+'</h2>'+
    '<button class="secondary" onclick="showSetupStep(-1)">'+tr('Все настройки','All settings')+'</button></div>'+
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
    '<button type="button" data-target="'+esc(key)+'" onclick="openSetting(this.dataset.target)">'+
    '<b class="'+(ok?'pass':ok===null?'neutral':'review')+'">'+(ok?'✓':'–')+'</b><span>'+label+'<small>'+esc(note)+'</small></span><i>›</i></button>').join('')+
    '<button class="secondary" onclick="advanceSetup(4)">'+tr('Проверить снова','Check again')+'</button>';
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
    shadeData = null; shadeUntil = 0; shadeRequest++;
    yieldData = null; yieldRequest++; yieldLoading = false;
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
function initPanelNavigation() {
  const layers = document.getElementById('toggle-layers');
  layers.addEventListener('click',()=>{
    layers.setAttribute('aria-expanded',String(layers.getAttribute('aria-expanded') !== 'true'));
    resizeCharts();
  });
  document.querySelectorAll('[data-expand-chart]').forEach(button=>{
    button.addEventListener('click',()=>expandChart(button));
  });
  const dialog = document.getElementById('chart-dialog');
  document.getElementById('chart-close').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('close',restoreChart);
  document.querySelector('.tabs').addEventListener('keydown',event=>{
    if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
    event.preventDefault();
    const keys = tabs;
    const active = keys.findIndex(key=>document.getElementById('tab-'+key).getAttribute('aria-selected') === 'true');
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? keys.length-1 : (active+keys.length+(event.key === 'ArrowRight' ? 1 : -1))%keys.length;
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
const reviewRow = cells => '<tr>' + cells.map(v => '<td>' + esc(String(v)) + '</td>').join('') + '</tr>';

function renderJournal(journal) {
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
    return reviewRow([reportTime(item.time), label, change, reason, result]);
  }).join('');
}

function renderSavings(days) {
  const table = (headers, rows) => '<table><thead><tr>' +
    headers.map(k => '<th>' + esc(t(k)) + '</th>').join('') +
    '</tr></thead><tbody>' + rows.map(reviewRow).join('') + '</tbody></table>';
  const note = text => '<p class="sub">' + esc(text) + '</p>';
  const savings = days.filter(d => d.savings).reverse();
  document.getElementById('savings').innerHTML = savings.length
    ? table(['saved_from','saved_plan','saved_replay','saved_actual','saved_impact','saved_rest','saved_soc'],
      savings.map(d => [reportTime(d.issue_utc), ...['planned','hindsight','actual','forecast_delta','execution_delta','soc_change_pct']
        .map(k => displayNumber(d.savings[k],2))])) : note(t('saved_empty'));
}

// Hourly samples are indexed by UTC instant. Labels can repeat on a clock change.
function surplusWindow(hours) {
  let best = null, run = null;
  for (const h of hours) {
    const pv = h.forecast?.p50, load = h.load_forecast_kw, start = Date.parse(h.start_utc);
    if (h.past || h.current || h.outage || !Number.isFinite(start) ||
        !Number.isFinite(pv) || !Number.isFinite(load) || pv <= load) {
      run = null;
      continue;
    }
    if (run?.end !== start) run = {start, end:start, energy:0};
    run.end += 3600000;
    run.energy += pv-load;
    if (!best || run.energy > best.energy) best = {...run};
  }
  return best;
}

const copyFor = (ru,en) => LANG === 'ru' ? ru : en;
const clockAt = ms => localTime(new Date(ms).toISOString());
const figure = (label,value,color='var(--text)') =>
  '<div><small>'+esc(label)+'</small><b style="color:'+color+'">'+esc(value)+'</b></div>';
const chartFade = color => new echarts.graphic.LinearGradient(0,0,0,1,
  [{offset:0,color:color+'66'},{offset:1,color:color+'04'}]);

let displayedDay;
function updateCurrentReadings(day,power) {
  const h = day.hours.find(x=>x.current);
  if (!h || !power) return false;
  let changed = false;
  for (const [port,key] of [['solar','live_kw'],['home','load_actual_kw'],['grid','grid_actual_kw'],['soc','soc_pct']]) {
    if (!(port in power)) continue;
    const value = power[port];
    if (value !== h[key]) { h[key]=value; changed=true; }
  }
  return changed;
}

function renderSunStory(day) {
  const hours = day.hours, past = chartDay < 0;
  const estimate = !past && PanelState.todaySun(day);
  const sum = key => hours.length && hours.every(h=>Number.isFinite(h[key]))
    ? hours.reduce((a,h)=>a+h[key],0) : null;
  const pv = past ? sum('actual_kw') : estimate?.pvKwh ?? day.forecast_kwh;
  const load = past ? sum('load_actual_kw') : estimate?.loadKwh ?? sum('load_forecast_kw');
  const unit = t('unit_kwh'), v = displayNumber;
  const net = pv != null && load != null ? pv-load : null;
  const gap = net == null || Math.abs(net)<.05 ? copyFor('Баланс','Balance') : net > 0 ? copyFor('Избыток','Surplus') : copyFor('Дефицит','Deficit');
  const range = estimate && estimate.pvHighKwh > estimate.pvLowKwh
    ? copyFor('Диапазон','Range')+' · '+v(estimate.pvLowKwh)+'–'+v(estimate.pvHighKwh)+' '+unit : '';
  document.getElementById('sun-summary').innerHTML =
    '<div><h4>'+t(past?'ser_actual':'ser_forecast')+'</h4><strong>'+v(pv)+' <span>'+unit+'</span></strong><small>'+range+'</small></div>'
    +'<div class="figures">'+figure(copyFor('Дом','Home')+' · '+unit,v(load),'#73ceff')
    +figure(gap+' · '+unit,v(net == null ? null : Math.abs(net)))
    +figure(copyFor('Солнце / дом','Solar / home'),pv != null && load > 0 ? v(pv/load*100,0)+'%' : '—')+'</div>';

  const now = hours.findIndex(h=>h.current);
  const curve = (name,color,points,dashed) => ({
    name:t(name),type:'line',smooth:.3,showSymbol:false,data:points,itemStyle:{color},
    lineStyle:{color,width:2.5,type:dashed?'dashed':'solid'},areaStyle:{color:chartFade(color)},
  });
  // Today's log already selects the last run available at each hour's start.
  const forecasts = hours.map(h=>past ? h.day_forecast : h.forecast);
  const predicted = forecasts.map(f=>f?.p50 ?? null);
  const band = (upper)=>({
    type:'line',silent:true,stack:'uncertainty',symbol:'none',smooth:.3,tooltip:{show:false},
    lineStyle:{opacity:0},areaStyle:{color:'#ffca64',opacity:upper ? .12 : 0},
    data:forecasts.map(f=>f?.p10==null || f.p90==null ? null : upper ? f.p90-f.p10 : f.p10),
  });
  const actual = hours.map(h=>h.current ? h.live_kw ?? null : h.past ? h.actual_kw : null);
  const forecast = curve('ser_forecast','#ffca64',predicted,true);
  const observed = curve('ser_actual','#52d9aa',actual,false);
  if (now >= 0 && actual[now] != null) {
    observed.markPoint = {symbol:'circle',symbolSize:8,label:{show:false},data:[{coord:[now,actual[now]]}]};
  }
  if (now >= 0) forecast.markLine = {silent:true,symbol:'none',lineStyle:{color:EC.ink,type:'dotted'},
    label:{show:false},data:[{xAxis:now}]};
  // Each category and its weather cell share the same width, including 23/25-hour days.
  const scale = document.getElementById('hour-scale');
  const scroll = document.getElementById('hour-scroll');
  const left = 34;
  scale.style.setProperty('--plot-left',left+'px');
  scale.style.setProperty('--hours',hours.length);
  const chart = chartOf('sun-curve');
  if (scale.clientWidth && chart.getWidth() !== scale.clientWidth) chart.resize();
  chart.setOption({
    animation:false,grid:{top:26,left,right:0,bottom:4},
    tooltip:{...TOOLTIP,trigger:'axis',valueFormatter:x=>v(x,2)+' '+t('unit_kw'),
      // ECharts confines the tooltip to the full canvas, including off-screen hours.
      position:([x,y],params,dom,rect,{contentSize:[w,h],viewSize:[,height]})=>{
        const min = scroll.scrollLeft + left, max = scroll.scrollLeft + scroll.clientWidth - w;
        const pos = x + 12 <= max ? x + 12 : x - w - 12;
        return [Math.max(min,Math.min(pos,max)),y < height/2 ? height-h-4 : 4];
      }},
    xAxis:{...axisX(hours.map(h=>h.label+':00')),axisLabel:{show:false},
      axisTick:{show:true,alignWithLabel:true,interval:0,length:4,lineStyle:{color:EC.ink}}},
    yAxis:{...axisY(0,undefined,''),axisLabel:{show:false}},
    series:[band(false),band(true),forecast,observed],
  },true);

  drawHourAxis(chart);
  const win = past ? null : surplusWindow(hours);
  const strip = document.getElementById('hour-track');
  const block = document.getElementById('sun-window');
  block.innerHTML = (win ? '<b>'+clockAt(win.start)+'–'+clockAt(win.end)+'</b>'
    +'<span>'+copyFor('Сверх нагрузки дома','Above home demand')+' ≈ '+v(win.energy)+' '+unit+'</span>' : '')
    +'<span class="sun-key">'+copyFor('Прогноз','Forecast')+'</span>'
    +(actual.some(Number.isFinite) ? '<span class="sun-key measured">'+copyFor('Факт','Actual')+'</span>' : '')
    +'<small><span style="color:#ffca64">'+copyFor('Солнце','Solar')+'</span> · <span style="color:#73ceff">'+copyFor('Дом','Home')+'</span> · '+t('unit_kw')+'</small>';
  const values = hours.map((h,i)=>h.current ? [h.live_kw,h.load_actual_kw] :
    h.past ? [actual[i],h.load_actual_kw] : [predicted[i],h.load_forecast_kw]);
  const max = Math.max(.01,...values.flat().filter(Number.isFinite));
  const weatherAt = h=>h.weather ?? (h.current && Date.parse(h.start_utc) === Date.parse(lastReport?.issue_utc)
    ? lastReport?.weather_hour : null);
  const withWeather = hours.some(h=>weatherAt(h)?.temperature_c != null || weatherAt(h)?.cloud_cover_pct != null);
  strip.innerHTML = hours.map((h,i)=>{
    const [a,b] = values[i], w = weatherAt(h);
    const bars = [a,b].map(x=>'<i style="height:'+Math.round(44*(x || 0)/max)+'px"></i>').join('');
    const weather = withWeather ? '<div class="weather">'+(w?.temperature_c == null?'':v(w.temperature_c,0)+'°')
      +'<small>'+(w?.cloud_cover_pct == null?'':'☁ '+v(w.cloud_cover_pct,0)+'%')+'</small></div>' : '';
    return '<div class="'+(h.current?'present':'')+'"><small>'+esc(h.label)+':00</small>'+weather
      +'<div class="bars">'+bars+'</div><b>'+v(a)+'</b><span style="color:#73ceff">'+v(b)+'</span></div>';
  }).join('');
  if (scroll.dataset.day !== day.date_iso) {
    scroll.dataset.day = day.date_iso;
    scroll.dataset.start = Math.max(0,now-1);
  }
  positionHours();
}

// Keep the power scale visible while the timeline moves underneath it.
function drawHourAxis(chart) {
  if (!chart.getHeight()) return;
  const axis = chart.getModel().getComponent('yAxis').axis;
  const label = (y,text)=>'<span style="top:'+y+'px">'+esc(text)+'</span>';
  document.getElementById('hour-axis').innerHTML = '<div style="height:'+chart.getHeight()+'px">'
    +label(10,t('unit_kw'))+axis.scale.getTicks().map(tick=>
      label(chart.convertToPixel({yAxisIndex:0},tick.value),displayNumber(tick.value,3))).join('')+'</div>';
}

function positionHours() {
  const scroll = document.getElementById('hour-scroll');
  if (scroll.clientWidth && scroll.dataset.start != null) {
    const cell = document.querySelector('#hour-track > div');
    const start = Number(scroll.dataset.start);
    scroll.scrollLeft = start && cell ? cell.offsetLeft + start*cell.getBoundingClientRect().width : 0;
    delete scroll.dataset.start;
  }
}

function batteryRuns(soc) {
  const runs = [];
  for (let i=1;i<soc.length;i++) {
    const delta = soc[i]-soc[i-1];
    const kind = Math.abs(delta)<.0001 ? 0 : Math.sign(delta);
    const prev = runs.at(-1);
    if (prev && prev.kind === kind) prev.end = i;
    else runs.push({start:i-1,end:i,kind});
  }
  return runs;
}

let planSpan = 24;
function renderStrategy(report, headline, why, initialPct) {
  const opt = report.advisory.optimizer;
  const el = document.getElementById('strategy');
  const start = Date.parse(report.issue_utc);
  el.hidden = !opt?.soc_opt?.length || !Number.isFinite(start) || initialPct == null;
  if (el.hidden) return;
  const byId = id=>document.getElementById(id);
  const range = byId('plan-range');
  range.hidden = opt.soc_opt.length < 48;
  const n = Math.min(range.hidden ? 24 : planSpan,opt.soc_opt.length);
  for (const button of range.children) {
    const span = Number(button.dataset.span);
    button.textContent = span+' '+t('hours_unit');
    button.setAttribute('aria-pressed',String(span===n));
    button.onclick = ()=>{ planSpan=span; renderStrategy(report,headline,why,initialPct); };
  }
  byId('strategy-title').textContent = opt.floor_relaxed ? t('zones_note_fallback') : headline;
  byId('strategy-why').textContent = (opt.floor_relaxed ? t('opt_floor_relaxed') : why)
    +' · '+reportTime(report.issue_utc);
  // SOC_opt records the END of each interval. The initial reading is time zero.
  const soc = [initialPct/100,...opt.soc_opt.slice(0,n)];
  const at = i=>start+i*3600000;
  const time = i=>clockAt(at(i));
  const pctAt = i=>displayNumber(soc[i]*100,0)+'%';
  const low = soc.indexOf(Math.min(...soc)), high = soc.indexOf(Math.max(...soc));
  byId('strategy-values').innerHTML = figure(copyFor('В начале','Start'),pctAt(0))
    +figure(copyFor('Мин.','Min')+' · '+time(low),pctAt(low),'#ffca64')
    +figure(copyFor('Макс.','Max')+' · '+time(high),pctAt(high),'#6dddb1')
    +figure('+'+n+' '+t('hours_unit'),pctAt(n));
  const floor = soc.map((_,i)=>report.advisory.floor_profile?.[Math.max(0,i-1)]?.floor_soc);
  const labels = soc.map((_,i)=>reportTime(new Date(at(i)).toISOString()));
  chartOf('strategy-chart').setOption({
    animation:false,grid:{left:40,right:24,top:16,bottom:28},
    tooltip:{...TOOLTIP,trigger:'axis',valueFormatter:x=>x==null?'—':displayNumber(x)+'%'},
    xAxis:{...axisX(labels),boundaryGap:false,axisLabel:{color:EC.ink,interval:n===48?11:5,
      hideOverlap:true,formatter:(_,i)=>time(i)}},
    yAxis:{...axisY(0,100,''),interval:25,axisLabel:{color:EC.ink,formatter:'{value}%'}},
    series:[{type:'line',name:t('ser_charge_plan'),showSymbol:false,data:soc.map(x=>x*100),
      itemStyle:{color:'#62deb0'},lineStyle:{width:3},areaStyle:{color:chartFade('#42bd8a')},
      markPoint:{symbol:'circle',symbolSize:8,label:{show:false},data:[{type:'min'},{type:'max'}]}},
      {type:'line',name:t('ser_floor'),step:'start',showSymbol:false,data:floor.map(f=>f==null?null:f*100),
       itemStyle:{color:'#ffca64'},lineStyle:{type:'dashed'},areaStyle:{opacity:.06}}],
  },true);
  byId('strategy-key').innerHTML = '<span style="color:#62deb0">━ '+t('ser_charge_plan')+'</span>'
    +(floor.some(Number.isFinite)?'<span style="color:#ffca64">┄ '+copyFor('Порог заряда','Charge floor')+'</span>':'');
  const timeline = byId('schedule');
  const lines = batteryRuns(soc).map(({start:i,end:j,kind},idx,runs)=>{
    const action = kind>0 ? copyFor('Заряд','Charging') : kind<0 ? copyFor('Разряд','Discharging') : copyFor('Ожидание','Idle');
    const date = !idx || siteDate(at(i))!==siteDate(at(runs[idx-1].start)) ? siteDate(at(i)) : '';
    return (date ? '<small>'+date+'</small>' : '')+'<div class="schedule-line"><time>'+time(i)+'–'+time(j)+'</time><b style="color:'
      +(kind>0?'#62deb0':kind<0?'#80caff':'var(--muted)')+'">'+action+'</b><span>'+pctAt(i)
      +(kind?' → '+pctAt(j):'')+'</span></div>';
  });
  const open = timeline.querySelector('details')?.open;
  timeline.innerHTML = '<h4>'+copyFor('Этапы плана','Battery schedule')+' · '+n+' '+t('hours_unit')+'</h4>'+lines.slice(0,4).join('')
    +(lines.length>4?'<details '+(open?'open':'')+'><summary>'+copyFor('Ещё','More')+' ('+(lines.length-4)+')</summary>'+lines.slice(4).join('')+'</details>':'');
  const cost = byId('plan-cost');
  const amounts = [opt.cost_baseline_day1,opt.cost_plan_day1,opt.savings_day1];
  cost.hidden = !opt.tariff_enabled || !amounts.every(Number.isFinite);
  if (!cost.hidden) {
    const titles = [copyFor('Без батареи','Without battery'),copyFor('По плану','Planned'),amounts[2]>=0 ? copyFor('Экономия','Saving') : copyFor('Разница','Difference')];
    cost.innerHTML = '<h4>'+copyFor('Прогноз затрат · 24 ч','Estimated cost · 24 h')+'</h4>'
      +amounts.map((a,i)=>'<p>'+titles[i]+'<b>'+displayNumber(a,2)+'</b></p>').join('')
      +'<small>'+copyFor('В единицах тарифа. Сравнение с работой без батареи.','Tariff units. Compared with running without a battery.')+'</small>';
  }
}

function renderZoneTrack(zones) {
  const track = document.getElementById('zone-track'), detail = document.getElementById('zone-detail');
  const clock = clockAt(Date.now());
  const current = zones.map(z=>z.from && z.from<=clock).lastIndexOf(true);
  const active = current<0 ? zones.length-1 : current;
  const rows = document.getElementById('zones').rows;
  const focused = track.contains(document.activeElement);
  const select = i=>{
    for (const button of track.children) button.setAttribute('aria-pressed',String(button===track.children[i]));
    const cells = Array.from(rows[i].cells);
    detail.textContent = (i===active ? copyFor('Сейчас','Now')+' · ' : '')+cells[0].textContent+' · '+cells.slice(2).filter(c=>c.textContent)
      .map(c=>c.dataset.label+' — '+c.textContent).join(' · ');
  };
  track.replaceChildren(...zones.map((z,i)=>{
    const button = document.createElement('button');
    button.type='button';
    button.innerHTML=esc(z.from)+'<b>'+(z.target==null?'—':esc(z.target)+'%')+'</b>';
    if (i===active) button.setAttribute('aria-current','time');
    button.onclick=()=>{track.dataset.selected=i; select(i);};
    return button;
  }));
  const index = Number(track.dataset.selected);
  if (!zones.length) { detail.textContent=''; return; }
  const selected = zones[index] ? index : active;
  select(selected);
  if (focused) track.children[selected].focus({preventScroll:true});
}

function labelTableCells(table) {
  const titles = [...table.tHead.rows[0].cells].map(cell=>cell.textContent);
  for (const cell of table.querySelectorAll('td')) cell.dataset.label = titles[cell.cellIndex];
}

function renderPvSources(data) {
  const root = document.getElementById('pv-sources');
  root.hidden = !data;
  if (!data) return;
  const text = copyFor;
  const labels = {auto:'Open-Meteo Auto',model:'Solar Reserve',ecmwf:'ECMWF',icon:'ICON',gfs:'GFS',
    solcast:'Solcast',physical:text('По излучению','Irradiance estimate')};
  const levels = {high:text('Высокое','High'),medium:text('Среднее','Moderate'),
    low:text('Низкое','Low'),unknown:text('Мало данных','Insufficient data')};
  const values = Object.entries(data.sources).filter(([k,v])=>labels[k] && Number.isFinite(v));
  const max = Math.max(0.1,...values.map(([,v])=>v));
  const color = {low:'#ffa87e',medium:'#ffd267',high:'#41dbb5',unknown:'#a5b2c4'}[data.agreement];
  const hint = data.stale ? text('Погода из кэша.','Cached weather.') :
    data.agreement==='low' ? text('Источники расходятся. Возможна большая ошибка.','Sources disagree. Expect greater uncertainty.') :
    text('Согласие источников не гарантирует точность.','Agreement does not guarantee accuracy.');
  const unit = text(' кВт·ч',' kWh');
  const experiment = Number.isFinite(data.mix) && Number.isFinite(data.adaptive)
    ? '<div class="sub">'+text('Смесь ','Blend ')+displayNumber(data.mix,2)+unit+
      text(' · с коррекцией ',' · corrected ')+displayNumber(data.adaptive,2)+unit+'</div>' : '';
  const weight = data.solcast_weight == null ? '' : text(' · Доля Solcast в базовом прогнозе ',' · Base Solcast share ')+
    displayNumber(100*data.solcast_weight,0)+'%';
  const models = {base:data.weather_model ? text('погодная модель','weather model') : text('базовая модель','base model'),
    mppt:text('по MPPT','per MPPT'),mix:text('смесь','blend'),adaptive:text('смесь с коррекцией','corrected blend')};
  const decision = (hours,pick) => '<div class="sub">'+hours+text(' ч · ',' h · ')+models[pick.model]+
    text(' · проверено часов ',' · hours checked ')+displayNumber(pick.hours,0)+'</div>';
  const mpptLine = !Object.hasOwn(data,'mppt') ? '' : '<div class="sub">'+
    (data.mppt == null ? text('MPPT · прогноз пока недоступен','MPPT · forecast unavailable') :
      text('Сумма MPPT · ','MPPT sum · ')+displayNumber(data.mppt,2)+unit+
      text(' · часов для сравнения (1–4 / 5–24 ч) · ',' · matched hours (1–4 / 5–24 h) · ')+
      displayNumber(data.selection.near.mppt_hours,0)+' / '+displayNumber(data.selection.ahead.mppt_hours,0))+'</div>';
  const band = (hours,key) => {
    const v = data.v3[key];
    const inputs = {mppt:'MPPT',weather:text('Погода','Weather'),solcast:'Solcast'};
    const mix = v.hybrid;
    const score = mix || v;
    const active = score.active;
    const state = active ? text('В плане','In use')+' · '+active+'/'+(key==='near'?4:20)+text(' ч',' h') :
      v.cold ? text('В плане P50 + ECMWF','Using P50 + ECMWF')+' · '+v.cold+'/20'+text(' ч',' h') :
      v.active ? text('В плане V3','Using V3') :
      (v.hours < 100 || v.days < 21 ? text('Сбор данных','Learning') : text('Резервная модель','Fallback'));
    const detail = mix && active ? 'V3 '+displayNumber(100*(1-mix.weight),0)+'% · ECMWF '+
      displayNumber(100*mix.weight,0)+'%' : mix && v.active ? text('Нет прогноза ECMWF','ECMWF unavailable') :
      v.active ? ['P50',text('излучение','irradiance'),...v.inputs.map(k=>inputs[k])].join(' + ') :
      v.days+text(' из 21 дн. · ',' of 21 days · ')+v.hours+text(' из 100 ч',' of 100 h');
    const unitW = text(' Вт',' W');
    const error = score.compared ?
      '<b>'+(mix?'V3 + ECMWF':'V3')+' · '+score.used+unitW+'</b> / '+
      (mix?'V3 · '+mix.v3:text('Прежняя · ','Previous · ')+v.previous)+unitW+
      '<div class="sub">'+text('Средняя абсолютная ошибка за ','Mean absolute error over ')+
      score.compared+text(' общих дневных часов',' matched daylight hours')+'</div>' :
      '<div class="sub">'+text('Ждём замеров для сравнения','Awaiting actuals for comparison')+'</div>';
    return '<div><b>'+hours+text(' ч · ',' h · ')+state+'</b><div class="sub">'+detail+'</div>'+error+'</div>';
  };
  const auto = data.v3 ? '<h4>Ensemble V3'+(data.v3.near.hybrid?' + ECMWF':'')+
    '</h4><div class="v3-bands">'+band('1–4','near')+band('5–24','ahead')+'</div>' :
    data.selection ? decision('1–4',data.selection.near)+decision('5–24',data.selection.ahead) : '';
  const upper = data.upper;
  const coverage = upper && upper.hours ? '<div class="sub">'+text('Выше P90 · ','Above P90 · ')+
    displayNumber(upper.exceeded,0)+text(' из ',' of ')+displayNumber(upper.hours,0)+
    text(' ч · прогноз на 5–24 ч',' h · 5–24 h ahead')+
    (upper.active ? text(' · поправка до +',' · adjustment up to +')+
      displayNumber(upper.shift_kw,2)+text(' кВт',' kW') : '')+'</div>' : '';
  root.innerHTML = '<div class="source-head"><h3>'+text('Прогнозы на ближайшие 24 часа','Next 24 hours')+
    '</h3><b style="color:'+color+'">'+text('Согласие · ','Agreement · ')+levels[data.agreement]+'</b></div>'+
    '<div class="sub">'+text('По плану · ','Plan · ')+displayNumber(data.plan,2)+unit+weight+'</div>'+
    '<div class="source-bars">'+values.map(([key,v])=>'<div>'+labels[key]+'<b>'+displayNumber(v,2)+
    text(' кВт·ч',' kWh')+'</b><i style="--fill:'+100*v/max+'%;--bar:'+
    (key==='physical'?'#a695fc':key==='solcast'?'#53c9fa':'#ffcb58')+'"></i></div>').join('')+
    '</div>'+dailyPvAccuracy(data.daily)+coverage+auto+experiment+mpptLine+'<div class="sub">'+hint+'</div>';
}

function dailyPvAccuracy(d) {
  if (!d || !d.window) return '';
  const t = copyFor;
  const unit = t(' кВт·ч',' kWh');
  const num = v => displayNumber(v,2);
  const bias = d.bias_pct;
  const title = Number.isFinite(bias) ?
    (bias<0 ? t('Занижение ','Underforecast ') : bias>0 ? t('Завышение +','Overforecast +') :
      t('Отклонение ','Bias '))+displayNumber(bias,1)+'%' : t('Недостаточно данных','Not enough data');
  const count = displayNumber(d.days,0)+t(' из ',' of ')+displayNumber(d.window,0);
  const error = Number.isFinite(d.mae_kwh) ?
    '<br>'+t('Средняя абсолютная ошибка за день ','Daily mean absolute error ')+num(d.mae_kwh)+unit : '';
  const limited = d.limited_days ? '<div><b>'+t('Возможное ограничение · ','Possible curtailment · ')+
    displayNumber(d.limited_days,0)+t(' дн.',' days')+'</b><div class="sub">'+
    t('За часы ограничения прогноз занижен минимум на ','Underforecast during affected hours at least ')+
    num(d.limited_min_kwh)+unit+'<br>'+t('За эти дни в целом минимум ','Across affected daily totals at least ')+
    num(d.limited_day_min_kwh)+unit+'</div></div>' : '';
  const trial = d.shadow_days ? '<div><b>'+t('Проверка поправки · не влияет на план','Trial only · no effect on plan')+
    '</b><div class="sub">'+t('Средняя абсолютная ошибка за одинаковые дни · ','Mean absolute error on matched days · ')+
    displayNumber(d.shadow_days,0)+'<br>'+num(d.paired_mae_kwh)+' → '+num(d.shadow_mae_kwh)+unit+'</div></div>' : '';
  return '<h4>'+t('Прогноз до восхода','Pre-sunrise forecast')+'</h4><div class="v3-bands"><div><b>'+
    title+'</b><div class="sub">'+t('Полных дней без ограничений · ','Complete unrestricted days · ')+
    count+error+'</div></div>'+limited+trial+'</div>';
}

// Solar coordinates keep a recurring shadow in the same cell across seasons.
let shadeData, shadeUntil = 0, shadeRequest = 0;
async function loadShadeMap() {
  if (shadeData && Date.now() < shadeUntil) return renderShadeMap(shadeData);
  const request = ++shadeRequest;
  const root = document.getElementById('shade-map');
  root.hidden = false;
  root.textContent = copyFor('Сравниваем историю MPPT…','Comparing MPPT history…');
  try {
    const data = await fetch('api/shading').then(r=>r.json());
    if (request !== shadeRequest) return;
    shadeData = data;
    shadeUntil = Date.now() + (data.status === 'ok' ? 3600000 : 60000);
    renderShadeMap(data);
  } catch {
    if (request === shadeRequest) renderShadeMap({status:'error'});
  }
}

function renderShadeMap(data) {
  const root = document.getElementById('shade-map');
  const tr = copyFor;
  root.innerHTML = '<h3>'+tr('Карта затенения','Shading map')+'</h3>';
  if (data.status !== 'ok') {
    const note = document.createElement('p');
    note.className = 'muted';
    note.textContent = ({
      setup:tr('В настройках укажите датчики мощности MPPT хотя бы для двух массивов.','Assign MPPT power sensors to at least two arrays in Settings.'),
      empty:tr('Нет совместной истории MPPT и станции. Проверьте почасовую статистику датчиков.','No matching MPPT and site history. Check hourly sensor statistics.'),
      unit:tr('Нужен датчик мощности в Вт или кВт · ','Power sensor in W or kW required · ')+data.sensor
    })[data.status] || tr('Не удалось загрузить статистику MPPT.','Could not load MPPT statistics.');
    root.append(note);
    return;
  }
  const period = root.dataset.period || data.current_season || 'year';
  const arrays = PanelState.shadePeriod(data.arrays,period);
  const periods = [
    ['12',tr('Декабрь – февраль','December – February')],
    ['3',tr('Март – май','March – May')],
    ['6',tr('Июнь – август','June – August')],
    ['9',tr('Сентябрь – ноябрь','September – November')],
    ['year',tr('Все 365 дней','All 365 days')]
  ];
  const ranked = a=>a.cells.filter(c=>c.suspect).sort((a,b)=>b.days-a.days);
  root.innerHTML += '<p class="muted">'+tr('За последние 365 дней · сравнение мощности массивов с учётом ориентации. Одновременную тень на всех массивах карта может пропустить.',
    'Last 365 days · power compared across arrays accounting for orientation. Shared shade may go undetected.')+'</p>'+
    '<label class="shade-period">'+tr('Период','Period')+'<select>'+periods.map(([id,name])=>
      '<option value="'+id+'"'+(period===id?' selected':'')+'>'+name+(data.current_season===id?tr(' · сейчас',' · current'):'')+'</option>').join('')+'</select></label>'+
    '<div class="shade-tabs">'+arrays.map(a=>'<button type="button" class="secondary">'+esc(a.name)+' · '+(a.cells.some(c=>c.days>=data.min_days)?ranked(a).length:'—')+'</button>').join('')+'</div>'+
    '<p class="shade-info"></p><div class="shade-activity muted"></div><div class="shade-hours" aria-live="polite"></div><div class="shade-scroll"><div class="shade-grid"></div></div>'+
    '<div class="shade-key">'+tr('↑ Высота · Азимут →','↑ Elevation · Azimuth →')+
    '<span style="color:#54ddbd">● '+tr('Нет устойчивой просадки','No persistent deficit')+'</span>'+
    '<span style="color:#ffbd59">● '+tr('Возможная тень','Possible shade')+'</span>'+
    '<span>● '+tr('Мало данных','Sparse data')+'</span></div>'+
    '<div class="shade-detail" aria-live="polite"></div><p class="muted">'+
    tr('Для оценки нужно хотя бы '+data.min_days+' дней. Выделяем секторы, где мощность ниже ожидаемой по другим MPPT на '+data.threshold+'% и более хотя бы в '+data.repeat+'% дней. Возможны также неисправность или загрязнение.',
       'Flagged when output trails peers by at least '+data.threshold+'% on '+data.repeat+'% of days or more, with at least '+data.min_days+' days. Faults or dirt can also cause this.')+
    (data.unlinked ? tr(' Без датчика · ',' Unlinked · ')+data.unlinked : '')+'</p>';
  root.querySelector('.shade-period select').onchange = e=>{
    root.dataset.period = e.target.value;
    renderShadeMap(data);
    root.querySelector('.shade-period select').focus({preventScroll:true});
  };
  const tabs = [...root.querySelectorAll('.shade-tabs button')];
  const grid = root.querySelector('.shade-grid'), detail = root.querySelector('.shade-detail');
  function show(index) {
    const a = arrays[index], suspects = ranked(a);
    tabs.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    root.dataset.activeArray = a.sensor || a.name;
    const tab = tabs[index];
    tab.parentElement.scrollLeft = tab.offsetLeft+(tab.offsetWidth-tab.parentElement.clientWidth)/2;
    const eligible = a.cells.filter(c=>c.days>=data.min_days).length;
    const activity = a.activity, notes = [];
    if (activity && !activity.first) {
      notes.push(activity.leading_days ?
        tr('Выработка не подтверждена. Проверьте подключение MPPT и датчик.','No confirmed production. Check the MPPT connection and sensor.') :
        tr('Нет данных для подтверждения выработки.','Insufficient data to confirm production.'));
    } else if (activity?.leading_days) {
      notes.push(tr('Выработка видна с ','Production recorded from ')+activity.first+
        tr('. Исключено ранних дней без выработки · ','. Earlier days without production excluded · ')+activity.leading_days);
    }
    for (const gap of activity?.silent || []) {
      notes.push(tr('Нет выработки · ','No production · ')+gap.first+' — '+gap.last+' ('+gap.days+
        tr(' дн.). Период исключён. Проверьте MPPT и датчик.',' days). Period excluded. Check the MPPT and sensor.'));
    }
    root.querySelector('.shade-activity').textContent = notes.join('\n');
    root.querySelector('.shade-hours').textContent = !suspects.length ? '' : period==='year' ?
      tr('Выберите сезон, чтобы увидеть часы возможной тени.','Choose a season to see possible shading hours.') :
      tr('Возможная тень по истории · ','Historical shade indications · ')+PanelState.shadeHours(suspects)+tr(' по местному времени станции',' site local time');
    root.querySelector('.shade-info').textContent = !a.sensor ? tr('Назначьте датчик MPPT в настройках массива.','Assign an MPPT sensor in array settings.') : a.sensor+' · '+a.days+tr(' дн. · ',' days · ')+a.hours+tr(' ч · ',' h · ')+
      (eligible ? tr('Секторов с просадкой · ','Flagged sectors · ')+suspects.length+tr(' из ',' of ')+eligible :
        tr('Недостаточно наблюдений','Insufficient observations'));
    grid.replaceChildren();
    detail.textContent = '';
    if (!a.cells.length) return;
    const az = a.cells.map(c=>c.az), lo = Math.min(...az), hi = Math.max(...az);
    grid.style.gridTemplateColumns = '36px repeat('+((hi-lo)/15+1)+',minmax(35px,1fr))';
    const label = value=>{ const el=document.createElement('span'); el.textContent=value; grid.append(el); };
    const selected = suspects[0] || a.cells.reduce((p,q)=>p.days>=q.days?p:q);
    let first;
    for (let y=Math.max(...a.cells.map(c=>c.el)); y>=10; y-=10) {
      label(y+'°');
      grid.lastElementChild.className='elevation';
      for (let x=lo; x<=hi; x+=15) {
        const c=a.cells.find(v=>v.az===x && v.el===y);
        if (!c) { label(''); continue; }
        const button=document.createElement('button');
        button.type='button';
        button.className=c.suspect?'risk':c.days>=data.min_days?'normal':'';
        button.textContent=c.suspect?'−'+c.deficit+'%':c.days>=data.min_days?'·':'';
        const text=tr('Азимут ','Azimuth ')+x+'–'+(x+15)+'° · '+tr('высота ','elevation ')+y+'–'+(y+10)+'° · '+
          (c.hits ? PanelState.shadeHours([c]) : '~'+String(c.hour).padStart(2,'0')+':00')+' · '+
          tr('медианное отставание ','median deficit ')+c.deficit+'% · '+tr('просадка в ','deficit on ')+c.hits+tr(' из ',' of ')+c.days+tr(' дн.',' days')+' · '+c.first+' — '+c.last;
        button.setAttribute('aria-label',text);
        button.onclick=()=>{
          grid.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
          button.setAttribute('aria-pressed','true');
          detail.textContent=text;
        };
        grid.append(button);
        if (c===selected) first=button;
      }
    }
    label('');
    for(let x=lo;x<=hi;x+=15) label(x+'°');
    first.click();
    grid.parentElement.scrollLeft=first.offsetLeft-grid.parentElement.clientWidth/2;
  }
  tabs.forEach((b,i)=>b.onclick=()=>show(i));
  show(Math.max(0,arrays.findIndex(a=>(a.sensor || a.name)===root.dataset.activeArray)));
}

// Array yield lives in History. Keep this fetch independent of the plan refresh.
let yieldData = null, yieldRange = 'today', yieldRequest = 0, yieldLoading = false, yieldUntil = 0;
let yieldSpecific = false;
const yieldEl = name => document.getElementById('array-'+name);

function selectYieldRange(range) {
  if (!range) return;
  yieldRange = range;
  yieldData = null;
  yieldLoading = false;
  loadArrayEnergy();
}

yieldEl('ranges').addEventListener('click', event => selectYieldRange(event.target.dataset.range));
yieldEl('date').onchange = event => selectYieldRange(event.target.value || 'today');
for (const mode of ['specific','absolute']) yieldEl(mode).onclick = () => {
  yieldSpecific = mode === 'specific';
  renderArrayEnergy();
};

async function loadArrayEnergy() {
  if (yieldLoading) return;
  if (yieldData && Date.now() < yieldUntil) return;
  const request = ++yieldRequest;
  yieldLoading = true;
  const params = new URLSearchParams();
  if (['7','30'].includes(yieldRange)) params.set('days', yieldRange);
  else if (yieldRange !== 'today') params.set('date', yieldRange);
  for (const button of yieldEl('ranges').querySelectorAll('button'))
    button.setAttribute('aria-pressed',String(button.dataset.range === yieldRange));
  if (!yieldData) {
    yieldEl('results').hidden = true;
    yieldEl('status').textContent = copyFor('Считаем выработку по истории MPPT…','Reading MPPT history…');
  }
  try {
    const response = await fetch('api/array_energy?'+params);
    const data = await response.json();
    if (request !== yieldRequest) return;
    yieldData = data;
    yieldUntil = Date.now() + (data.status === 'ok' ? 180000 : 60000);
  } catch {
    if (request !== yieldRequest) return;
    yieldData = {status:'error'};
    yieldUntil = 0;
  } finally {
    if (request === yieldRequest) yieldLoading = false;
  }
  renderArrayEnergy();
}

function renderArrayEnergy() {
  const tr = copyFor, data = yieldData;
  if (!data) return;
  const status = yieldEl('status');
  yieldEl('results').hidden = data.status !== 'ok';
  if (data.status !== 'ok') {
    status.textContent = ({
      setup:tr('Укажите датчик мощности MPPT в настройках каждого массива.','Assign the MPPT power sensor in each array’s settings.'),
      timezone:tr('Для границ суток нужен часовой пояс станции.','Set the site time zone for calendar days.'),
      wiring:tr('Проверьте привязки инверторов и уникальность датчиков.','Check inverter assignments and use separate sensors.')
    })[data.status] || tr('Не удалось загрузить выработку. Повторите выбор даты.','Could not load yields. Select the date again.');
    return;
  }
  const {days,arrays} = data, single = days.length === 1, last = days.at(-1);
  const fmt = n => n == null ? '—' : n.toLocaleString(locale(), {minimumFractionDigits:2, maximumFractionDigits:2});
  const kwh = t('array_abs'), kwp = tr('кВтп','kWp');
  const date = d => d.slice(8)+'.'+d.slice(5,7);
  const limited = new Set(data.limited || []);
  const estimated = d => d.arrays.some(a=>a.estimated);
  const {rows,total,count,summary:totals} = PanelState.yieldComparison(arrays,days);
  const partial = days.filter(d=>d.partial).length;
  const notes = [single ? last.date : days[0].date+' — '+last.date];
  if (last.live) notes.push(tr('сегодня без коррекции до конца суток','today is provisional until midnight'));
  if (partial) notes.push(single ? tr('Неполные данные, доли скрыты','Missing data, shares hidden') :
    tr('Пропущено неполных дней — ','Incomplete days excluded — ')+partial);
  if (!single && count !== days.length) notes.push(tr('Общих полных дней для сравнения — ','Complete shared days compared — ')+count);
  if (days.some(d=>d.pv_change)) notes.push(tr('◆ изменение состава панелей','◆ PV configuration changed'));
  if (days.some(estimated)) notes.push(tr('≈ оценка по часовой статистике HA','≈ estimated from HA hourly statistics'));
  if (days.some(d=>limited.has(d.date))) notes.push(tr('† инвертор ограничивал выработку','† inverter limited production'));
  status.textContent = notes.join(' · ');
  yieldEl('date').max = data.today;
  if (document.activeElement !== yieldEl('date')) yieldEl('date').value = single ? last.date : '';
  const colors = arrays.map((a,i)=>[EC.actual,EC.forecast,EC.soc,'#bba0ef','#ff8275'][i] || 'hsl('+i*137%360+',65%,65%)');
  if (total != null) rows.push({...totals,name:tr('Всего','Total')});
  const header = cells => '<thead><tr>'+cells.map(v=>'<th>'+v+'</th>').join('')+'</tr></thead>';
  yieldEl('totals').innerHTML = '<table>'+header([tr('Массив','Array'),kwp,'MPPT · '+kwh,tr('Итог','Yield')+' · '+kwh,tr('Доля','Share'),t('array_spec')])+
    '<tbody>'+rows.map((r,i)=>{
      const a = single && last.arrays[i];
      const warning = !arrays[i] ? '' : r.inactive ? (arrays[i].retired ? tr('Снят с эксплуатации','Retired') :
        tr('Ещё не подключён','Not connected yet')) : !arrays[i].mppt ? tr('Нет датчика','No sensor') :
        a?.partial ? (a.raw == null ? tr('Нет данных','No data') : tr('Пропуск ','Missing ')+(a.missing_s<60?'&lt;1':Math.round(a.missing_s/60))+tr(' мин',' min')) : '';
      return '<tr><td>'+(colors[i]?'<span style="color:'+colors[i]+'">●</span> ':'')+esc(r.name)+
        (warning?'<div style="color:var(--warn)">'+warning+'</div>':'')+'</td><td>'+(r.kwp??'—')+'</td><td>'+fmt(r.raw)+
        '</td><td><strong>'+fmt(r.kwh)+'</strong></td><td>'+(total>0 && r.kwh!=null?fmt(100*r.kwh/total)+'%':'—')+
        '</td><td>'+fmt(r.specific)+'</td></tr>';
    }).join('')+'</tbody></table>';
  const checks = days.slice().reverse().flatMap(d=>d.meters.map(m=>({...m,date:d.date})));
  const labels = {
    matched:tr('Сверено','Matched'), mismatch:tr('Расхождение > 3%','Difference > 3%'),
    unwired:tr('Счётчик не задан','Meter not set'), invalid:tr('Проверьте счётчик','Check meter'),
    live:tr('Предварительно','Provisional'), partial:tr('Пропуски MPPT','Missing MPPT data'),
    estimated:tr('Оценка HA','HA estimate')
  };
  const signed = v => (v>0?'+':'')+fmt(v);
  const summary = Object.keys(labels).map(key=>{
    const count = checks.filter(m=>m.status===key).length;
    return count ? labels[key]+(checks.length>1?' × '+count:'') : '';
  }).filter(Boolean);
  const detail = yieldEl('check'), open = detail.querySelector('details')?.open ?? single;
  detail.innerHTML = '<details '+(open?'open':'')+'><summary>'+tr('Сверка','Meter check')+' · '+summary.join(' · ')+'</summary>'+
    '<div class="yield-scroll"><table>'+header([tr('День','Day'),tr('Инвертор','Inverter'),'MPPT',tr('Счётчик','Meter'),'Δ '+kwh,tr('Статус','Status')])+
    '<tbody>'+checks.map(m=>'<tr><td>'+date(m.date)+(limited.has(m.date)?' †':'')+'</td><td>'+esc(m.name)+'</td><td>'+
      fmt(m.status==='partial'?null:m.raw)+'</td><td>'+fmt(m.meter)+'</td><td>'+signed(m.status==='partial'?null:m.delta)+
      (m.meter>0 && m.status!=='partial' ? '<div class="muted">'+signed(100*m.delta/m.meter)+'%</div>' : '')+'</td><td style="color:'+
      (m.status==='matched'?'var(--good)':m.status==='live'?'var(--muted)':'var(--warn)')+'">'+labels[m.status]+'</td></tr>').join('')+
    '</tbody></table></div><p class="sub">'+tr('Δ = счётчик − сумма MPPT. Коррекция пропорциональна выработке каждого массива, только за полные сутки с расхождением до 3%.',
    'Δ = meter − MPPT sum. Only complete days within 3% are adjusted in proportion to each array’s yield.')+'</p></details>';
  for (const table of yieldEl('results').querySelectorAll('table')) labelTableCells(table);
  yieldEl('absolute').setAttribute('aria-pressed',String(!yieldSpecific));
  yieldEl('specific').setAttribute('aria-pressed',String(yieldSpecific));
  const axis = single ? last.labels : days.map(d=>(d.pv_change?'◆ ':'')+date(d.date)+(d.partial?' *':estimated(d)?' ≈':'')+(limited.has(d.date)?' †':''));
  const chart = chartOf('array-chart');
  chart.resize();
  chart.setOption({
    animation:false, color:colors, grid:{top:35,bottom:28,left:48,right:14},
    tooltip:{...TOOLTIP,trigger:'axis',renderMode:'richText',valueFormatter:v=>fmt(v)},
    legend:{type:'scroll',top:0,textStyle:{color:EC.text},pageTextStyle:{color:EC.text}},
    xAxis:{type:'category',data:axis,axisLabel:{color:EC.ink,hideOverlap:true}},
    yAxis:{type:'value',min:0,axisLabel:{color:EC.ink},splitLine:{lineStyle:{color:EC.grid}}},
    series:arrays.map((a,i)=>({
      name:a.name, type:single?'line':'bar',showSymbol:false,
      data:(single?last.arrays[i].hours:days.map(d=>d.partial?null:d.arrays[i].kwh))
        .map((v,j)=>v==null?null:yieldSpecific?v/((single?last:days[j]).arrays[i].kwp??a.kwp):v),
      markLine:i || single ? undefined : {symbol:'none',silent:true,label:{show:false},
        lineStyle:{type:'dashed',color:EC.forecast},data:days.flatMap((d,j)=>d.pv_change?[{xAxis:j}]:[])}
    }))
  },true);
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
