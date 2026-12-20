import React, { useEffect, useRef, useState } from 'react';
import {
  BOOKING_STATUSES, listAdminBookings, getAdminBooking, listBookingEvents,
  rentalOperation, hasRentalPermission, adminWriteBlocked, performRentalOperation,
  adminBookingErrorMessage, cancellationReviewable, reviewCancellation,
} from '../api/adminBookingsApi.js';
import { PAGE_SIZE, bookingStatusLabel, rentalStatusLabel, bookingStatusTone, rentalStatusTone } from '../api/myBookingsApi.js';
import { formatTaipeiTime } from '../api/rentalApi.js';
import './my-bookings.css';
import './admin-bookings.css';

const money = value => `NT$${value.toLocaleString('zh-TW')}`;
const time = value => value === null ? '未提供' : formatTaipeiTime(value);
const unitLabels = { available: '可使用', maintenance: '維護中', retired: '已退役' };
const eventLabels = {
  confirmed: '確認租借', checked_out: '器材借出', returned: '器材歸還', canceled: '租借取消',
};
const unitLabel = status => Object.hasOwn(unitLabels, status) ? unitLabels[status] : '未知狀態';
const eventLabel = type => Object.hasOwn(eventLabels, type) ? eventLabels[type] : '其他事件';

function Paging({ offset, rows, loading, onPage }) {
  if (loading || (!rows && offset === 0)) return null;
  return <nav className="booking-actions" aria-label="分頁">
    <button className="booking-secondary" disabled={!offset} onClick={() => onPage(Math.max(0, offset - PAGE_SIZE))}>上一頁</button>
    <span>第 {Math.floor(offset / PAGE_SIZE) + 1} 頁</span>
    <button className="booking-secondary" disabled={!rows || rows.length < PAGE_SIZE} onClick={() => onPage(offset + PAGE_SIZE)}>下一頁</button>
  </nav>;
}

