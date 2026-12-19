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

export function myBookingErrorMessage(error, operation = 'read') {
  if (error?.uncertain) return '無法確認取消結果。請先重新查詢訂單，若仍不明確請聯絡管理員；勿重複送出。';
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
  };
  if (operation === 'cancel' && error?.code === 'authentication_unavailable') {
    return '目前帳號驗證服務尚未接通或暫時無法使用，未執行取消。';
  }
  return Object.hasOwn(messages, error?.code) ? messages[error.code] : apiErrorMessage(error);
}
