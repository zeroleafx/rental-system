import { ApiError, apiErrorMessage, requestJson } from './apiClient.js';
import { PAGE_SIZE } from './myBookingsApi.js';

const base = '/api/v1/equipment-units';
export const UNIT_STATUSES = Object.freeze(['available', 'maintenance', 'retired']);
const statuses = { available: '可供分配', maintenance: '維護中', retired: '已退役' };
export const unitStatusLabel = value => Object.hasOwn(statuses, value) ? statuses[value] : '未知狀態';
const safe = (n, min = 0) => Number.isSafeInteger(n) && n >= min;
const text = (value, max) => typeof value === 'string' && [...value].length <= max;
const tag = value => text(value, 100) && value.trim().length > 0;
const date = value => typeof value === 'string' && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(value)
  && Number.isFinite(Date.parse(value));

function integer(value, min, code) {
  const n = typeof value === 'string' && /^(0|[1-9]\d*)$/.test(value) ? Number(value) : value;
  if (!safe(n, min)) throw new ApiError(code);
  return n;
}

export const parseUnitId = value => integer(value, 1, 'invalid_unit_id');
const parseEquipmentId = value => integer(value, 1, 'invalid_equipment_id');
const validUnit = row => row && safe(row.unit_id, 1) && safe(row.equipment_id, 1)
  && tag(row.asset_tag) && UNIT_STATUSES.includes(row.unit_status);
const uniqueRows = (rows, validate, key) => Array.isArray(rows) && rows.every(validate)
  && new Set(rows.map(row => row[key])).size === rows.length;
const nullableInt = (value, min) => value === null || safe(value, min);
const validInspection = (row, id) => row && safe(row.inspection_id, 1) && row.unit_id === id
  && nullableInt(row.rental_id, 1) && safe(row.inspector_id, 1) && date(row.inspected_at)
  && ['passed', 'failed'].includes(row.inspection_result) && safe(row.damage_level) && row.damage_level <= 3
  && (row.notes === null || text(row.notes, 2000))
  && nullableInt(row.usage_days_since_service, 0)
  && (row.maintenance_cycle === undefined || nullableInt(row.maintenance_cycle, 1));

export async function listEquipmentUnits({ equipmentId = '', status = '', signal } = {}) {
  const query = new URLSearchParams();
  const equipment = equipmentId === '' ? null : parseEquipmentId(equipmentId);
  if (equipment !== null) query.set('equipment_id', String(equipment));
  if (status !== '') {
    if (!UNIT_STATUSES.includes(status)) throw new ApiError('invalid_unit_status');
    query.set('unit_status', status);
  }
  const rows = await requestJson(query.size ? `${base}?${query}` : base, { signal });
  if (!uniqueRows(rows, row => validUnit(row)
    && (equipment === null || row.equipment_id === equipment)
    && (!status || row.unit_status === status), 'unit_id')) throw new ApiError('invalid_response');
  return rows;
}

export async function getEquipmentUnit(value, { signal } = {}) {
  const id = parseUnitId(value);
  const row = await requestJson(`${base}/${id}`, { signal });
  if (!validUnit(row) || row.unit_id !== id) throw new ApiError('invalid_response');
  return row;
}

export async function listInspections(value, { limit = PAGE_SIZE, offset = 0, signal } = {}) {
  const id = parseUnitId(value);
  if (!safe(limit, 1) || limit > 100 || !safe(offset)) throw new ApiError('invalid_pagination');
  const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  const rows = await requestJson(`${base}/${id}/inspections?${query}`, { signal });
  if (!uniqueRows(rows, row => validInspection(row, id), 'inspection_id') || rows.length > limit) {
    throw new ApiError('invalid_response');
  }
  // API promises newest first; reject a misordered list instead of using an older pass.
  for (let i = 1; i < rows.length; i += 1) {
    const previous = rows[i - 1], current = rows[i];
    const delta = Date.parse(previous.inspected_at) - Date.parse(current.inspected_at);
    // JavaScript dates lose sub-millisecond precision; compare equal-time IDs
    // only when the original timestamp strings are identical.
    if (delta < 0 || (previous.inspected_at === current.inspected_at && previous.inspection_id <= current.inspection_id)) {
      throw new ApiError('invalid_response');
    }
  }
  return rows;
}

