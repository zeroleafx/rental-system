import { ApiError, requestJson } from './apiClient.js';
import { parseUnitId, UNIT_STATUSES, validMaintenanceMetadata, taipeiSecondsInput } from './equipmentUnitsApi.js';

const base = '/api/v1';
export const PAGE_SIZE = 20;
export const ALERT_TYPES = Object.freeze({
  overlap: '租借時段重疊', overdue: '逾期未還', damage: '器材損耗', service_due: '超過保養門檻',
});
export const ALERT_STATUSES = Object.freeze({ open: '待處理', investigating: '處理中', resolved: '已解決' });
const alertStatusTones = { open: 'negative', investigating: 'warning', resolved: 'positive' };
export const alertStatusTone = status => alertStatusTones[status] ?? 'neutral';
export const LEVELS = Object.freeze({ low: '低', medium: '中', high: '高' });
const transitions = { open: ['investigating', 'resolved'], investigating: ['resolved'], resolved: [] };
export const alertChoices = status => Object.hasOwn(transitions, status) ? [...transitions[status]] : [];
const integer = (n, min = 0, max = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(n) && n >= min && n <= max;
const nullable = (n, min = 0, max = Number.MAX_SAFE_INTEGER) => n === null || integer(n, min, max);
const text = (v, max = Infinity) => typeof v === 'string' && [...v].length <= max;
const date = v => typeof v === 'string' && /T.*(?:Z|[+-]\d{2}:\d{2})$/.test(v) && Number.isFinite(Date.parse(v));
const categoryValid = v => text(v, 100) && v.trim().length > 0;
const stringArray = v => Array.isArray(v) && v.every(x => text(x) && x.length > 0);

export function hasRiskPermission(session, action = 'read') {
  if (!['read', 'manage', 'record', 'inventory'].includes(action) || session?.status !== 'authenticated') return false;
  if (session.role === 'Owner') return true;
  if (session.role !== 'Admin' || !Array.isArray(session.permissions)) return false;
  const grants = session.permissions;
  if (!grants.includes('view_risks')) return false;
  if (action === 'read') return true;
  if (action === 'inventory') return grants.includes('view_products_inventory');
  if (!grants.includes('manage_risks')) return false;
  return action === 'manage' || (grants.includes('view_products_inventory') && grants.includes('update_equipment'));
}

const alertValid = row => row && integer(row.alert_id, 1) && nullable(row.unit_id, 1)
  && nullable(row.rental_id, 1) && (row.unit_id !== null || row.rental_id !== null)
  && Object.hasOwn(ALERT_TYPES, row.alert_type) && Object.hasOwn(ALERT_STATUSES, row.status)
  && text(row.severity, 30) && row.severity.length > 0 && text(row.message) && date(row.created_at);
const policyValid = row => row && categoryValid(row.category) && integer(row.calendar_days, 1, 36500)
  && integer(row.usage_days, 1, 36500) && integer(row.updated_by, 1) && date(row.updated_at);
const recordValid = (row, id) => row && integer(row.maintenance_id, 1) && row.unit_id === id
  && integer(row.performed_by, 1) && date(row.serviced_at) && date(row.created_at)
  && (row.notes === null || text(row.notes, 2000));

function validatePage(data, key, valid, limit, cursor) {
  if (!data || !Array.isArray(data.items) || data.items.length > limit
      || !data.items.every(valid) || !nullable(data.next_cursor, 1)) throw new ApiError('invalid_response');
  let previous = cursor ?? Infinity;
  for (const row of data.items) {
    if (row[key] >= previous) throw new ApiError('invalid_response');
    previous = row[key];
  }
  if (data.next_cursor !== null && (data.items.length !== limit || data.next_cursor !== previous)) {
    throw new ApiError('invalid_response');
  }
  return data;
}

function pageQuery(limit, cursor) {
  if (!integer(limit, 1, 100) || !nullable(cursor, 1)) throw new ApiError('invalid_pagination');
  const q = new URLSearchParams({ limit: String(limit) });
  if (cursor !== null) q.set('cursor', String(cursor));
  return q;
}

export async function listAlerts({ status = '', type = '', severity = '', unresolved = false, unitId = null, limit = PAGE_SIZE, cursor = null, signal } = {}) {
  const q = pageQuery(limit, cursor);
  if (unresolved) q.set('unresolved', 'true');
  const unit = unitId === null ? null : parseUnitId(unitId);
  if (unit !== null) q.set('unit_id', String(unit));
  if (status) {
    if (!Object.hasOwn(ALERT_STATUSES, status)) throw new ApiError('validation_error');
    q.set('status', status);
  }
  if (type) {
    if (!Object.hasOwn(ALERT_TYPES, type)) throw new ApiError('validation_error');
    q.set('alert_type', type);
  }
  if (severity !== '') {
    if (typeof severity !== 'string' || !Object.hasOwn(LEVELS, severity)) throw new ApiError('validation_error');
    q.set('severity', severity);
  }
  const data = await requestJson(base + '/alerts?' + q, { signal });
  if (unresolved && (!integer(data?.total) || data.total < (data.items?.length ?? 0))) {
    throw new ApiError('invalid_response');
  }
  return validatePage(data, 'alert_id', row => alertValid(row)
    && (!unresolved || row.status === 'open' || row.status === 'investigating')
    && (unit === null || row.unit_id === unit)
    && (!status || row.status === status) && (!type || row.alert_type === type)
    && (!severity || row.severity === severity), limit, cursor);
}

// Next action for one unit, derived from stored records only. The backend still
// validates every write, so a wrong hint can never release a unit.
export function unitStage(unit, inspections, assessment) {
  if (unit.unit_status !== 'maintenance') return unit.unit_status;
  const serviced = assessment.last_serviced_at === null ? -Infinity : Date.parse(assessment.last_serviced_at);
  const since = inspections.filter(row => Date.parse(row.inspected_at) >= serviced);
  const current = since.filter(row => row.maintenance_cycle === unit.maintenance_cycle);
  if (!current.length) {
    return serviced >= Date.parse(unit.maintenance_started_at) ? 'reinspect' : 'inspect';
  }
  if (current[0].inspection_result === 'failed' || since.some(row => row.damage_level >= 2)
      || assessment.service_due) return 'service';
  return 'release';
}

const equipmentPolicyValid = row => row && integer(row.equipment_id, 1)
  && text(row.name, 200) && categoryValid(row.category)
  && (row.policy === null || (policyValid(row.policy) && row.policy.category === row.category));

export async function listPolicies({ signal } = {}) {
  const data = await requestJson(base + '/equipment-maintenance-policies', { signal });
  if (!Array.isArray(data) || !data.every(equipmentPolicyValid)
      || new Set(data.map(row => row.equipment_id)).size !== data.length) throw new ApiError('invalid_response');
  return data;
}

export async function listMaintenanceRecords(value, { limit = PAGE_SIZE, cursor = null, signal } = {}) {
  const id = parseUnitId(value);
  const q = pageQuery(limit, cursor);
  const data = await requestJson(base + '/equipment-units/' + id + '/maintenance-records?' + q, { signal });
  return validatePage(data, 'maintenance_id', row => recordValid(row, id), limit, cursor);
}

export async function getRiskAssessment(value, { signal } = {}) {
  const id = parseUnitId(value);
  const row = await requestJson(base + '/equipment-units/' + id + '/risk-assessment', { signal });
  if (!row || row.unit_id !== id || !categoryValid(row.category) || !text(row.equipment_name, 200) || !text(row.asset_tag, 100)
      || !UNIT_STATUSES.includes(row.unit_status)
      || !date(row.as_of) || !validMaintenanceMetadata(row) || !nullable(row.maintenance_id, 1)
      || (row.last_serviced_at !== null && !date(row.last_serviced_at))
      || (row.maintenance_id === null) !== (row.last_serviced_at === null)
      || !nullable(row.calendar_days_since_service) || !nullable(row.usage_days_since_service)
      || !nullable(row.recent_damage, 0, 3) || !nullable(row.historical_max_damage, 0, 3)
      || (row.policy !== null && (!policyValid(row.policy) || row.policy.category !== row.category))
      || (row.level !== null && !Object.hasOwn(LEVELS, row.level))
      || !stringArray(row.reasons) || !stringArray(row.missing)
      || (row.missing.length > 0 && row.level !== null)
      || typeof row.service_due !== 'boolean' || !text(row.recommendation) || !row.recommendation.trim()) {
    throw new ApiError('invalid_response');
  }
  return row;
}

function days(value) {
  const n = typeof value === 'string' && /^[1-9]\d*$/.test(value) ? Number(value) : value;
  if (!integer(n, 1, 36500)) throw new ApiError('invalid_policy');
  return n;
}

export function buildPolicy(fields) {
  return { calendar_days: days(fields?.calendar_days), usage_days: days(fields?.usage_days) };
}

// Use a fresh assessment rather than the browser clock. This is a suggestion, not a write.
export function maintenanceReferenceInput(current, latest) {
  if (!current || !latest || current.unit_id !== latest.unit_id
      || current.unit_status !== 'maintenance' || latest.unit_status !== 'maintenance'
      || !integer(current.maintenance_cycle, 1) || current.maintenance_cycle !== latest.maintenance_cycle
      || !date(current.maintenance_started_at) || current.maintenance_started_at !== latest.maintenance_started_at) {
    throw new ApiError('maintenance_reference_changed');
  }
  const value = taipeiSecondsInput(latest.as_of);
  if (!value || Date.parse(value + '+08:00') < Date.parse(latest.maintenance_started_at)) {
    throw new ApiError('maintenance_reference_too_early');
  }
  return value;
}

export function buildMaintenanceRecord(fields) {
  let value = fields?.serviced_at;
  // datetime-local explicitly denotes Taiwan time, not the browser timezone.
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/.test(value)) {
    throw new ApiError('invalid_service_time_format');
  }
  if (value.length === 16) value += ':00';
  const ms = Date.parse(value + '+08:00');
  if (!Number.isFinite(ms) || new Date(ms + 8 * 3600000).toISOString().slice(0, 19) !== value) {
    throw new ApiError('invalid_service_time_format');
  }
  const notes = fields.notes ?? null;
  if (notes !== null && !text(notes, 2000)) throw new ApiError('validation_error');
  return { serviced_at: new Date(ms).toISOString(), notes: notes || null };
}

