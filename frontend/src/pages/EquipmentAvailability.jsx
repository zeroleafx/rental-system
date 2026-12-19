import React, { useEffect, useRef, useState } from 'react';
import { apiErrorMessage } from '../api/apiClient.js';
import { MAX_QUANTITY, buildRentalItem, createBooking, formatTaipeiTime, getAvailability } from '../api/rentalApi.js';
import { formatRate } from './equipmentData.js';
import { closingTime, isStoreClosed, openingTime, storeHours } from './storeHours.js';
import './rental.css';
// 租借區和門市資訊沿用 rental.css 的表單、庫存和版面樣式。
// 營業時間由店家資訊和租借表單共用，因此顯示和驗證可以保持一致。

// Prevent another submission after an ambiguous write even when navigating
// between equipment pages in this SPA. The backend remains authoritative.
let bookingInFlight = false;
let bookingNeedsReview = false;

function PeriodEndpoint({ name, label, invalid }) {
  return (
    <fieldset className="rental-period-endpoint" aria-describedby={invalid ? 'rental-period-error' : undefined}>
      <legend>{label}時間</legend>
      <div>
        <input type="date" name={`${name}_date`} aria-label={`${label}日期`} required />
        <input type="time" name={`${name}_time`} aria-label={`${label}時間`}
          min={openingTime} max={closingTime} step={60} required />
      </div>
    </fieldset>
  );
}