export function hasEquipmentPermission(identity, permission) {
  if (!['manage_equipment', 'update_equipment'].includes(permission) || identity?.is_active !== true) return false;
  return identity.role === 'Owner' || (identity.role === 'Admin'
    && Array.isArray(identity.permissions) && identity.permissions.includes(permission));
}

export function statusChoices(status) {
  if (status === 'available') return ['maintenance', 'retired'];
  if (status === 'maintenance') return ['retired'];
  return [];
}

export function mayRequestRelease(unit, latest) {
  return unit?.unit_status === 'maintenance' && latest?.unit_id === unit.unit_id
    && latest.inspection_result === 'passed' && [0, 1].includes(latest.damage_level)
    && safe(latest.maintenance_cycle, 1);
}

export function buildInspection(fields) {
  if (!fields || !['passed', 'failed'].includes(fields.inspection_result)) throw new ApiError('invalid_inspection');
  const damage = integer(fields.damage_level, 0, 'invalid_inspection');
  if (damage > 3 || (fields.inspection_result === 'passed' && damage > 1)) throw new ApiError('invalid_inspection');
  const rental = fields.rental_id === '' || fields.rental_id == null ? null : integer(fields.rental_id, 1, 'invalid_inspection');
  const usage = fields.usage_days_since_service === '' || fields.usage_days_since_service == null
    ? null : integer(fields.usage_days_since_service, 0, 'invalid_inspection');
  const notes = fields.notes == null ? null : fields.notes;
  if (notes !== null && (typeof notes !== 'string' || !text(notes.trim(), 2000))) throw new ApiError('invalid_inspection');
  return { rental_id: rental, inspection_result: fields.inspection_result, damage_level: damage,
    notes: notes?.trim() || null, usage_days_since_service: usage };
}

const pending = new Set(), uncertain = new Set();
const unitKey = id => `unit:${id}`;
const assetKey = value => `asset:${value.trim()}`;
export const unitWriteBlocked = id => pending.has(unitKey(id)) || uncertain.has(unitKey(id));
export const creationBlocked = value => typeof value === 'string' && (pending.has(assetKey(value)) || uncertain.has(assetKey(value)));

const conflicts = new Set([
  'duplicate_asset_tag', 'equipment_unit_has_active_rentals', 'equipment_unit_retired',
  'inspection_required', 'equipment_unit_not_in_maintenance', 'equipment_unit_checked_out',
  'inspection_rental_unit_mismatch', 'rental_not_returned', 'invalid_maintenance_cycle',
  'invalid_maintenance_time', 'invalid_inspection_time', 'inspection_cycle_mismatch',
  'inspection_not_passed', 'stale_inspection', 'equipment_damage_not_acceptable',
  'maintenance_cycle_overflow', 'invalid_equipment_unit_status',
]);
const notFound = new Set(['equipment_not_found', 'equipment_unit_not_found', 'rental_not_found']);

async function write(key, identity, permission, path, options, validate) {
  if (!hasEquipmentPermission(identity, permission)) throw new ApiError('permission_denied', { status: 403 });
  if (pending.has(key) || uncertain.has(key)) throw new ApiError('operation_blocked', { uncertain: true });
  pending.add(key);
  try {
    const row = await requestJson(path, options);
    if (!validate(row)) throw new ApiError('invalid_response', { uncertain: true });
    return row;
  } catch (error) {
    if (error instanceof ApiError && ((error.status === 404 && notFound.has(error.code))
      || (error.status === 409 && conflicts.has(error.code)))) {
      throw new ApiError(error.code, { status: error.status });
    }
    if (error?.uncertain) uncertain.add(key);
    throw error;
  } finally {
    pending.delete(key);
  }
}

export async function createEquipmentUnit(fields, identity) {
  const equipment_id = parseEquipmentId(fields?.equipment_id);
  if (typeof fields?.asset_tag !== 'string' || !tag(fields.asset_tag.trim())) throw new ApiError('invalid_asset_tag');
  const asset_tag = fields.asset_tag.trim();
  return write(assetKey(asset_tag), identity, 'manage_equipment', base,
    { method: 'POST', body: { equipment_id, asset_tag } },
    row => validUnit(row) && row.equipment_id === equipment_id && row.asset_tag === asset_tag && row.unit_status === 'available');
}

