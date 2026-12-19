import { ApiError, apiErrorMessage, requestJson } from './apiClient.js';

export const PAGE_SIZE = 20;
const safe = (n, min = 0) => Number.isSafeInteger(n) && n >= min;
const string = value => typeof value === 'string' && value.length > 0;
const date = value => typeof value === 'string'
  && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));

const bookingLabels = {
  pending_payment: '待付款', payment_verifying: '付款驗證中', confirmed: '已確認',
  cancel_requested: '取消申請中', cancel_rejected: '取消申請未通過',
  refunding: '退款處理中', canceled: '已取消', expired: '已過期', completed: '已完成',
};
const rentalLabels = {
  pending: '待付款', confirmed: '已預約', checked_out: '已借出', returned: '已歸還', canceled: '已取消',
};
export const bookingStatusLabel = status => Object.hasOwn(bookingLabels, status) ? bookingLabels[status] : '未知狀態';
export const rentalStatusLabel = status => Object.hasOwn(rentalLabels, status) ? rentalLabels[status] : '未知狀態';
const bookingStatusTones = {
  pending_payment: 'warning', payment_verifying: 'warning', confirmed: 'positive',
  cancel_requested: 'warning', cancel_rejected: 'positive', refunding: 'warning',
  canceled: 'neutral', expired: 'negative', completed: 'positive',
};
const rentalStatusTones = {
  pending: 'warning', confirmed: 'positive', checked_out: 'positive',
  returned: 'positive', canceled: 'negative',
};
export const bookingStatusTone = status => bookingStatusTones[status] ?? 'neutral';
export const rentalStatusTone = status => rentalStatusTones[status] ?? 'neutral';

export function parseBookingId(value) {
  const id = typeof value === 'string' && /^[1-9]\d*$/.test(value) ? Number(value) : value;
  if (!safe(id, 1)) throw new ApiError('invalid_booking_id');
  return id;
}

export function validHeader(row) {
  return row && safe(row.booking_id, 1) && string(row.booking_number)
    && safe(row.total_amount) && string(row.status) && date(row.created_at)
    && (row.payment_deadline_at === null || date(row.payment_deadline_at));
}

function validRental(row) {
  return row && safe(row.rental_id, 1) && safe(row.equipment_id, 1) && string(row.equipment_name)
    && safe(row.daily_rate_at_booking) && safe(row.rental_days, 1) && safe(row.rental_amount)
    && (row.rental_hours === null || safe(row.rental_hours, 1))
    && date(row.start_at) && date(row.end_at) && Date.parse(row.end_at) > Date.parse(row.start_at)
    && string(row.status);
}

export function validDetail(row, id) {
  return validHeader(row) && row.booking_id === id && Array.isArray(row.rentals)
    && row.rentals.every(validRental)
    && new Set(row.rentals.map(rental => rental.rental_id)).size === row.rentals.length;
}

export async function listMyBookings({ limit = PAGE_SIZE, offset = 0, signal } = {}) {
  if (!safe(limit, 1) || limit > 100 || !safe(offset)) throw new ApiError('invalid_pagination');
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const rows = await requestJson(`/api/v1/bookings/me?${query}`, { signal });
  if (!Array.isArray(rows) || rows.length > limit || !rows.every(row => validHeader(row) && safe(row.rental_count)
      && (row.rebook_equipment_id === null || safe(row.rebook_equipment_id, 1))
      && [row.next_pickup_at, row.next_return_at].every(value => value === null || date(value)))
    || new Set(rows.map(row => row.booking_id)).size !== rows.length) throw new ApiError('invalid_response');
  return rows;
}

export async function getMyBooking(value, { signal } = {}) {
  const id = parseBookingId(value);
  const row = await requestJson(`/api/v1/bookings/${id}`, { signal });
  if (!validDetail(row, id)) throw new ApiError('invalid_response');
  return row;
}

// Only the backend determines whether cancellation is allowed, including payment review.
export function cancellationAction(booking) {
  if (!booking?.rentals?.length) return null;
  if (booking.status === 'pending_payment' && booking.rentals.every(row => row.status === 'pending')) return 'cancel';
  if (booking.status === 'confirmed' && booking.rentals.every(row => row.status === 'confirmed')) return 'request';
  return null;
}

const definiteConflicts = new Set([
  'booking_has_no_rentals', 'booking_already_started', 'invalid_rental_status',
  'payment_requires_review', 'booking_not_cancelable',
]);

// Track in-flight and uncertain writes across route changes in this SPA.
const pending = new Set();
const uncertain = new Set();
export const cancellationBlocked = id => pending.has(id) || uncertain.has(id);