function BookingList({ todayTask, listHash }) {
  const [keyword, setKeyword] = useState('');
  const [status, setStatus] = useState('');
  const [params, setParams] = useState({ keyword: '', status: '', offset: 0 });
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    listAdminBookings({ ...params, todayTask, signal: controller.signal }).then(rows => {
      if (!controller.signal.aborted) setState({ rows });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [params, todayTask]);
  function load(next) {
    setState({ loading: true });
    setParams(next);
  }
  const timeHeading = todayTask === 'pickup' ? '預計取件時間'
    : todayTask === 'return' ? '預計歸還時間' : '建立時間';
  return <>
    <div className="booking-heading">
      <h1>{todayTask === 'pickup' ? '今日待取件' : todayTask === 'return' ? '今日待歸還' : '租借管理'}</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href="#admin">← 回到管理概覽</a>
        <button className="booking-secondary" disabled={state.loading} onClick={() => load({ ...params })}>重新整理</button>
      </div>
    </div>
    {todayTask && <a className="booking-link" href="#admin/bookings">查看全部租借訂單</a>}
    <p className="booking-muted">可用訂單編號或使用者名稱搜尋。</p>
    <form className="booking-card admin-filters" onSubmit={event => {
      event.preventDefault();
      load({ keyword, status, offset: 0 });
    }}>
      <label>搜尋關鍵字<input value={keyword} maxLength={100} placeholder="訂單編號／使用者名稱" onChange={e => setKeyword(e.target.value)} /></label>
      <label>預約狀態<select value={status} onChange={e => setStatus(e.target.value)}>
        <option value="">全部狀態</option>
        {BOOKING_STATUSES.map(value => <option key={value} value={value}>{bookingStatusLabel(value)}</option>)}
      </select></label>
      <button className="booking-secondary" type="submit">查詢</button>
      <button className="booking-secondary" type="button" onClick={() => {
        setKeyword(''); setStatus(''); load({ keyword: '', status: '', offset: 0 });
      }}>清除篩選</button>
    </form>
    {state.loading && <p role="status">正在查詢租借訂單…</p>}
    {state.error && <p className="booking-error" role="alert">{adminBookingErrorMessage(state.error)}</p>}
    {state.rows?.length === 0 && <p className="booking-card">沒有符合條件的訂單。</p>}
    {!!state.rows?.length && <div className="admin-table-wrap">
      <table className="admin-booking-table">
        <thead><tr><th scope="col">訂單編號</th><th scope="col">顧客</th><th scope="col">狀態</th><th scope="col">件數</th><th scope="col">總額</th><th scope="col">{timeHeading}</th><th scope="col">操作</th></tr></thead>
        <tbody>{state.rows.map(row => <tr key={row.booking_id}>
          <td>{row.booking_number}</td><td>{row.username}</td><td><span className={`booking-status status-${bookingStatusTone(row.status)}`}>{bookingStatusLabel(row.status)}</span></td>
          <td>{row.rental_count}</td><td>{money(row.total_amount)}</td><td>{time(todayTask ? row.task_scheduled_at : row.created_at)}</td>
          <td><a className="booking-link" href={`${listHash}/${row.booking_id}`}>詳情</a></td>
        </tr>)}</tbody>
      </table>
    </div>}
    <Paging offset={params.offset} rows={state.rows} loading={state.loading} onPage={offset => load({ ...params, offset })} />
  </>;
}

function BookingEvents({ bookingId }) {
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    const controller = new AbortController();
    listBookingEvents(bookingId, { offset, signal: controller.signal }).then(rows => {
      if (!controller.signal.aborted) setState({ rows });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [bookingId, offset, attempt]);
  return <section className="booking-card">
    <div className="booking-heading"><h2>租借事件</h2>
      <button className="booking-secondary" disabled={state.loading} onClick={() => {
        setState({ loading: true }); setAttempt(n => n + 1);
      }}>重新查詢事件</button>
    </div>
    <p className="booking-muted">只顯示已記錄的租借事件，不代表完整付款或帳號稽核紀錄。</p>
    {state.loading && <p role="status">正在查詢事件…</p>}
    {state.error && <p className="booking-error" role="alert">{adminBookingErrorMessage(state.error)}</p>}
    {state.rows?.length === 0 && <p>沒有事件紀錄。</p>}
    {state.rows && <ol className="admin-events">{state.rows.map(row => <li key={row.event_id}>
      <strong>{eventLabel(row.event_type)}</strong> <span>{time(row.occurred_at)}</span>
      <p>器材編號：{row.asset_tag} · 租借編號：{row.rental_id}</p>
      {row.notes && <p>{row.notes}</p>}
    </li>)}</ol>}
    <Paging offset={offset} rows={state.rows} loading={state.loading} onPage={value => {
      setState({ loading: true }); setOffset(value);
    }} />
  </section>;
}

function CancellationReview({ booking, identity, onDone }) {
  const [decision, setDecision] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const busyRef = useRef(false);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  const allowed = hasRentalPermission(identity, 'cancel_rentals');
  const blocked = adminWriteBlocked(booking.booking_id);
  const retrying = booking.status === 'refunding';

  async function submit(event) {
    event.preventDefault();
    if (!decision || !allowed || blocked || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      await reviewCancellation(booking.booking_id, decision, identity);
      if (!mounted.current) return;
      onDone(decision === 'approve'
        ? '已核准取消申請：款項已退回，訂單取消並釋放器材。'
        : '已駁回取消申請：預約維持有效，可照常借出。');
    } catch (failure) {
      if (!mounted.current) return;
      if (failure?.uncertain) onDone(adminBookingErrorMessage(failure), 'uncertain');
      // The booking status changed (refunding or back to cancel_requested): reload it.
      else if (['refund_failed', 'refund_uncertain'].includes(failure?.code)) onDone(adminBookingErrorMessage(failure), 'reload');
      else setError(adminBookingErrorMessage(failure));
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return <section className="booking-card booking-review" aria-label="取消申請審核">
    <h2>{retrying ? '退款處理中' : '取消申請審核'}</h2>
    <p>{retrying
      ? '上次向綠界退款時無法確認結果。再按一次核准會重新向綠界退款；已退過的款項不會重複退。'
      : '顧客已申請取消這筆已付款的預約。核准後會退款（綠界付款會直接退刷）並釋放器材；駁回則維持原預約，顧客不能再次申請。'}</p>
    {!allowed && <p className="booking-muted">{identity ? '目前沒有處理租借取消的權限。' : '尚未取得可信的帳號權限資訊，審核暫不開放。'}</p>}
    {blocked && <p role="alert" className="booking-error">此訂單有處理中或結果未確認的操作，請重新查詢，不要重送。</p>}
    {error && <p role="alert" className="booking-error">{error}</p>}
    <form onSubmit={submit}>
      <fieldset className="booking-review-options" disabled={!allowed || busy || blocked}>
        <legend className="booking-muted">審核結果</legend>
        <label className="booking-confirm">
          <input type="radio" name="decision" value="approve" checked={decision === 'approve'} onChange={() => setDecision('approve')} />
          核准取消並退款 {money(booking.total_amount)}
        </label>
        {!retrying && <label className="booking-confirm">
          <input type="radio" name="decision" value="reject" checked={decision === 'reject'} onChange={() => setDecision('reject')} />
          駁回，維持原預約
        </label>}
      </fieldset>
      <button className={decision === 'approve' ? 'booking-danger' : 'booking-secondary'} type="submit"
        disabled={!allowed || !decision || busy || blocked}>
        {busy ? '處理中…' : decision === 'reject' ? '確認駁回' : '確認核准並退款'}
      </button>
    </form>
  </section>;
}

function BookingDetail({ bookingId, identity, listHash, todayTask }) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState({ loading: true });
  const [feedback, setFeedback] = useState(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    getAdminBooking(bookingId, { signal: controller.signal }).then(booking => {
      if (!controller.signal.aborted) setState({ booking });
    }).catch(error => {
      if (!controller.signal.aborted) setState({ error });
    });
    return () => controller.abort();
  }, [bookingId, attempt]);
  const booking = state.booking;
  const operation = rentalOperation(booking);
  const permission = operation === 'checkout' ? 'checkout_rentals' : 'return_rentals';
  const allowed = Boolean(operation && hasRentalPermission(identity, permission));
  const blocked = Boolean(booking && adminWriteBlocked(booking.booking_id));
  function reload(keepFeedback = false) {
    setConfirmed(false);
    if (!keepFeedback) setFeedback(null);
    setState({ loading: true });
    setAttempt(n => n + 1);
  }
  async function submit(event) {
    event.preventDefault();
    if (!operation || !allowed || !confirmed || blocked || busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setConfirmed(false);
    setFeedback(null);
    try {
      await performRentalOperation(booking.booking_id, operation, identity);
      if (!mounted.current) return;
      setFeedback({ text: operation === 'checkout'
        ? '後端確認借出完成，正在重新查詢訂單及事件。'
        : '後端確認歸還完成，未退役器材須完成檢查及恢復出租流程；正在重新查詢。' });
      reload(true);
    } catch (error) {
      if (!mounted.current) return;
      setFeedback({ error: true, text: adminBookingErrorMessage(error) });
      setState({});
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  return <>
    <div className="booking-heading"><h1>租借訂單詳情</h1>
      <div className="booking-heading-actions">
        <a className="booking-secondary booking-back" href={listHash}>← 返回{todayTask === 'pickup' ? '今日待取件'
          : todayTask === 'return' ? '今日待歸還' : '租借管理'}</a>
        <button className="booking-secondary" disabled={busy || state.loading} onClick={() => reload()}>重新查詢</button>
      </div>
    </div>
    {state.loading && <p role="status">正在讀取管理資料…</p>}
    {state.error && <p className="booking-error" role="alert">{adminBookingErrorMessage(state.error)}</p>}
    {feedback && <p role={feedback.error ? 'alert' : 'status'} className={feedback.error ? 'booking-error' : 'booking-card'}>{feedback.text}</p>}
    {booking && <>
      <article className="booking-card">
        <h2>{booking.booking_number}</h2>
        <dl className="booking-facts">
          <div><dt>顧客</dt><dd>{booking.username}</dd></div>
          <div><dt>預約狀態</dt><dd><span className={`booking-status status-${bookingStatusTone(booking.status)}`}>{bookingStatusLabel(booking.status)}</span></dd></div>
          <div><dt>訂單總金額</dt><dd>{money(booking.total_amount)}</dd></div>
          <div><dt>建立時間</dt><dd>{time(booking.created_at)}</dd></div>
          <div><dt>付款期限</dt><dd>{time(booking.payment_deadline_at)}</dd></div>
        </dl>
        <p className="booking-muted">訂單狀態並非付款核對結果。借出資格由後端確認。</p>
      </article>
      <section className="booking-card">
        <h2>實體器材及租借項目（{booking.rentals.length} 件）</h2>
        {booking.rentals.map(row => <article className="booking-item" key={row.rental_id}>
          <h3>{row.equipment_name} · {row.asset_tag}</h3>
          <a className="booking-link" href={`#admin/units/${row.unit_id}`}>查看器材與維護檢查（需器材查看權限）</a>
          <dl className="booking-facts">
            <div><dt>租借狀態</dt><dd><span className={`booking-status status-${rentalStatusTone(row.status)}`}>{rentalStatusLabel(row.status)}</span></dd></div>
            <div><dt>目前器材狀態</dt><dd>{unitLabel(row.unit_status)}</dd></div>
            <div><dt>租借開始</dt><dd>{time(row.start_at)}</dd></div>
            <div><dt>租借結束</dt><dd>{time(row.end_at)}</dd></div>
            <div><dt>計費期間</dt><dd>{row.rental_hours == null ? `${row.rental_days} 天（舊制）` : `${row.rental_hours} 小時`}</dd></div>
            <div><dt>預約時每日租金</dt><dd>{money(row.daily_rate_at_booking)}</dd></div>
            <div><dt>此件租金</dt><dd>{money(row.rental_amount)}</dd></div>
          </dl>
        </article>)}
        {!booking.rentals.length && <p>沒有租借項目。</p>}
      </section>
      {cancellationReviewable(booking) && <CancellationReview
        key={`${booking.booking_id}-${attempt}`}
        booking={booking}
        identity={identity}
        onDone={(text, kind = 'ok') => {
          setFeedback({ error: kind !== 'ok', text });
          if (kind === 'uncertain') setState({});
          else reload(true);
        }}
      />}
      {booking.status === 'cancel_rejected' && <p className="booking-card">顧客的取消申請已被駁回，預約維持有效，可照常借出。</p>}
      <section className="booking-card">
        <h2>借出／歸還作業</h2>
        {!operation ? <p>目前訂單狀態不符合整筆交接條件。</p> : <>
          <p>{operation === 'checkout' ? '整筆借出，後端將驗證付款、時段及器材狀態。' : '整筆歸還。歸還後非退役器材進入維護，不會直接恢復出租。'}</p>
          {!allowed && <p className="booking-muted">{identity ? '目前沒有這項操作的權限。' : '尚未取得可信的帳號權限資訊，交接操作暫不開放。'}</p>}
          {blocked && <p role="alert" className="booking-error">此訂單有處理中或結果未確認的操作，請重新查詢，不要重送。</p>}
          <form onSubmit={submit}>
            <label className="booking-confirm">
              <input type="checkbox" checked={confirmed} disabled={!allowed || busy || blocked} onChange={e => setConfirmed(e.target.checked)} />
              我已確認整筆器材的實際交接。
            </label>
            <button className="booking-secondary" type="submit" disabled={!allowed || !confirmed || busy || blocked}>
              {busy ? '處理中…' : operation === 'checkout' ? '確認借出' : '確認歸還'}
            </button>
          </form>
        </>}
      </section>
      <BookingEvents key={attempt} bookingId={booking.booking_id} />
    </>}
  </>;
}

// Without a server-confirmed management identity, writes remain disabled.
export default function AdminBookingsPage({ bookingId, identity = null, todayTask, listHash = '#admin/bookings' }) {
  return <section className="my-bookings admin-bookings" aria-label="管理員租借管理">
    <p className="booking-muted">管理作業 · 所有時間皆以台灣時間（UTC+8）顯示</p>
    {bookingId === null ? <BookingList todayTask={todayTask} listHash={listHash} />
      : <BookingDetail bookingId={bookingId} identity={identity} todayTask={todayTask} listHash={listHash} />}
  </section>;
}
