import { ApiError, requestJson } from './apiClient.js';

export const MAX_QUANTITY = 1000;
const HOUR_MS = 3600000;
const TAIPEI_OFFSET_MS = 8 * 60 * 60 * 1000;
const safeInt = (value, min = 0) => Number.isSafeInteger(value) && value >= min;
const awareTime = value => typeof value === 'string'
  && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));

export function taipeiToIso(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) {
    throw new Error('請輸入有效的租借起訖時間。');
  }
  const ms = Date.parse(value + ':00+08:00');
  if (!Number.isFinite(ms) || new Date(ms + TAIPEI_OFFSET_MS).toISOString().slice(0, 16) !== value) {
    throw new Error('請輸入有效的租借起訖時間。');
  }
  return new Date(ms).toISOString();
}

export function buildRentalItem(equipmentId, start, end, quantity, now = Date.now()) {
  const id = typeof equipmentId === 'string' && /^\d+$/.test(equipmentId)
    ? Number(equipmentId) : equipmentId;
  const count = typeof quantity === 'string' && /^\d+$/.test(quantity)
    ? Number(quantity) : quantity;
  if (!safeInt(id, 1)) throw new Error('器材編號無效或超出瀏覽器可處理範圍。');
  if (!safeInt(count, 1) || count > MAX_QUANTITY) throw new Error('租借數量必須為 1 至 1000 的整數。');
  const start_at = taipeiToIso(start);
  const end_at = taipeiToIso(end);
  if (Date.parse(end_at) <= Date.parse(start_at)) throw new Error('租借結束時間必須晚於開始時間。');
  if (Date.parse(end_at) - Date.parse(start_at) < HOUR_MS) throw new Error('最少租借 1 小時。');
  if (Date.parse(start_at) < now) throw new Error('租借開始時間不能早於現在。');
  return { equipment_id: id, quantity: count, start_at, end_at };
}

function wholeMinute(value) {
  // Date.parse truncates sub-millisecond fractions; reject nonzero seconds explicitly.
  return Date.parse(value) % 60000 === 0
    && /T\d{2}:\d{2}(?::00(?:\.0+)?)?(?:Z|[+-]\d{2}:\d{2})$/.test(value);
}

function rentalHours(start, end) {
  return Math.ceil((Date.parse(end) - Date.parse(start)) / HOUR_MS);
}

export function estimateHourlyPrice(rate, hours, quantity) {
  if (!safeInt(rate) || !safeInt(hours, 1) || !safeInt(quantity, 1) || quantity > MAX_QUANTITY) return null;
  const unit = (BigInt(rate) * BigInt(hours) + 12n) / 24n;
  const total = unit * BigInt(quantity);
  if (total > BigInt(Number.MAX_SAFE_INTEGER)) return null;
  return { rental_hours: hours, estimated_unit_amount: Number(unit), estimated_total_amount: Number(total) };
}

function priceMatches(rate, hours, unit) {
  return safeInt(unit) && estimateHourlyPrice(rate, hours, 1)?.estimated_unit_amount === unit;
}

function cleanItem(item, now = Date.now()) {
  if (!item || !safeInt(item.equipment_id, 1) || !safeInt(item.quantity, 1)
    || item.quantity > MAX_QUANTITY || !awareTime(item.start_at) || !awareTime(item.end_at)
    || !wholeMinute(item.start_at) || !wholeMinute(item.end_at)
    || Date.parse(item.start_at) < now || Date.parse(item.end_at) - Date.parse(item.start_at) < HOUR_MS) {
    throw new ApiError('validation_error');
  }
  const { equipment_id, quantity, start_at, end_at } = item;
  return { equipment_id, quantity, start_at, end_at };
}

export async function getAvailability(item, { signal } = {}) {
  const { equipment_id, quantity, start_at, end_at } = cleanItem(item);
  const query = new URLSearchParams({ start_at, end_at, quantity: String(quantity) });
  const result = await requestJson(`/api/v1/equipment/${equipment_id}/availability?${query}`, { signal });
  if (!result || result.equipment_id !== equipment_id || result.requested_quantity !== quantity
    || !awareTime(result.start_at) || !awareTime(result.end_at)
    || Date.parse(result.start_at) !== Date.parse(start_at)
    || Date.parse(result.end_at) !== Date.parse(end_at)
    || !safeInt(result.total_units) || !safeInt(result.available_quantity)
    || result.available_quantity > result.total_units
    || typeof result.can_rent !== 'boolean' || result.can_rent !== (result.available_quantity >= quantity)
    || !safeInt(result.rental_days, 1) || !safeInt(result.daily_rate)
    || result.rental_hours !== rentalHours(start_at, end_at)
    || result.rental_days !== Math.ceil(result.rental_hours / 24)
    || !priceMatches(result.daily_rate, result.rental_hours, result.estimated_unit_amount)
    || !safeInt(result.estimated_total_amount)
    || BigInt(result.estimated_unit_amount) * BigInt(quantity) !== BigInt(result.estimated_total_amount)) {
    throw new ApiError('invalid_response');
  }
  return result;
}

export async function createBooking(items) {
  if (!Array.isArray(items) || items.length < 1 || items.length > 50) throw new ApiError('validation_error');
  const clean = items.map(item => cleanItem(item));
  if (new Set(clean.map(item => item.equipment_id)).size !== clean.length
    || clean.reduce((sum, item) => sum + item.quantity, 0) > MAX_QUANTITY) {
    throw new ApiError('validation_error');
  }
  const result = await requestJson('/api/v1/bookings', { method: 'POST', body: { items: clean } });
  if (!result || !safeInt(result.booking_id, 1)
    || typeof result.booking_number !== 'string' || !result.booking_number
    || !safeInt(result.total_amount) || typeof result.status !== 'string' || !result.status
    || (result.payment_deadline_at !== null && !awareTime(result.payment_deadline_at))
    || !awareTime(result.created_at) || !Array.isArray(result.rentals)
    || result.rentals.length !== clean.reduce((sum, item) => sum + item.quantity, 0)
    || !result.rentals.every(rental => rental && safeInt(rental.rental_id, 1)
      && safeInt(rental.equipment_id, 1) && safeInt(rental.rental_amount)
      && safeInt(rental.daily_rate_at_booking) && safeInt(rental.rental_days, 1)
      && priceMatches(rental.daily_rate_at_booking, rental.rental_hours, rental.rental_amount)
      && rental.rental_days === Math.ceil(rental.rental_hours / 24)
      && clean.some(item => item.equipment_id === rental.equipment_id
        && rental.rental_hours === rentalHours(item.start_at, item.end_at)))
    || result.rentals.reduce((sum, rental) => sum + BigInt(rental.rental_amount), 0n) !== BigInt(result.total_amount)
    || clean.some(item => result.rentals.filter(rental => rental.equipment_id === item.equipment_id).length !== item.quantity)) {
    throw new ApiError('invalid_response', { uncertain: true });
  }
  return result;
}

const taipeiFormatter = new Intl.DateTimeFormat('zh-TW', {
  timeZone: 'Asia/Taipei', dateStyle: 'medium', timeStyle: 'short',
});
export const formatTaipeiTime = value => awareTime(value) ? taipeiFormatter.format(new Date(value)) : '—';