const pending = new Set(), uncertain = new Set();
export const riskWriteBlocked = key => pending.has(key) || uncertain.has(key);
const definite = {
  404: ['alert_not_found', 'equipment_not_found', 'equipment_unit_not_found'],
  409: ['alert_status_changed', 'invalid_status_transition', 'maintenance_record_conflict', 'maintenance_record_not_allowed',
    'invalid_service_time', 'user_identity_conflict'],
  422: ['validation_error', 'invalid_service_time'],
};

async function write(key, session, action, path, options, validate) {
  if (!hasRiskPermission(session, action)) throw new ApiError('permission_denied', { status: 403 });
  if (riskWriteBlocked(key)) throw new ApiError('operation_blocked', { uncertain: true });
  pending.add(key);
  try {
    const data = await requestJson(path, options);
    if (!validate(data)) throw new ApiError('invalid_response', { uncertain: true });
    return data;
  } catch (error) {
    if (error instanceof ApiError && definite[error.status]?.includes(error.code)) {
      throw new ApiError(error.code, { status: error.status });
    }
    if (error?.uncertain) uncertain.add(key);
    throw error;
  } finally {
    pending.delete(key);
  }
}

export async function updateAlert(row, status, session) {
  if (!alertValid(row) || !alertChoices(row.status).includes(status)) throw new ApiError('invalid_status_transition');
  return write('alert:' + row.alert_id, session, 'manage', base + '/alerts/' + row.alert_id,
    { method: 'PATCH', body: { status, expected_status: row.status } }, result => alertValid(result) && result.alert_id === row.alert_id
    && result.status === status && result.unit_id === row.unit_id && result.rental_id === row.rental_id
    && result.alert_type === row.alert_type);
}

