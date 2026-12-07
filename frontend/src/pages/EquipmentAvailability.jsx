import React, { useState } from 'react';
import { formatRate } from './equipmentData.js';
import './rental.css';

const HOURS_PER_DAY = 24;
const MILLISECONDS_PER_HOUR = 60 * 60 * 1000;
const hourOptions = Array.from({ length: HOURS_PER_DAY }, (_, hour) => String(hour).padStart(2, '0'));

function readPeriod(form) {
  const startDate = form.elements.namedItem('start_date');
  const endDate = form.elements.namedItem('end_date');
  const startHour = form.elements.namedItem('start_hour').value;
  const endHour = form.elements.namedItem('end_hour').value;

  if (!startDate.value || !endDate.value || !startHour || !endHour) return null;

  // Treat the inputs as Taiwan calendar times regardless of the browser's time zone.
  const hours = (endDate.valueAsNumber - startDate.valueAsNumber) / MILLISECONDS_PER_HOUR
    + Number(endHour) - Number(startHour);
  return {
    hours,
    start: `${startDate.value} ${startHour}:00`,
    end: `${endDate.value} ${endHour}:00`,
  };
}

function PeriodEndpoint({ name, label, invalid }) {
  return (
    <fieldset className="rental-period-endpoint" aria-describedby={invalid ? 'rental-period-error' : undefined}>
      <legend>租借{label}時間</legend>
      <div>
        <input type="date" name={`${name}_date`} aria-label={`${label}日期`} required />
        <select name={`${name}_hour`} aria-label={`${label}整點`} defaultValue="" required>
          <option value="" disabled>選擇整點</option>
          {hourOptions.map(hour => <option key={hour} value={hour}>{hour}:00</option>)}
        </select>
      </div>
    </fieldset>
  );
}

export default function EquipmentAvailability({ dailyRate }) {
  const [period, setPeriod] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const validPeriod = period && Number.isInteger(period.hours) && period.hours > 0;
  const estimatedPrice = validPeriod ? Math.round(dailyRate * period.hours / HOURS_PER_DAY) : null;

  function updatePeriod(event) {
    setPeriod(readPeriod(event.currentTarget));
    setConfirmed(false);
  }

  function confirmPeriod(event) {
    event.preventDefault();
    setConfirmed(Boolean(validPeriod));
  }

  return (
    <section className="rental-panel equipment-availability" aria-labelledby="equipment-availability-heading">
      <h2 id="equipment-availability-heading">庫存與可租時段</h2>
      <dl className="rental-stock">
        <div><dt>庫存件數</dt><dd>待串接</dd></div>
        <div><dt>時段可租狀態</dt><dd>待串接</dd></div>
      </dl>

      <form className="rental-period-form" onSubmit={confirmPeriod} onChange={updatePeriod}>
        <div className="rental-period-fields">
          <PeriodEndpoint name="start" label="開始" />
          <PeriodEndpoint name="end" label="結束" invalid={period && !validPeriod} />
        </div>
        {period && !validPeriod && (
          <p id="rental-period-error" className="rental-period-error" role="alert">
            租借結束時間至少要比開始時間晚 1 小時。
          </p>
        )}
        <div role="status">
          <dl className="rental-stock rental-estimate">
            <div><dt>總租借時數</dt><dd>{validPeriod ? `${formatRate.format(period.hours)} 小時` : '—'}</dd></div>
            <div><dt>租金試算</dt><dd>{validPeriod ? `NT$ ${formatRate.format(estimatedPrice)}` : '—'}</dd></div>
          </dl>
        </div>
        <p className="rental-estimate-note">台灣時間。試算金額為每日租金 × 總時數 ÷ 24，四捨五入至元。</p>
        <button className="primary" type="submit">確認時段</button>
        {confirmed && validPeriod && (
          <p className="rental-period-confirmation" role="status">
            已選時段：{period.start} 至 {period.end}。可租結果待庫存查詢接上後顯示。
          </p>
        )}
      </form>
    </section>
  );
}
