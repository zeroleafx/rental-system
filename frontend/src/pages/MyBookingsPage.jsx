import React, { useEffect, useRef, useState } from 'react';
import {
  PAGE_SIZE, bookingStatusLabel, rentalStatusLabel, bookingStatusTone, rentalStatusTone, cancellationAction,
  cancellationBlocked, cancelMyBooking, getMyBooking, listMyBookings, myBookingErrorMessage,
  paymentAction, paymentBlocked, payMyBookingMock,
  getPaymentSettings, ecpayTestCard, startEcpayCheckout, submitEcpayForm, refreshEcpayPayment,
  openEcpayWindow, notifyEcpayOpener, abandonEcpayPayment, ECPAY_WINDOW,
} from '../api/myBookingsApi.js';
import { formatTaipeiTime } from '../api/rentalApi.js';
import './my-bookings.css';

const money = value => `NT$${value.toLocaleString('zh-TW')}`;
const time = value => value === null ? '未提供' : formatTaipeiTime(value);

function Status({ status, rental = false }) {
  const label = rental ? rentalStatusLabel(status) : bookingStatusLabel(status);
  const tone = rental ? rentalStatusTone(status) : bookingStatusTone(status);
  return <span className={`booking-status status-${tone}`}>{label}</span>;
}

function BookingHeader({ booking }) {
  return <dl className="booking-facts">
    <div><dt>預約狀態</dt><dd><Status status={booking.status} /></dd></div>
    <div><dt>訂單總金額</dt><dd>{money(booking.total_amount)}</dd></div>
    <div><dt>建立時間</dt><dd>{time(booking.created_at)}</dd></div>
    <div><dt>付款期限</dt><dd>{time(booking.payment_deadline_at)}</dd></div>
  </dl>;
}

const nextSteps = {
  payment_verifying: '等候付款確認。',
  cancel_requested: '等候取消申請結果。',
  cancel_rejected: '查看預約詳情，確認後續安排。',
  refunding: '等候退款結果。',
  completed: '租借已結束，可查看明細。',
  canceled: '如仍有需要，可重新預約。',
  expired: '付款期限已過，如仍有需要請重新預約。',
};

function BookingListSummary({ booking }) {
  const active = ['confirmed', 'cancel_rejected'].includes(booking.status);
  const returning = active && booking.next_return_at;
  const pickingUp = active && booking.next_pickup_at;
  const awaitingPayment = booking.status === 'pending_payment';
  const status = returning ? '租借中' : pickingUp ? '待取件' : bookingStatusLabel(booking.status);
  const next = awaitingPayment ? '在付款期限前完成付款，逾期將自動取消。'
    : returning && pickingUp ? '準備歸還已借器材，並依預約時間領取其餘器材。'
      : returning ? '在預計歸還時間前歸還器材。'
        : pickingUp ? '依預約時間到店取件。'
          : Object.hasOwn(nextSteps, booking.status) ? nextSteps[booking.status] : '查看預約詳情。';

  return <>
    <span className={`booking-status status-${bookingStatusTone(booking.status)}`}>{status}</span>
    <dl className="booking-facts booking-list-progress">
      <div><dt>下一步</dt><dd>{next}</dd></div>
      {awaitingPayment && <div><dt>付款截止時間</dt><dd>{time(booking.payment_deadline_at)}</dd></div>}
      {pickingUp && <div><dt>預計取件</dt><dd>{time(booking.next_pickup_at)}</dd></div>}
      {returning && <div><dt>預計歸還</dt><dd>{time(booking.next_return_at)}</dd></div>}
    </dl>
    <p className="booking-muted">{booking.rental_count} 件器材 · {money(booking.total_amount)}</p>
  </>;
}