export async function cancelMyBooking(value) {
  const id = parseBookingId(value);
  if (cancellationBlocked(id)) throw new ApiError('cancel_blocked', { uncertain: true });
  pending.add(id);
  try {
    const row = await requestJson(`/api/v1/bookings/${id}/cancel`, { method: 'POST' });
    if (!validDetail(row, id) || !['canceled', 'expired', 'cancel_requested'].includes(row.status)) {
      throw new ApiError('invalid_response', { uncertain: true });
    }
    return row;
  } catch (error) {
    if (error instanceof ApiError && (
      (error.status === 404 && error.code === 'booking_not_found')
      || (error.status === 409 && definiteConflicts.has(error.code))
    )) {
      throw new ApiError(error.code, { status: error.status });
    }
    if (error.uncertain) uncertain.add(id);
    throw error;
  } finally {
    pending.delete(id);
  }
}

// Mock gateway: the backend decides whether payment is allowed and runs the
// same confirmation checks as a real provider. Never retry an uncertain write.
export const paymentAction = booking => booking?.status === 'pending_payment'
  && booking.rentals?.length > 0 && booking.rentals.every(row => row.status === 'pending')
  && (booking.payment_deadline_at === null || Date.parse(booking.payment_deadline_at) > Date.now());

const definitePaymentRejections = new Set([
  'booking_not_payable', 'payment_deadline_passed', 'booking_payment_requires_review',
  'reserved_unit_unavailable', 'reserved_unit_conflict', 'reserved_unit_not_found',
  'invalid_rental_status', 'booking_has_no_rentals', 'payment_amount_mismatch',
  'payment_amount_invalid',
]);
const payingNow = new Set();
const payingUncertain = new Set();
export const paymentBlocked = id => payingNow.has(id) || payingUncertain.has(id);

export async function payMyBookingMock(value, outcome) {
  const id = parseBookingId(value);
  if (!['success', 'failure'].includes(outcome)) throw new ApiError('validation_error');
  if (paymentBlocked(id)) throw new ApiError('payment_blocked', { uncertain: true });
  payingNow.add(id);
  try {
    const row = await requestJson(`/api/v1/bookings/${id}/payments/mock`, {
      method: 'POST', body: { outcome },
    });
    const expected = outcome === 'success' ? 'confirmed' : 'pending_payment';
    if (!validDetail(row, id) || row.status !== expected) {
      throw new ApiError('invalid_response', { uncertain: true });
    }
    return row;
  } catch (error) {
    if (error instanceof ApiError && (
      (error.status === 404 && error.code === 'booking_not_found')
      || (error.status === 409 && definitePaymentRejections.has(error.code))
      || (error.status === 503 && error.code === 'payment_unavailable')
      || (error.status === 403 && ['permission_denied', 'account_inactive'].includes(error.code))
    )) {
      throw new ApiError(error.code, { status: error.status });
    }
    if (error.uncertain) payingUncertain.add(id);
    throw error;
  } finally {
    payingNow.delete(id);
  }
}

// ECPay (綠界): the backend signs the checkout form; the browser posts it to
// ECPay. Only ECPay's own checkout hosts are accepted as the form target.
const ECPAY_CHECKOUT_URLS = new Set([
  'https://payment-stage.ecpay.com.tw/Cashier/AioCheckOut/V5',
  'https://payment.ecpay.com.tw/Cashier/AioCheckOut/V5',
]);

export async function getPaymentSettings({ signal } = {}) {
  const data = await requestJson('/api/v1/payments/mode', { signal });
  if (!['mock', 'ecpay', 'disabled'].includes(data?.mode)) throw new ApiError('invalid_response');
  return { mode: data.mode, stage: data.mode === 'ecpay' && data.stage === true };
}

export const getPaymentMode = async options => (await getPaymentSettings(options)).mode;

// ECPay's published stage test card. Shown only when the backend says stage.
export function ecpayTestCard(now = new Date()) {
  return {
    number: '4311952222222222',
    display: '4311-9522-2222-2222',
    cvv: '222',
    expiry: `12/${String((now.getFullYear() + 3) % 100).padStart(2, '0')}`,
  };
}

export async function startEcpayCheckout(value) {
  const id = parseBookingId(value);
  if (paymentBlocked(id)) throw new ApiError('payment_blocked', { uncertain: true });
  payingNow.add(id);
  try {
    const data = await requestJson(`/api/v1/bookings/${id}/payments/ecpay`, { method: 'POST' });
    const fields = data?.fields;
    if (!ECPAY_CHECKOUT_URLS.has(data?.action_url) || !fields || typeof fields !== 'object'
      || !Object.values(fields).every(v => typeof v === 'string')
      || fields.CustomField1 !== String(id) || !/^[0-9A-F]{64}$/.test(fields.CheckMacValue ?? '')) {
      throw new ApiError('invalid_response', { uncertain: true });
    }
    return data;
  } catch (error) {
    if (error instanceof ApiError && (
      (error.status === 404 && error.code === 'booking_not_found')
      || (error.status === 409 && definitePaymentRejections.has(error.code))
      || (error.status === 503 && error.code === 'payment_unavailable')
      || (error.status === 403 && ['permission_denied', 'account_inactive'].includes(error.code))
    )) {
      throw new ApiError(error.code, { status: error.status });
    }
    if (error.uncertain) payingUncertain.add(id);
    throw error;
  } finally {
    payingNow.delete(id);
  }
}

