import './Learning.css';
import { TrainingCard, Schedule } from './Training';
import { backfillNow, retrainNow } from './runtime';

export function Learning() {
  return (
    <>
      <Schedule />
      <div id="learn-grid">
        <section class="card" id="learn-solar">
          <TrainingCard name="solar" />
        </section>
        <section class="card" id="learn-load">
          <TrainingCard name="load" />
        </section>
        <section class="card" id="learn-battery">
          <TrainingCard name="battery" />
        </section>
        <section class="card" id="learn-tuning">
          <TrainingCard name="tuning" />
        </section>
      </div>
      <div class="card full">
        <h3 data-i18n="maintenance_title">Обслуживание и диагностика</h3>
        <div id="status"></div>
        <div class="maintenance">
          <button
            id="backfill"
            class="secondary"
            onClick={() => {
              backfillNow();
            }}
            data-i18n="btn_backfill"
          >
            Загрузить историю
          </button>
          <button
            id="retrain"
            class="secondary"
            onClick={() => {
              retrainNow();
            }}
            data-i18n="btn_retrain"
          >
            Переобучить модели
          </button>
          <button
            id="diagnostics"
            class="secondary"
            onClick={() => {
              location.href = 'api/diagnostics';
            }}
            data-i18n="btn_diag"
            aria-describedby="diag-note"
          >
            Скачать данные для диагностики
          </button>
        </div>
        <div class="sub" id="diag-note" data-i18n="diag_note">
          Архив для разбора прогноза: замеры, прогнозы, отчёты, модели и настройки. В нём координаты установки
          — передавайте его лично, не в общий чат.
        </div>
      </div>
    </>
  );
}

export { Learning as Page };
export { renderLearning } from './learningCards';
