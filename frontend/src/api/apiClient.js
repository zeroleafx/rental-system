export class ApiError extends Error {
  constructor(code, { status = 0, uncertain = false, detail } = {}) {
    super(code);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.uncertain = uncertain;
    this.detail = typeof detail === 'string' ? detail : undefined;
  }
}

const knownRejections = new Map([
  [400, new Set(['incorrect_current_password', 'invalid_reset_token', 'invalid_reset_code'])],
  [401, new Set(['authentication_required', 'invalid_credentials'])],
  [403, new Set(['permission_denied', 'account_inactive'])],
  [404, new Set(['equipment_not_found', 'admin_not_found', 'account_not_found'])],
  [409, new Set(['insufficient_inventory', 'user_identity_conflict', 'username_conflict', 'email_conflict',
    'account_status_changed', 'account_target_changed', 'account_has_history'])],
  [413, new Set(['request_too_large'])],
  [422, new Set(['validation_error', 'invalid_password_length', 'password_reuse', 'invalid_quantity', 'invalid_rental_period',
    'rental_start_in_past', 'rental_hour_required', 'timezone_required', 'booking_amount_too_large'])],
  [429, new Set(['too_many_attempts'])],
  [503, new Set(['authentication_unavailable'])],
]);

export async function requestJson(path, {
  method = 'GET', body, signal, timeoutMs = 15000, authRequest = false, allowNoContent = false, idempotencyKey, inspectionCycle, inspectionActor,
} = {}) {
  if (!path.startsWith('/api/') || path.includes('\\')) {
    throw new TypeError('Use a relative /api/ path.');
  }
  const writing = method !== 'GET';
  const controller = new AbortController();
  let timedOut = false;
  const cancel = () => controller.abort();
  if (signal?.aborted) throw new ApiError('request_aborted');
  signal?.addEventListener('abort', cancel, { once: true });
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  try {
    const response = await fetch(path, {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json',
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...(authRequest ? { 'X-Auth-Request': '1' } : {}),
        ...(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {}),
        ...(inspectionCycle !== undefined ? { 'X-Inspection-Cycle': String(inspectionCycle) } : {}),
        ...(inspectionActor ? { 'X-Inspection-Actor': inspectionActor } : {}) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      signal: controller.signal,
    });
    if (allowNoContent && response.status === 204) return null;
    if (allowNoContent && response.ok) throw new ApiError('invalid_response', { uncertain: writing });
    let data;
    try {
      data = await response.json();
    } catch (error) {
      if (controller.signal.aborted) throw error;
      throw new ApiError('invalid_response', { status: response.status, uncertain: writing });
    }
    if (!response.ok) {
      const code = typeof data?.error_code === 'string' ? data.error_code : 'http_error';
      // Only known pre-write/rollback outcomes may be treated as definite rejection.
      const rejected = knownRejections.get(response.status)?.has(code);
      throw new ApiError(code, { status: response.status, uncertain: writing && !rejected,
        detail: typeof data?.message === 'string' ? data.message.slice(0, 300) : undefined });
    }
    return data;
  } catch (error) {
    if (error instanceof ApiError) throw error;
    throw new ApiError(timedOut ? 'request_timeout'
      : controller.signal.aborted ? 'request_aborted' : 'network_error',
    { uncertain: writing });
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', cancel);
  }
}

const messages = {
  request_timeout: '連線逾時，請稍後再查詢。',
  network_error: '無法連線，請確認網路後再試。',
  invalid_response: '伺服器回應格式異常，請稍後再試。',
  authentication_unavailable: '目前帳號驗證服務尚未接通或暫時無法使用，未建立預約。',
  account_inactive: '目前帳號未啟用或已停用。',
  equipment_not_found: '找不到上架的器材，請返回器材列表。',
  insufficient_inventory: '庫存已有變動，請重新查詢可租時段。',
  booking_conflict: '預約發生資料衝突，請先確認訂單是否已存在。',
  validation_error: '資料格式不符，請確認時段及數量。',
  invalid_quantity: '租借數量必須介於 1 至 1000。',
  rental_start_in_past: '開始時間已經過去，請重新選擇。',
  rental_hour_required: '租借起訖時間須精確到分鐘。',
  invalid_rental_period: '請確認歸還時間晚於取件時間，且至少租借 1 小時。',
  timezone_required: '租借時間缺少時區，請重新選擇。',
  booking_amount_too_large: '訂單總金額超過系統允許範圍。',
};

export function apiErrorMessage(error) {
  if (!(error instanceof ApiError)) return '操作失敗，請稍後再試。';
  if (error.uncertain) return '無法確認預約是否已建立。請先透過訂單紀錄或管理員確認結果，切勿直接重新送出。';
  if (Object.hasOwn(messages, error.code)) return messages[error.code];
  if (error.status === 401) return '請先登入顧客帳號。';
  if (error.status === 403) return '目前帳號沒有執行此操作的權限。';
  if (error.status === 503) return '服務暫時無法使用。';
  return '操作失敗，請稍後再試。';
}