// Navigates away: the browser posts the signed form to ECPay.
export const ECPAY_WINDOW = 'ecpay_checkout';

// Must run synchronously inside the click handler, or popup blockers refuse it.
// Returns null when the popup is blocked; the checkout then uses this tab.
export function openEcpayWindow(win = window) {
  const width = 520;
  const height = 760;
  const left = Math.max(0, Math.round((win.screenX ?? 0) + ((win.outerWidth ?? width) - width) / 2));
  const top = Math.max(0, Math.round((win.screenY ?? 0) + ((win.outerHeight ?? height) - height) / 2));
  let popup = null;
  try {
    popup = win.open('', ECPAY_WINDOW, `popup,width=${width},height=${height},left=${left},top=${top}`);
  } catch {
    popup = null;
  }
  if (!popup) return null;
  try {
    popup.document.title = '前往綠界付款';
    popup.document.body.textContent = '正在前往綠界付款頁面…';
  } catch {
    // An old checkout window may still show ECPay (other origin): it is reused.
  }
  return popup;
}

// The popup came back to our site (ECPay「返回商店」): tell the booking page and close.
export function notifyEcpayOpener(bookingId, win = window) {
  if (win.name !== ECPAY_WINDOW || !win.opener || win.opener.closed) return false;
  try {
    win.opener.postMessage({ type: 'ecpay-returned', bookingId }, win.location.origin);
  } catch {
    return false;
  }
  win.close();
  return true;
}

export function submitEcpayForm({ action_url: action, fields }, doc = document, target) {
  const form = doc.createElement('form');
  form.method = 'POST';
  form.action = action;
  if (target) form.target = target;
  form.acceptCharset = 'UTF-8';
  form.hidden = true;
  for (const [name, value] of Object.entries(fields)) {
    const input = doc.createElement('input');
    input.type = 'hidden';
    input.name = name;
    input.value = value;
    form.appendChild(input);
  }
  doc.body.appendChild(form);
  form.submit();
  form.remove();
}

export async function abandonEcpayPayment(value, { signal } = {}) {
  const id = parseBookingId(value);
  const row = await requestJson(`/api/v1/bookings/${id}/payments/ecpay/abandon`, { method: 'POST', signal });
  if (!validDetail(row, id)) throw new ApiError('invalid_response');
  return row;
}

export async function refreshEcpayPayment(value, { signal } = {}) {
  const id = parseBookingId(value);
  const row = await requestJson(`/api/v1/bookings/${id}/payments/ecpay/refresh`, { method: 'POST', signal });
  if (!validDetail(row, id)) throw new ApiError('invalid_response');
  return row;
}

export function myBookingErrorMessage(error, operation = 'read') {
  if (error?.uncertain) {
    return operation === 'pay'
      ? '無法確認付款結果。請先重新查詢訂單，若仍不明確請聯絡管理員；勿重複付款。'
      : '無法確認取消結果。請先重新查詢訂單，若仍不明確請聯絡管理員；勿重複送出。';
  }
  const messages = {
    authentication_unavailable: '目前帳號驗證服務尚未接通或暫時無法使用，無法存取預約。',
    booking_not_found: '找不到這筆預約，或你沒有存取權限。',
    invalid_booking_id: '預約編號格式不正確。',
    invalid_pagination: '分頁參數不正確。',
    booking_already_started: '已借出或已歸還的預約不能取消。',
    booking_not_cancelable: '目前的預約狀態不允許取消。',
    invalid_rental_status: '租借項目狀態已有變動，無法取消。',
    booking_has_no_rentals: '此預約沒有可取消的租借項目。',
    payment_requires_review: '付款紀錄需要核對，暫時不能取消。請聯絡管理員。',
    payment_unavailable: '目前未啟用付款服務。',
    booking_not_payable: '目前的預約狀態不允許付款，請重新查詢。',
    payment_deadline_passed: '付款期限已過，請重新預約。',
    booking_payment_requires_review: '此預約已有付款紀錄需要核對，請聯絡管理員。',
    reserved_unit_unavailable: '預約的器材目前無法使用，付款未完成，請聯絡管理員。',
    reserved_unit_conflict: '預約的器材與其他租借衝突，付款未完成，請聯絡管理員。',
    reserved_unit_not_found: '預約的器材資料異常，付款未完成，請聯絡管理員。',
    payment_amount_mismatch: '付款金額與訂單不符，付款未完成，請聯絡管理員。',
    payment_amount_invalid: '這筆訂單的金額無法使用線上付款，請聯絡管理員。',
    payment_not_in_progress: '這筆預約目前沒有進行中的綠界付款，請重新查詢訂單。',
    payment_query_unavailable: '暫時無法向綠界查詢付款結果，請稍後再試。',
  };
  if (operation === 'cancel' && error?.code === 'authentication_unavailable') {
    return '目前帳號驗證服務尚未接通或暫時無法使用，未執行取消。';
  }
  return Object.hasOwn(messages, error?.code) ? messages[error.code] : apiErrorMessage(error);
}