export default function EquipmentAvailability({ equipmentId }) {
  const [quantity, setQuantity] = useState(1);
  const [feedback, setFeedback] = useState(null);
  // feedback 保存租借時間的查詢結果和操作提示。
  // 它初始為空，等使用者選擇時段後再更新。
  const [booking, setBooking] = useState(null);
  const [submitting, setSubmitting] = useState(false);
  const [bookingError, setBookingError] = useState('');
  const currentQuery = useRef(null);
  const queryTimer = useRef(null);
  const mounted = useRef(false);
  const submittingRef = useRef(false);
  const review = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      clearTimeout(queryTimer.current);
      currentQuery.current?.abort();
      currentQuery.current = null;
    };
  }, []);

  function clearQuote() {
    clearTimeout(queryTimer.current);
    currentQuery.current?.abort();
    currentQuery.current = null;
    setFeedback(null);
    setQuantity(1);
    setBookingError('');
    review.current = false;
  }

  function readItem(form) {
    const fields = new FormData(form);
    const startDate = fields.get('start_date');
    const endDate = fields.get('end_date');
    // 從表單讀出取件與歸還日期。
    // 日期和時間分開收集，稍後才組成租借查詢需要的時間值。
    const startTime = fields.get('start_time');
    const endTime = fields.get('end_time');

    if (isStoreClosed(startDate) || isStoreClosed(endDate)) {
      throw new Error('週一公休，請另外選擇取件或歸還日期。');
    }
    // 兩個日期都要檢查，因為門市週一公休。
    // 只要取件或歸還有一端選到週一，就先請使用者改日期。
    if (!startDate || !endDate || !startTime || !endTime) return null;
    if ([startTime, endTime].some(time => time < openingTime || time > closingTime)) {
      throw new Error(`請選擇門市營業時間內的時間。${storeHours}。`);
    }
    // 資料填齊後，比對取件和歸還時間是否在營業範圍內。
    // 時段可以跨日，這裡檢查的是兩端能不能在營業時間交接器材。

    return buildRentalItem(equipmentId, `${startDate}T${startTime}`, `${endDate}T${endTime}`, 1);
  }

  function updatePeriod(event) {
    if (submittingRef.current || booking || bookingNeedsReview) return;
    clearQuote();
    try {
      const item = readItem(event.currentTarget);
      if (!item) return;
      setFeedback({ loading: true });
      queryTimer.current = setTimeout(() => checkPeriod(item), 300);
    } catch (error) {
      setFeedback({ error: error.message });
    }
  }
  // 表單驗證遇到問題時，把錯誤訊息交給 feedback。
  // 畫面會顯示需要修正的原因，再等使用者調整時段。

  async function checkPeriod(item) {
    const controller = new AbortController();
    currentQuery.current = controller;
    setFeedback({ loading: true });
    try {
      const result = await getAvailability(item, { signal: controller.signal });
      if (currentQuery.current === controller) setFeedback({ result, item });
    } catch (error) {
      if (currentQuery.current === controller) setFeedback({ error: apiErrorMessage(error), retryItem: item });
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
      const result = await createBooking([{ ...feedback.item, quantity }]);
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
        if (error.uncertain || error.code === 'insufficient_inventory') clearQuote();
        if (error.code === 'insufficient_inventory' && !error.uncertain) checkPeriod(feedback.item);
        setBookingError(apiErrorMessage(error));
      }
    } finally {
      bookingInFlight = false;
      submittingRef.current = false;
      if (mounted.current) setSubmitting(false);
    }
  }

  const result = feedback?.result;
  const maxQuantity = Math.min(result?.available_quantity ?? 0, MAX_QUANTITY);
  const locked = submitting || Boolean(booking) || bookingNeedsReview;

  return (
    <section className="rental-panel equipment-availability" aria-labelledby="equipment-availability-heading">
      <h2 id="equipment-availability-heading">預約租借</h2>
      <p className="rental-help">取件及歸還時間以台灣時間為準。{storeHours}，最少租借 1 小時，未滿整小時的部分進位計費。</p>

      <form className="rental-period-form" onSubmit={event => event.preventDefault()} onChange={updatePeriod}>
        <fieldset className="rental-fieldset" disabled={locked}>
          <legend className="rental-visually-hidden">選擇租借時段</legend>
          <div className="rental-period-fields">
            <PeriodEndpoint name="start" label="取件" />
            <PeriodEndpoint name="end" label="歸還" invalid={Boolean(feedback?.error)} />
          </div>
          {/* 取件和歸還分開填寫，方便指定兩端的日期及時間。
            這組欄位使用同一份門市營業時間，公休規則則由表單驗證。 */}
        </fieldset>
        {!feedback && !booking && <p className="rental-help">選好取件和歸還時間後，系統會自動查詢庫存。</p>}
        {feedback?.loading && <p className="rental-help" role="status">正在查詢庫存…</p>}
        {feedback?.error && (
          <p id="rental-period-error" className="rental-period-error" role="alert">{feedback.error}</p>
        )}
        {/* 日期或時段不符合規定時，表單會把原因顯示在欄位下方。
          role="alert" 也會讓使用輔助閱讀工具的人知道這次驗證失敗。 */}
        {feedback?.retryItem && (
          <button className="primary" type="button" disabled={locked}
            onClick={() => checkPeriod(feedback.retryItem)}>重新查詢庫存</button>
        )}
      </form>

      {result && (
        <p className={`rental-stock ${maxQuantity ? 'status-positive' : 'status-negative'}`} role="status">
          {maxQuantity ? `所選時段可借 ${result.available_quantity} 台` : '所選時段已無可借器材，請調整取件或歸還時間。'}
        </p>
      )}
      {result && maxQuantity > 0 && (
        <div className="rental-quote" aria-live="polite">
          <h3>租借數量與估價</h3>
          <label className="rental-period-fields">
            <span>租借數量</span>
            <select name="quantity" value={quantity} disabled={locked} onChange={event => {
              setQuantity(Number(event.target.value));
              setBookingError('');
              review.current = false;
            }}>
              {Array.from({ length: maxQuantity }, (_, index) => (
                <option key={index + 1} value={index + 1}>{index + 1} 台</option>
              ))}
            </select>
          </label>
          <dl className="rental-stock rental-estimate" aria-live="polite">
            <div><dt>計費時數</dt><dd>{result.rental_hours} 小時</dd></div>
            <div><dt>每台租金</dt><dd>NT${formatRate.format(result.estimated_unit_amount)}</dd></div>
            <div><dt>預估總金額</dt><dd>NT${formatRate.format(BigInt(result.estimated_unit_amount) * BigInt(quantity))}</dd></div>
          </dl>
          <p className="rental-help">送出預約時會再次確認庫存與金額。</p>
          {result.can_rent && !booking && (
            <form key={quantity} className="rental-period-form" onSubmit={submitBooking}>
              <h3>確認預約</h3>
              <p className="rental-help">
                請使用顧客帳號登入後建立預約。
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