function BookingList() {
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    setState({ loading: true });
    listMyBookings({ offset, signal: controller.signal }).then(rows => {
      if (!controller.signal.aborted) setState({ rows });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [offset, attempt]);

  function changePage(value) {
    setState({ loading: true });
    setOffset(value);
  }
  return <>
    <div className="booking-heading"><h1>我的預約</h1>
      <button className="booking-secondary" disabled={state.loading} onClick={() => {
        setState({ loading: true }); setAttempt(n => n + 1);
      }}>重新整理</button>
    </div>
    <p className="booking-muted">登入後只顯示自己的預約。時間皆以台灣時間顯示（UTC+8）。</p>
    {state.loading && <p role="status">正在查詢預約紀錄…</p>}
    {state.error && <p className="booking-error" role="alert">{myBookingErrorMessage(state.error)}</p>}
    {state.rows && <>
      {state.rows.length === 0 && <p className="booking-card" role="status">
        {offset ? '這一頁沒有預約紀錄。' : '目前沒有預約紀錄。'}
        {' '}<a href="#equipment" className="booking-link">瀏覽器材</a>
      </p>}
      <div className="booking-list">
        {state.rows.map(booking => <article key={booking.booking_id} className="booking-card">
          <h2>{booking.booking_number}</h2>
          <BookingListSummary booking={booking} />
          <div className="booking-actions booking-card-actions">
            <a className="primary" href={`#bookings/${booking.booking_id}`}>
              {booking.status === 'pending_payment' ? '前往付款' : '查看預約詳情'}
            </a>
            {booking.status === 'expired' && booking.rebook_equipment_id && (
              <a className="login" href={`#equipment/${booking.rebook_equipment_id}`}>重新預約</a>
            )}
          </div>
        </article>)}
      </div>
    </>}
    {!state.loading && (state.rows || offset > 0) && (
      <nav className="booking-actions" aria-label="預約分頁">
        <button className="booking-secondary" disabled={offset === 0} onClick={() => changePage(Math.max(0, offset - PAGE_SIZE))}>上一頁</button>
        <span>第 {Math.floor(offset / PAGE_SIZE) + 1} 頁</span>
        <button className="booking-secondary" disabled={!state.rows || state.rows.length < PAGE_SIZE} onClick={() => changePage(offset + PAGE_SIZE)}>下一頁</button>
      </nav>
    )}
  </>;
}

function MockPayment({ booking, onPaid, onUncertain }) {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const busyRef = useRef(false);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  const blocked = paymentBlocked(booking.booking_id);

  async function pay(outcome) {
    if (busyRef.current || blocked) return;
    busyRef.current = true;
    setBusy(true);
    setFeedback(null);
    try {
      const result = await payMyBookingMock(booking.booking_id, outcome);
      if (!mounted.current) return;
      onPaid(result, outcome === 'success'
        ? '付款成功，預約已確認。請依預約時間到店取件。'
        : '模擬付款失敗，預約仍為待付款，可在付款期限內再試一次。');
    } catch (error) {
      if (!mounted.current) return;
      if (error?.uncertain) onUncertain(myBookingErrorMessage(error, 'pay'));
      else setFeedback(myBookingErrorMessage(error, 'pay'));
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return <section className="booking-card booking-payment" aria-label="付款">
    <h2>付款</h2>
    <p className="booking-payment-badge">模擬金流（測試用，不會實際扣款）</p>
    <dl className="booking-facts">
      <div><dt>應付金額</dt><dd className="booking-payment-amount">{money(booking.total_amount)}</dd></div>
      <div><dt>付款期限</dt><dd>{time(booking.payment_deadline_at)}</dd></div>
    </dl>
    {blocked && <p role="alert" className="booking-error">本頁面有付款處理中或結果未確認。請重新查詢訂單，勿重複付款。</p>}
    {feedback && <p role="alert" className="booking-error">{feedback}</p>}
    <div className="booking-actions booking-card-actions">
      <button type="button" className="primary" disabled={busy || blocked} onClick={() => pay('success')}>
        {busy ? '付款處理中…' : '模擬付款成功'}
      </button>
      <button type="button" className="booking-secondary" disabled={busy || blocked} onClick={() => pay('failure')}>
        模擬付款失敗
      </button>
    </div>
  </section>;
}

function CopyValue({ label, value, display = value }) {
  const [copied, setCopied] = useState(null);
  async function copy() {
    let ok = false;
    try {
      await navigator.clipboard.writeText(value);
      ok = true;
    } catch {
      // Clipboard API refused (no focus, not a secure context): use a selection copy.
      const area = document.createElement('textarea');
      area.value = value;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      try { ok = document.execCommand('copy'); } catch { ok = false; }
      area.remove();
    }
    setCopied(ok ? 'ok' : 'fail');
    setTimeout(() => setCopied(null), 2000);
  }
  return <div className="booking-test-card-row">
    <dt>{label}</dt>
    <dd><code className="booking-copy-value">{display}</code>
      <button type="button" className="booking-secondary booking-copy" onClick={copy} aria-label={`複製${label}`}>
        {copied === 'ok' ? '已複製' : copied === 'fail' ? '請手動選取' : '複製'}
      </button>
    </dd>
  </div>;
}

function EcpayTestCard() {
  const card = ecpayTestCard();
  return <div className="booking-test-card" aria-label="綠界測試信用卡">
    <p className="booking-payment-badge">測試環境：請使用綠界測試卡，不會實際扣款</p>
    <dl>
      <CopyValue label="卡號" value={card.number} display={card.display} />
      <CopyValue label="有效期限" value={card.expiry} />
      <CopyValue label="安全碼" value={card.cvv} />
    </dl>
  </div>;
}

function EcpayPayment({ booking, stage, onStarted, onUncertain }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const busyRef = useRef(false);
  const blocked = paymentBlocked(booking.booking_id);

  async function pay() {
    if (busyRef.current || blocked) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    // Open the window now, while the click still counts as a user gesture.
    const popup = openEcpayWindow();
    try {
      const checkout = await startEcpayCheckout(booking.booking_id);
      if (popup && !popup.closed) {
        submitEcpayForm(checkout, document, ECPAY_WINDOW);
        popup.focus();
        onStarted(popup);
      } else {
        // Popup blocked or closed already: pay in this tab; ECPay's「返回商店」brings it back.
        submitEcpayForm(checkout);
      }
    } catch (failure) {
      popup?.close();
      busyRef.current = false;
      setBusy(false);
      if (failure?.uncertain) onUncertain(myBookingErrorMessage(failure, 'pay'));
      else setError(myBookingErrorMessage(failure, 'pay'));
    }
  }

  return <section className="booking-card booking-payment" aria-label="付款">
    <h2>付款</h2>
    <p className="booking-payment-badge">綠界 ECPay 信用卡付款</p>
    <dl className="booking-facts">
      <div><dt>應付金額</dt><dd className="booking-payment-amount">{money(booking.total_amount)}</dd></div>
      <div><dt>付款期限</dt><dd>{time(booking.payment_deadline_at)}</dd></div>
    </dl>
    <p className="booking-muted">會開一個綠界付款視窗，付款完成後關閉視窗或按「返回商店」，這裡就會自動更新。開始付款後，預約會保留到付款結果確認為止。</p>
    {stage && <EcpayTestCard />}
    {blocked && <p role="alert" className="booking-error">本頁面有付款處理中或結果未確認。請重新查詢訂單，勿重複付款。</p>}
    {error && <p role="alert" className="booking-error">{error}</p>}
    <div className="booking-actions booking-card-actions">
      <button type="button" className="primary" disabled={busy || blocked} onClick={pay}>
        {busy ? '正在開啟綠界…' : '前往綠界付款'}
      </button>
    </div>
  </section>;
}

function PaymentVerifying({ booking, stage, popupRef, onRefreshed }) {
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const [windowOpen, setWindowOpen] = useState(() => Boolean(popupRef.current && !popupRef.current.closed));
  const mounted = useRef(true);
  const busyRef = useRef(false);
  useEffect(() => () => { mounted.current = false; }, []);

  useEffect(() => {
    // No popup (paid in this tab and came back): ask ECPay right away.
    if (!popupRef.current || popupRef.current.closed) {
      run('refresh');
      return undefined;
    }
    // Popup open: wait until it closes or comes back to our site, then ask ECPay.
    // Querying earlier could find no ECPay order yet and release the checkout.
    const onMessage = event => {
      if (event.origin === window.location.origin && event.data?.type === 'ecpay-returned'
        && String(event.data.bookingId) === String(booking.booking_id)) finish();
    };
    const timer = setInterval(() => { if (popupRef.current?.closed) finish(); }, 800);
    function finish() {
      clearInterval(timer);
      window.removeEventListener('message', onMessage);
      popupRef.current = null;
      if (mounted.current) setWindowOpen(false);
      run('refresh');
    }
    window.addEventListener('message', onMessage);
    return () => { clearInterval(timer); window.removeEventListener('message', onMessage); };
  }, [booking.booking_id]);

  async function run(kind) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(kind);
    setError(null);
    try {
      if (kind === 'abandon') {
        popupRef.current?.close();
        popupRef.current = null;
        setWindowOpen(false);
      }
      const row = kind === 'abandon'
        ? await abandonEcpayPayment(booking.booking_id)
        : await refreshEcpayPayment(booking.booking_id);
      if (!mounted.current) return;
      if (row.status === 'payment_verifying') setError('綠界尚未回報付款完成。若剛付款，請稍候再查詢；若不打算付款或付款視窗已關閉，可以放棄這次付款。');
      else onRefreshed(row, kind);
    } catch (failure) {
      if (mounted.current) setError(myBookingErrorMessage(failure));
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(null);
    }
  }

  return <section className="booking-card booking-payment" aria-label="付款確認中">
    <h2>付款確認中</h2>
    <p>{windowOpen
      ? '已開啟綠界付款視窗。付款完成後關閉視窗或按「返回商店」，這裡會自動確認付款結果。'
      : '正在向綠界確認付款結果。'}</p>
    {stage && windowOpen && <EcpayTestCard />}
    {error && <p role="status" className="booking-muted">{error}</p>}
    <div className="booking-actions booking-card-actions">
      {windowOpen && <button type="button" className="primary" onClick={() => popupRef.current?.focus()}>回到付款視窗</button>}
      <button type="button" className="booking-secondary" disabled={Boolean(busy)} onClick={() => run('refresh')}>
        {busy === 'refresh' ? '查詢中…' : '向綠界查詢付款結果'}
      </button>
      <button type="button" className="booking-secondary" disabled={Boolean(busy)} onClick={() => run('abandon')}>
        {busy === 'abandon' ? '處理中…' : '放棄這次付款'}
      </button>
    </div>
    <p className="booking-muted">放棄後可以重新付款或取消預約。若舊的付款頁之後仍被付款，系統會自動退款。</p>
  </section>;
}

function BookingDetail({ bookingId }) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ loading: true });
  const [payment, setPayment] = useState({ mode: null, stage: false });
  const mode = payment.mode;
  useEffect(() => {
    const controller = new AbortController();
    getPaymentSettings({ signal: controller.signal }).then(value => {
      if (!controller.signal.aborted) setPayment(value);
    }).catch(() => {
      if (!controller.signal.aborted) setPayment({ mode: 'disabled', stage: false });
    });
    return () => controller.abort();
  }, []);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const popupRef = useRef(null);
  const busyRef = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    setState({ loading: true });
    setConfirm(false);
    getMyBooking(bookingId, { signal: controller.signal }).then(booking => {
      if (!controller.signal.aborted) setState({ booking });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [bookingId, attempt]);

  const booking = state.booking;
  const action = cancellationAction(booking);
  const blocked = booking && cancellationBlocked(booking.booking_id);
  function reload() {
    if (busyRef.current) return;
    setConfirm(false);
    setFeedback(null);
    setState({ loading: true });
    setAttempt(n => n + 1);
  }

  async function submit(e) {
    e.preventDefault();
    if (!confirm || !action || busyRef.current || blocked) return;
    busyRef.current = true;
    setBusy(true);
    setConfirm(false);
    setFeedback(null);
    try {
      const result = await cancelMyBooking(booking.booking_id);
      if (!mounted.current) return;
      setState({ booking: result });
      setFeedback({ text: result.status === 'cancel_requested'
        ? '已提出取消申請，尚待審核及退款流程。'
        : result.status === 'expired' ? '後端確認預約已過期。' : '後端確認預約已取消。' });
    } catch (error) {
      if (!mounted.current) return;
      setFeedback({ error: true, text: myBookingErrorMessage(error, 'cancel') });
      // Do not display stale private details or allow resubmission before a fresh GET.
      setState({});
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  return <>
    <div className="booking-heading"><h1>預約詳情</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href="#bookings">← 返回我的預約</a>
        <button className="booking-secondary" disabled={busy || state.loading} onClick={reload}>重新查詢</button>
      </div>
    </div>
    {state.loading && <p role="status">正在讀取預約…</p>}
    {state.error && <p role="alert" className="booking-error">{myBookingErrorMessage(state.error)}</p>}
    {feedback && <p role={feedback.error ? 'alert' : 'status'} className={feedback.error ? 'booking-error' : 'booking-card'}>{feedback.text}</p>}
    {booking && <>
      <article className="booking-card">
        <h2>{booking.booking_number}</h2>
        <BookingHeader booking={booking} />
        <p className="booking-muted">付款期限不代表付款成功；付款與租借狀態以後端回應為準。</p>
        {booking.status === 'confirmed' && <p>已確認訂單不代表器材已借出，請查看各租借項目狀態。</p>}
        {booking.status === 'cancel_requested' && <p>已提出取消申請，尚未釋放器材或完成退款。</p>}
        {booking.status === 'cancel_rejected' && <p>取消申請未通過，預約維持有效，請依預約時間到店取件。</p>}
        {booking.status === 'expired' && <p>付款期限已過；顯示狀態以後端為準，不代表查詢已更新資料庫。</p>}
      </article>
      {paymentAction(booking) && mode === 'mock' && <MockPayment
        key={booking.booking_id}
        booking={booking}
        onPaid={(result, text) => { setState({ booking: result }); setFeedback({ text }); }}
        onUncertain={text => { setFeedback({ error: true, text }); setState({}); }}
      />}
      {paymentAction(booking) && mode === 'ecpay' && <EcpayPayment
        key={booking.booking_id}
        booking={booking}
        stage={payment.stage}
        onStarted={popup => {
          popupRef.current = popup;
          setFeedback(null);
          setState(current => current.booking
            ? { booking: { ...current.booking, status: 'payment_verifying' } } : current);
        }}
        onUncertain={text => { setFeedback({ error: true, text }); setState({}); }}
      />}
      {paymentAction(booking) && mode === 'disabled' && <p className="booking-card">目前未開放線上付款，請聯絡店家。</p>}
      {booking.status === 'payment_verifying' && mode === 'ecpay' && <PaymentVerifying
        key={`verifying-${booking.booking_id}`}
        booking={booking}
        stage={payment.stage}
        popupRef={popupRef}
        onRefreshed={(row, kind) => {
          setState({ booking: row });
          setFeedback({ text: row.status === 'confirmed' ? '付款成功，預約已確認。請依預約時間到店取件。'
            : row.status === 'expired' ? '付款未完成，且已超過付款期限，預約已取消。'
              : kind === 'abandon' ? '已放棄這次付款，可以重新付款或取消預約。' : '付款未完成，可以重新付款。' });
        }}
      />}
      <section className="booking-card">
        <h2>租借項目（{booking.rentals.length} 件）</h2>
        {booking.rentals.length === 0 && <p>沒有租借項目。</p>}
        <div className="booking-list">
          {booking.rentals.map(rental => <article key={rental.rental_id} className="booking-item">
            <h3>{rental.equipment_name}</h3>
            <Status rental status={rental.status} />
            <dl className="booking-facts">
              <div><dt>租借開始</dt><dd>{time(rental.start_at)}</dd></div>
              <div><dt>租借結束</dt><dd>{time(rental.end_at)}</dd></div>
              <div><dt>計費期間</dt><dd>{rental.rental_hours == null ? `${rental.rental_days} 天（舊制）` : `${rental.rental_hours} 小時`}</dd></div>
              <div><dt>預約時每日租金</dt><dd>{money(rental.daily_rate_at_booking)}</dd></div>
              <div><dt>此件租金</dt><dd>{money(rental.rental_amount)}</dd></div>
            </dl>
          </article>)}
        </div>
      </section>
      {action && <section className="booking-card">
        <h2>{action === 'request' ? '申請取消預約' : '取消未付款預約'}</h2>
        <p>{action === 'request' ? '送出取消申請不代表退款或取消完成，需等待審核。' : '後端確認無付款風險後，才會取消預約。'}</p>
        {blocked && <p role="alert" className="booking-error">本頁面有取消操作處理中或結果未確認。請重新查詢並聯絡管理員，勿再次送出。</p>}
        <form onSubmit={submit}>
          <label className="booking-confirm">
            <input type="checkbox" checked={confirm} disabled={busy || blocked} onChange={e => setConfirm(e.target.checked)} />
            我已確認要取消這筆預約／提出取消申請。
          </label>
          <button className="booking-danger" type="submit" disabled={busy || blocked || !confirm}>
            {busy ? '送出中…' : action === 'request' ? '確認送出取消申請' : '確認取消預約'}
          </button>
        </form>
      </section>}
    </>}
  </>;
}

export default function MyBookingsPage({ bookingId }) {
  // Inside the ECPay popup after「返回商店」: hand back to the booking page and close.
  const [returned] = useState(() => bookingId !== null && notifyEcpayOpener(bookingId));
  if (returned) return <p role="status">付款視窗已完成，正在回到預約頁…</p>;
  return <section className="my-bookings" aria-label="我的預約管理">
    {bookingId === null ? <BookingList /> : <BookingDetail bookingId={bookingId} />}
  </section>;
}
