import React, { useEffect, useRef, useState } from 'react';
import { apiErrorMessage } from '../api/apiClient.js';
import { buildRentalItem, createBooking, estimateHourlyPrice, formatTaipeiTime, getAvailability } from '../api/rentalApi.js';
import { formatRate } from './equipmentData.js';
import { isStoreClosed, storeHourOptions, storeHours } from './storeHours.js';
import './rental.css';

// Prevent another submission after an ambiguous write even when navigating
// between equipment pages in this SPA. The backend remains authoritative.
let bookingInFlight = false;
let bookingNeedsReview = false;

function PeriodEndpoint({ name, label, invalid }) {
  return (
    <fieldset className="rental-period-endpoint" aria-describedby={invalid ? 'rental-period-error' : undefined}>
      <legend>租借{label}時間</legend>
      <div>
        <input type="date" name={`${name}_date`} aria-label={`${label}日期`} required />
        <select name={`${name}_hour`} aria-label={`${label}整點`} defaultValue="" required>
          <option value="" disabled>選擇整點</option>
          {storeHourOptions.map(hour => <option key={hour} value={hour}>{hour}:00</option>)}
        </select>
      </div>
    </fieldset>
  );
}

export default function EquipmentAvailability({ equipmentId, dailyRate }) {
  const [preview, setPreview] = useState(null);
  const [feedback, setFeedback] = useState(null);
  const [booking, setBooking] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [bookingError, setBookingError] = useState('');
  const currentQuery = useRef(null);
  const mounted = useRef(false);
  const submittingRef = useRef(false);
  const review = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      currentQuery.current?.abort();
      currentQuery.current = null;
    };
  }, []);

  function clearQuote() {
    currentQuery.current?.abort();
    currentQuery.current = null;
    setFeedback(null);
    setBookingError('');
    review.current = false;
  }

  function readItem(form) {
    const fields = new FormData(form);
    const startDate = fields.get('start_date');
    const endDate = fields.get('end_date');
    const startHour = fields.get('start_hour');
    const endHour = fields.get('end_hour');
    const quantity = fields.get('quantity');

    if (isStoreClosed(startDate) || isStoreClosed(endDate)) {
      throw new Error('週一公休，請另外選擇取件或歸還日期。');
    }
    if (!startDate || !endDate || !startHour || !endHour || !quantity) return null;
    if (!storeHourOptions.includes(startHour) || !storeHourOptions.includes(endHour)) {
      throw new Error(`請選擇門市營業時間內的整點。${storeHours}。`);
    }

    return buildRentalItem(equipmentId, `${startDate}T${startHour}:00`, `${endDate}T${endHour}:00`, quantity);
  }

  function updatePeriod(event) {
    clearQuote();
    try {
      const item = readItem(event.currentTarget);
      if (!item) {
        setPreview(null);
        return;
      }
      const hours = (Date.parse(item.end_at) - Date.parse(item.start_at)) / 3600000;
      setPreview(estimateHourlyPrice(dailyRate, hours, item.quantity));
    } catch (error) {
      setPreview(null);
      setFeedback({ error: error.message });
    }
  }

  async function confirmPeriod(event) {
    event.preventDefault();
    if (submittingRef.current || booking) return;
    if (bookingNeedsReview) {
      setBookingError('有一筆預約結果尚未確認，請先確認訂單紀錄或聯絡管理員。');
      return;
    }
    clearQuote();
    let item;
    try {
      item = readItem(event.currentTarget);
    } catch (error) {
      setFeedback({ error: error.message });
      return;
    }
    if (!item) return;
    const controller = new AbortController();
    currentQuery.current = controller;
    setFeedback({ loading: true });
    try {
      const result = await getAvailability(item, { signal: controller.signal });
      if (currentQuery.current === controller) setFeedback({ result, item });
    } catch (error) {
      if (currentQuery.current === controller) setFeedback({ error: apiErrorMessage(error) });
    } finally {
      if (currentQuery.current === controller) currentQuery.current = null;
    }
  }

  async function submitBooking(event) {
    event.preventDefault();
    if (submittingRef.current || booking || !feedback?.result?.can_rent || !review.current) return;
    if (bookingNeedsReview) {
      setBookingError('有一筆預約結果尚未確認，請先確認訂單紀錄或聯絡管理員。');
      return;
    }
    if (bookingInFlight) {
      setBookingError('另一筆預約仍在送出中，請先確認結果。');
      return;
    }
    if (Date.parse(feedback.item.start_at) < Date.now()) {
      clearQuote();
      setBookingError('開始時間已過，請重新查詢。');
      return;
    }
    submittingRef.current = true;
    bookingInFlight = true;
    setSubmitting(true);
    setBookingError('');
    try {
      const result = await createBooking([feedback.item]);
      if (mounted.current) {
        setBooking(result);
        setFeedback(null);
      } else {
        // The receipt was not displayed because the user left this page.
        bookingNeedsReview = true;
      }
    } catch (error) {
      if (error.uncertain) bookingNeedsReview = true;
      if (mounted.current) {
        clearQuote();
        setBookingError(apiErrorMessage(error));
      }
    } finally {
      bookingInFlight = false;
      submittingRef.current = false;
      if (mounted.current) setSubmitting(false);
    }
  }

  const result = feedback?.result;
  const locked = submitting || Boolean(booking) || bookingNeedsReview;

  return (
    <section className="rental-panel equipment-availability" aria-labelledby="equipment-availability-heading">
      <h2 id="equipment-availability-heading">庫存與可租時段</h2>
      <dl className="rental-stock" aria-live="polite">
        <div><dt>實體器材總件數</dt><dd>{result ? result.total_units : '—'}</dd></div>
        <div><dt>所選時段可租件數</dt><dd>{result ? result.available_quantity : '—'}</dd></div>
        <div><dt>時段可租狀態</dt><dd>{result ? (result.can_rent ? '可租借' : '數量不足') : '尚未查詢'}</dd></div>
      </dl>
      <p className="rental-help">取件和歸還請選營業時間內的整點（台灣時間）。{storeHours}，最少租借 1 小時。每件租金按日租金比例計算並四捨五入至元。查詢結果不保留庫存。</p>

      <form className="rental-period-form" onSubmit={confirmPeriod} onChange={updatePeriod}>
        <fieldset className="rental-fieldset" disabled={locked}>
          <legend className="rental-visually-hidden">選擇租借時段及數量</legend>
          <div className="rental-period-fields">
            <PeriodEndpoint name="start" label="開始" />
            <PeriodEndpoint name="end" label="結束" invalid={Boolean(feedback?.error)} />
            <label>
              <span>租借數量</span>
              <input type="number" name="quantity" min="1" max="1000" step="1" defaultValue="1" required />
            </label>
          </div>
          {!result && !booking && preview && (
            <p className="rental-help" role="status">
              初步試算：{preview.rental_hours} 小時，NT${formatRate.format(preview.estimated_total_amount)}（尚未查詢庫存及後端估價）。
            </p>
          )}
          <button className="primary" type="submit" disabled={Boolean(feedback?.loading)}>
            {feedback?.loading ? '查詢中…' : '查詢可租時段'}
          </button>
        </fieldset>
        {feedback?.loading && <p className="rental-help" role="status">正在查詢庫存…</p>}
        {feedback?.error && (
          <p id="rental-period-error" className="rental-period-error" role="alert">{feedback.error}</p>
        )}
      </form>

      {result && (
        <div className="rental-quote" aria-live="polite">
          <h3>租借估價</h3>
          <p>租借時段：{formatTaipeiTime(result.start_at)} 至 {formatTaipeiTime(result.end_at)}</p>
          <dl className="rental-stock">
            <div><dt>租借件數</dt><dd>{result.requested_quantity}</dd></div>
            <div><dt>計費時數</dt><dd>{result.rental_hours} 小時</dd></div>
            <div><dt>每日每件租金</dt><dd>NT${formatRate.format(result.daily_rate)}</dd></div>
            <div><dt>每件租金（所選時段）</dt><dd>NT${formatRate.format(result.estimated_unit_amount)}</dd></div>
            <div><dt>預估總金額</dt><dd>NT${formatRate.format(result.estimated_total_amount)}</dd></div>
          </dl>
          <p className="rental-help">每件租金＝每日租金 × 時數 ÷ 24，四捨五入至元後再乘件數。實際庫存與金額以建立預約時後端重新驗證的結果為準。</p>
          {!result.can_rent && <p role="status">目前無法滿足所選件數，請調整數量或時段後重新查詢。</p>}
          {result.can_rent && !booking && (
            <form className="rental-period-form" onSubmit={submitBooking}>
              <h3>確認預約</h3>
              <p className="rental-help">
                此操作需要已登入且啟用的顧客帳號。帳號及金流尚未整合時，系統不會模擬登入或付款成功。
              </p>
              <label className="rental-review">
                <input type="checkbox" required disabled={locked}
                  onChange={event => { review.current = event.target.checked; }} />
                我已確認租借時段、數量及估價，了解實際金額以預約回應為準。
              </label>
              <button className="primary" type="submit" disabled={locked}>
                {submitting ? '建立預約中…' : '確認並建立預約'}
              </button>
              {submitting && <p role="status">正在建立預約，請勿關閉頁面或重複送出。</p>}
            </form>
          )}
        </div>
      )}
      {(bookingError || bookingNeedsReview) && (
        <p className="rental-period-error" role="alert">
          {bookingError || '有一筆預約結果尚未確認，請先確認訂單紀錄或聯絡管理員，勿重複送出。'}
        </p>
      )}
      {booking && (
        <div className="rental-quote" role="status">
          <h3>預約已建立</h3>
          <dl className="rental-receipt">
            <dt>預約編號</dt><dd>{booking.booking_number}</dd>
            <dt>訂單狀態</dt><dd>{booking.status === 'pending_payment' ? '待付款' : booking.status}</dd>
            <dt>實際總金額</dt><dd>NT${formatRate.format(booking.total_amount)}</dd>
            <dt>付款截止時間</dt><dd>{booking.payment_deadline_at ? formatTaipeiTime(booking.payment_deadline_at) : '未提供'}</dd>
          </dl>
          <p>建立預約不代表付款或借出成功。本階段尚未串接付款，請保留預約編號。</p>
          <a className="primary" href={`#bookings/${booking.booking_id}`}>查看我的預約</a>
        </div>
      )}
    </section>
  );
}