export async function scanAlerts(session) {
  return write('scan', session, 'manage', base + '/alerts/scan', { method: 'POST' },
    result => result && ['overdue_created', 'overlap_created', 'service_due_created'].every(k => integer(result[k])));
}

export async function savePolicy(equipmentId, fields, session) {
  if (!integer(equipmentId, 1)) throw new ApiError('invalid_equipment_id');
  const body = buildPolicy(fields);
  return write('policy:' + equipmentId, session, 'manage', base + '/equipment-maintenance-policies/' + equipmentId,
    { method: 'PUT', body }, result => equipmentPolicyValid(result) && result.equipment_id === equipmentId
    && result.policy?.calendar_days === body.calendar_days && result.policy.usage_days === body.usage_days);
}

export async function deletePolicy(equipmentId, session) {
  if (!integer(equipmentId, 1)) throw new ApiError('invalid_equipment_id');
  return write('policy:' + equipmentId, session, 'manage', base + '/equipment-maintenance-policies/' + equipmentId,
    { method: 'DELETE' }, result => equipmentPolicyValid(result) && result.equipment_id === equipmentId
    && result.policy === null);
}

export async function addMaintenanceRecord(assessment, fields, session) {
  const id = parseUnitId(assessment?.unit_id);
  if (assessment.unit_status !== 'maintenance') throw new ApiError('maintenance_record_not_allowed');
  const body = buildMaintenanceRecord(fields);
  return write('record:' + id, session, 'record', base + '/equipment-units/' + id + '/maintenance-records',
    { method: 'POST', body }, result => recordValid(result, id)
    && Date.parse(result.serviced_at) === Date.parse(body.serviced_at) && result.notes === body.notes);
}

