import { ApiError, apiErrorMessage, requestJson } from './apiClient.js';
import { parseBookingId, validHeader, validDetail, PAGE_SIZE } from './myBookingsApi.js';

export const BOOKING_STATUSES = Object.freeze([
  'pending_payment', 'payment_verifying', 'confirmed', 'cancel_requested',
  'cancel_rejected', 'refunding', 'canceled', 'expired', 'completed',
]);
const safe = (value, min = 0) => Number.isSafeInteger(value) && value >= min;
const string = value => typeof value === 'string' && value.length > 0;
const date = value => typeof value === 'string'
  && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));
const adminHeader = row => validHeader(row) && safe(row.user_id, 1) && string(row.username);
const adminRental = row => safe(row.unit_id, 1) && string(row.asset_tag) && string(row.unit_status);
const validRows = (rows, limit, valid, key) => Array.isArray(rows) && rows.length <= limit
  && rows.every(valid) && new Set(rows.map(row => row[key])).size === rows.length;
const path = '/api/v1/admin/bookings';

function pagination(limit, offset) {
  if (!safe(limit, 1) || limit > 100 || !safe(offset)) throw new ApiError('invalid_pagination');
  return new URLSearchParams({ limit: String(limit), offset: String(offset) });
}

export async function listAdminBookings({
  limit = PAGE_SIZE, offset = 0, status = '', keyword = '', todayTask, signal,
} = {}) {
  const query = pagination(limit, offset);
  if (status !== '' && !BOOKING_STATUSES.includes(status)) throw new ApiError('invalid_booking_status');
  if (typeof keyword !== 'string' || [...keyword.trim()].length > 100) throw new ApiError('invalid_keyword');
  if (todayTask !== undefined && !['pickup', 'return'].includes(todayTask)) throw new ApiError('validation_error');
  if (todayTask) query.set('today_task', todayTask);
  if (status) query.set('booking_status', status);
  if (keyword.trim()) query.set('keyword', keyword.trim());
  const rows = await requestJson(`${path}?${query}`, { signal });
  if (!validRows(rows, limit, row => adminHeader(row) && safe(row.rental_count)
    && (!todayTask || date(row.task_scheduled_at)), 'booking_id')) {
    throw new ApiError('invalid_response');
  }
  return rows;
}

export async function getAdminBooking(value, { signal } = {}) {
  const id = parseBookingId(value);
  const row = await requestJson(`${path}/${id}`, { signal });
  if (!validDetail(row, id) || !adminHeader(row) || !row.rentals.every(adminRental)) {
    throw new ApiError('invalid_response');
  }
  return row;
}

export async function listBookingEvents(value, { limit = PAGE_SIZE, offset = 0, signal } = {}) {
  const id = parseBookingId(value);
  const query = pagination(limit, offset);
  const rows = await requestJson(`${path}/${id}/events?${query}`, { signal });
  const valid = row => row && safe(row.event_id, 1) && safe(row.rental_id, 1)
    && row.booking_id === id && safe(row.unit_id, 1) && string(row.asset_tag)
    && string(row.event_type) && date(row.occurred_at)
    && (row.notes === null || row.notes === undefined || typeof row.notes === 'string');
  if (!validRows(rows, limit, valid, 'event_id')) throw new ApiError('invalid_response');
  return rows;
}

// A successful GET is not proof of write permission. The trusted session
// adapter supplies this normalized capability snapshot.
export function hasRentalPermission(identity, permission) {
  if (!['checkout_rentals', 'return_rentals', 'cancel_rentals'].includes(permission)) return false;
  if (identity?.is_active !== true) return false;
  if (identity.role === 'Owner') return true;
  return identity.role === 'Admin' && Array.isArray(identity.permissions)
    && identity.permissions.includes(permission);
}

// These are presentation hints, not payment/time/availability authorization.
// A rejected cancellation keeps the booking, so it is handed over like a confirmed one.
const HANDOVER_STATUSES = ['confirmed', 'cancel_rejected'];

export function rentalOperation(booking) {
  if (!HANDOVER_STATUSES.includes(booking?.status) || !booking.rentals?.length) return null;
  if (booking.rentals.every(row => row.status === 'confirmed' && row.unit_status === 'available')) return 'checkout';
  if (booking.rentals.every(row => row.status === 'checked_out')) return 'return';
  return null;
}

const pending = new Set();
const uncertain = new Set();
export const adminWriteBlocked = id => pending.has(id) || uncertain.has(id);
const definiteConflicts = new Set([
  'booking_has_no_rentals', 'booking_not_checkoutable', 'booking_not_returnable',
  'booking_payment_not_verified', 'booking_payment_requires_review', 'invalid_booking_payment',
  'invalid_rental_status', 'rental_not_started', 'rental_period_ended', 'reserved_unit_conflict',
  'reserved_unit_not_found', 'reserved_unit_unavailable', 'equipment_unit_not_returned',
  'duplicate_reserved_unit', 'invalid_maintenance_cycle', 'invalid_maintenance_time',
  'maintenance_cycle_overflow', 'invalid_equipment_unit_status',
]);