export async function changeUnitStatus(unit, target, identity) {
  const id = parseUnitId(unit?.unit_id);
  if (!statusChoices(unit.unit_status).includes(target)) throw new ApiError('invalid_status_transition');
  return write(unitKey(id), identity, 'update_equipment', `${base}/${id}/status`,
    { method: 'PATCH', body: { unit_status: target } },
    row => validUnit(row) && row.unit_id === id && row.equipment_id === unit.equipment_id && row.asset_tag === unit.asset_tag && row.unit_status === target);
}

export async function createInspection(unit, fields, identity) {
  const id = parseUnitId(unit?.unit_id);
  if (unit.unit_status !== 'maintenance') throw new ApiError('invalid_status_transition');
  const body = buildInspection(fields);
  return write(unitKey(id), identity, 'update_equipment', `${base}/${id}/inspections`,
    { method: 'POST', body },
    row => validInspection(row, id) && safe(row.maintenance_cycle, 1)
      && row.rental_id === body.rental_id && row.damage_level === body.damage_level
      && row.inspection_result === body.inspection_result && row.notes === body.notes
      && row.usage_days_since_service === body.usage_days_since_service);
}

export async function releaseEquipmentUnit(unit, latest, identity) {
  const id = parseUnitId(unit?.unit_id);
  if (!mayRequestRelease(unit, latest)) throw new ApiError('inspection_required');
  // The backend chooses and verifies the latest current-cycle inspection.
  return write(unitKey(id), identity, 'update_equipment', `${base}/${id}/release`, { method: 'POST' },
    row => validUnit(row) && row.unit_id === id && row.equipment_id === unit.equipment_id && row.asset_tag === unit.asset_tag && row.unit_status === 'available');
}

export function equipmentUnitErrorMessage(error) {
  if (error?.uncertain) return '無法確認操作結果，請先重新查詢器材及檢查紀錄並核對，勿重複送出。';
  const messages = {
    authentication_required: '請先登入有管理權限的帳號。',
    authentication_unavailable: '目前帳號驗證服務尚未接通或暫時無法使用，無法存取管理資料。',
    permission_denied: '目前帳號沒有此器材管理權限。',
    invalid_unit_id: '實體器材 ID 格式不正確。',
    invalid_equipment_id: '器材型號 ID 格式不正確。',
    invalid_unit_status: '器材狀態不正確。',
    invalid_status_transition: '目前器材狀態不允許此操作。',
    invalid_asset_tag: '資產編號必須為 1 至 100 個字元。',
    invalid_inspection: '檢查欄位格式不符，通過僅允許損壞程度 0 或 1。',
    invalid_pagination: '分頁參數不正確。',
    duplicate_asset_tag: '此實體器材編號已存在。',
    equipment_unit_not_found: '找不到指定的實體器材。',
    equipment_not_found: '找不到對應的器材型號。',
    rental_not_found: '找不到指定的租借紀錄。',
    equipment_unit_has_active_rentals: '此器材仍有未完成租借，不可變更狀態。',
    equipment_unit_retired: '已退役器材不能重新啟用。',
    equipment_unit_checked_out: '器材尚未歸還，不能檢查或恢復出租。',
    equipment_unit_not_in_maintenance: '器材必須處於維護中。',
    inspection_required: '必須完成有效的本次維護檢查。',
    inspection_rental_unit_mismatch: '租借紀錄不屬於此器材。',
    rental_not_returned: '指定的租借紀錄尚未歸還。',
    inspection_cycle_mismatch: '最新檢查不是本次維護週期。',
    inspection_not_passed: '最新檢查未通過。',
    stale_inspection: '檢查早於本次維護開始時間。',
    equipment_damage_not_acceptable: '損壞程度不符合出租條件。',
    invalid_maintenance_cycle: '維護週期資料不正確。',
    invalid_maintenance_time: '維護時間資料不正確。',
    invalid_inspection_time: '檢查時間不符合維護週期。',
    maintenance_cycle_overflow: '維護週期已達系統上限。',
    invalid_equipment_unit_status: '器材狀態不允許進入維護。',
  };
  return Object.hasOwn(messages, error?.code) ? messages[error.code] : apiErrorMessage(error);
}