export function riskErrorMessage(error) {
  if (error?.uncertain) return '無法確認寫入結果。請重新查詢核對，不要重複送出；此操作在本次頁面工作階段已鎖定。';
  const messages = {
    authentication_required: '請先登入管理帳號。',
    account_inactive: '帳號未啟用或已停用。',
    authentication_unavailable: '帳號驗證服務暫時無法使用。',
    permission_denied: '目前帳號沒有這項操作權限。',
    database_unavailable: '資料庫暫時無法使用。',
    invalid_response: '伺服器回應格式不符，無法顯示或確認資料。',
    request_timeout: '查詢逾時，請重新整理。',
    network_error: '網路連線失敗，請重新查詢。',
    invalid_unit_id: '實體器材 ID 必須為正整數。',
    invalid_pagination: '分頁參數不正確。',
    invalid_policy: '兩個保養門檻均須為 1 至 36500 的整數。',
    invalid_equipment_id: '請選擇有效的器材型號。',
    validation_error: '輸入欄位格式不符。',
    invalid_service_time_format: '保養時間格式不正確，請輸入有效的台灣日期及時間。',
    invalid_service_time: error?.status === 409 ? '後端拒絕：保養時間早於已記錄的實際租借活動。'
      : '後端拒絕：保養完成時間必須不早於本次維護開始，且不得晚於伺服器現在時間。',
    maintenance_reference_changed: '器材維護週期或狀態已有變動，請重新確認資料。',
    maintenance_reference_too_early: '伺服器時間尚未達本次維護開始後的有效整秒，請稍後再取得時間。',
    alert_status_changed: '警示已被更新，請重新整理警示列表後再操作。',
    invalid_status_transition: '此警示狀態不能進行這項變更，請重新查詢。',
    alert_not_found: '找不到指定警示。',
    equipment_not_found: '找不到指定器材型號。',
    equipment_unit_not_found: '找不到指定實體器材。',
    maintenance_record_conflict: '此保養時間已存在不同紀錄，或未晚於最近保養。',
    maintenance_record_not_allowed: '器材必須在已知維護週期中，且沒有尚未歸還的租借。',
    user_identity_conflict: '本地帳號身分對應衝突。',
  };
  return Object.hasOwn(messages, error?.code) ? messages[error.code] : '操作失敗，請重新查詢。';
}