export async function performRentalOperation(value, operation, identity) {
  const id = parseBookingId(value);
  if (!['checkout', 'return'].includes(operation)) throw new ApiError('invalid_operation');
  if (!hasRentalPermission(identity, operation === 'checkout' ? 'checkout_rentals' : 'return_rentals')) {
    throw new ApiError('permission_denied', { status: 403 });
  }
  if (adminWriteBlocked(id)) throw new ApiError('operation_blocked', { uncertain: true });
  pending.add(id);
  try {
    const row = await requestJson(`${path}/${id}/${operation}`, { method: 'POST' });
    const expected = operation === 'checkout' ? [HANDOVER_STATUSES, 'checked_out'] : [['completed'], 'returned'];
    if (!validDetail(row, id) || !expected[0].includes(row.status) || !row.rentals.length
      || !row.rentals.every(rental => rental.status === expected[1])) {
      throw new ApiError('invalid_response', { uncertain: true });
    }
    return row;
  } catch (error) {
    if (error instanceof ApiError && ((error.status === 404 && error.code === 'booking_not_found')
      || (error.status === 409 && definiteConflicts.has(error.code)))) {
      throw new ApiError(error.code, { status: error.status });
    }
    if (error?.uncertain) uncertain.add(id);
    throw error;
  } finally {
    pending.delete(id);
  }
}

// refunding: an ECPay refund whose outcome was unknown; approving again retries it.
export const cancellationReviewable = booking => ['cancel_requested', 'refunding'].includes(booking?.status)
  && booking.rentals?.length > 0 && booking.rentals.every(row => row.status === 'confirmed');

const definiteReviewConflicts = new Set([
  'booking_not_reviewable', 'booking_has_no_rentals', 'invalid_rental_status',
  'booking_payment_requires_review', 'booking_payment_not_verified', 'invalid_booking_payment',
  'refund_unavailable', 'refund_failed',
]);

export async function reviewCancellation(value, decision, identity) {
  const id = parseBookingId(value);
  if (!['approve', 'reject'].includes(decision)) throw new ApiError('invalid_operation');
  if (!hasRentalPermission(identity, 'cancel_rentals')) throw new ApiError('permission_denied', { status: 403 });
  if (adminWriteBlocked(id)) throw new ApiError('operation_blocked', { uncertain: true });
  pending.add(id);
  try {
    const row = await requestJson(`${path}/${id}/cancellation`, { method: 'POST', body: { decision } });
    const [status, rentalStatus] = decision === 'approve' ? ['canceled', 'canceled'] : ['cancel_rejected', 'confirmed'];
    if (!validDetail(row, id) || row.status !== status || !row.rentals.length
      || !row.rentals.every(rental => rental.status === rentalStatus)) {
      throw new ApiError('invalid_response', { uncertain: true });
    }
    return row;
  } catch (error) {
    if (error instanceof ApiError && ((error.status === 404 && error.code === 'booking_not_found')
      || (error.status === 409 && definiteReviewConflicts.has(error.code))
      // The booking is left as refunding and approving again retries safely.
      || (error.status === 503 && error.code === 'refund_uncertain'))) {
      throw new ApiError(error.code, { status: error.status, detail: error.detail });
    }
    if (error?.uncertain) uncertain.add(id);
    throw error;
  } finally {
    pending.delete(id);
  }
}

export function adminBookingErrorMessage(error) {
  if (error?.code === 'refund_failed' && error.detail) return error.detail;
  if (error?.uncertain) return '無法確認交接結果，請重新查詢明細與事件並交由管理員核對，勿重複送出。';
  const messages = {
    authentication_required: '請先登入有管理權限的帳號。',
    authentication_unavailable: '目前帳號驗證服務尚未接通或暫時無法使用，無法存取管理資料。',
    permission_denied: '目前帳號沒有此管理權限。',
    booking_not_found: '找不到這筆租借訂單。',
    invalid_booking_id: '預約編號格式不正確。',
    invalid_booking_status: '無效的預約狀態。',
    invalid_keyword: '搜尋關鍵字不得超過 100 個字元。',
    invalid_pagination: '分頁參數不正確。',
    invalid_operation: '無效的租借操作。',
    booking_has_no_rentals: '此訂單沒有租借項目。',
    booking_not_checkoutable: '此訂單目前不能借出。',
    booking_not_returnable: '此訂單目前不能歸還。',
    booking_payment_not_verified: '付款尚未完成有效確認。',
    booking_payment_requires_review: '付款紀錄需要核對。',
    invalid_booking_payment: '付款紀錄不完整或金額不一致。',
    invalid_rental_status: '租借項目狀態不符，請重新查詢。',
    rental_not_started: '尚未到達租借開始時間。',
    rental_period_ended: '租借時段已經結束。',
    reserved_unit_conflict: '實體器材有其他有效租借衝突。',
    reserved_unit_not_found: '找不到訂單分配的實體器材。',
    reserved_unit_unavailable: '訂單分配的器材目前不可使用。',
    equipment_unit_not_returned: '器材仍有未歸還紀錄。',
    duplicate_reserved_unit: '訂單內有重複分配器材。',
    maintenance_cycle_overflow: '器材維護週期已達上限。',
    invalid_maintenance_cycle: '維護週期資料不正確。',
    invalid_maintenance_time: '維護時間資料不正確。',
    invalid_equipment_unit_status: '器材狀態不允許進入維護。',
    booking_not_reviewable: '這筆訂單目前不是取消申請中，請重新查詢。',
    refund_unavailable: '此付款方式尚不支援自動退款，請人工處理退款。',
    refund_failed: '綠界拒絕退款，訂單維持取消申請中。',
    refund_uncertain: '無法確認綠界退款結果，訂單維持退款處理中，請稍後再按一次核准重試。',
  };
  return Object.hasOwn(messages, error?.code) ? messages[error.code] : apiErrorMessage(error);
}
