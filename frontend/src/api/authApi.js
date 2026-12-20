import { ApiError, requestJson } from './apiClient.js';


export async function getSessionStatus({ signal } = {}) {
  try {
    const data = await requestJson('/api/v1/auth/me', { signal, timeoutMs: 8000 });
    if (!data || typeof data.username !== 'string' || !data.username.trim()
        || Array.from(data.username).length > 100 || !['Customer', 'Admin', 'Owner'].includes(data.role)
        || !Array.isArray(data.permissions) || !data.permissions.every(p => typeof p === 'string')
        || new Set(data.permissions).size !== data.permissions.length) {
      return { status: 'unavailable' };
    }
    if (data.email !== null && data.email !== undefined && typeof data.email !== 'string') return { status: 'unavailable' };
    return { status: 'authenticated', username: data.username, email: data.email ?? null, role: data.role,
      permissions: [...data.permissions].sort() };
  } catch (error) {
    if (error instanceof ApiError) {
      if (error.code === 'request_aborted') throw error;
      if (error.status === 401 && error.code === 'authentication_required') {
        return { status: 'anonymous' };
      }
      if (error.status === 403 && error.code === 'account_inactive') {
        return { status: 'inactive' };
      }
    }
    return { status: 'unavailable' };
  }
}

// Map only a server-confirmed active session to the existing management UI contract.
// The backend remains the authorization authority for every request.
export function managementIdentity(session) {
  if (session?.status !== 'authenticated'
      || !['Admin', 'Owner'].includes(session.role)
      || !Array.isArray(session.permissions)
      || !session.permissions.every(p => typeof p === 'string')) return null;
  const permissions = session.permissions;
  const parents = {
    toggle_user_active: 'view_users', force_logout: 'view_users',
    checkout_rentals: 'view_rentals', return_rentals: 'view_rentals',
    manage_equipment: 'view_products_inventory', update_equipment: 'view_products_inventory',
  };
  return { role: session.role, is_active: true, username: session.username, mode: session.mode,
    permissions: permissions.filter(p => !Object.hasOwn(parents, p) || permissions.includes(parents[p])) };
}

export async function getBrowserSession({ signal } = {}) {
  return { ...await getSessionStatus({ signal }), mode: 'local' };
}

export const PERMISSION_GROUPS = Object.freeze({
  view_users: ['toggle_user_active', 'force_logout'],
  view_rentals: ['checkout_rentals', 'cancel_rentals', 'return_rentals'],
  view_products_inventory: ['manage_equipment', 'update_equipment'],
  view_risks: ['manage_risks'],
  view_logs: [],
  handle_support: [],
});
const allGrants = Object.entries(PERMISSION_GROUPS).flatMap(([parent, children]) => [parent, ...children]);
const validId = id => Number.isSafeInteger(id) && id > 0;
const validName = name => typeof name === 'string' && name.trim().length > 0 && Array.from(name).length <= 100;

export function validGrants(grants) {
  return Array.isArray(grants) && new Set(grants).size === grants.length
    && grants.every(key => allGrants.includes(key))
    && Object.entries(PERMISSION_GROUPS).every(([parent, children]) =>
      grants.includes(parent) || !children.some(key => grants.includes(key)));
}

export function toggleGrant(grants, key, checked) {
  if (!validGrants(grants) || !allGrants.includes(key)) throw new ApiError('validation_error');
  const result = new Set(grants);
  if (checked) {
    const parent = Object.keys(PERMISSION_GROUPS).find(p => PERMISSION_GROUPS[p].includes(key));
    if (!parent || result.has(parent)) result.add(key);
  } else {
    result.delete(key);
    for (const child of PERMISSION_GROUPS[key] ?? []) result.delete(child);
  }
  return [...result].sort();
}

export function usernameError(username) {
  const length = Array.from(username.trim()).length;
  if (!length) return '請輸入帳號。';
  return length < 3 || length > 100 ? '帳號須為 3～100 個字元。' : '';
}

export function emailError(email) {
  const address = email.trim().toLowerCase();
  const [name, domain, extra] = address.split('@');
  const labels = domain?.split('.') ?? [];
  const validName = /^[a-z0-9!#$%&'*+/=?^_`{|}~.-]{1,64}$/.test(name)
    && !name.startsWith('.') && !name.endsWith('.') && !name.includes('..');
  const validDomain = labels.length >= 2 && !/^[0-9]+$/.test(labels.at(-1))
    && labels.every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label));
  return address.length <= 254 && extra === undefined && validName && validDomain ? '' : '請輸入有效的 Email。';
}

export function registrationErrors(username, email, password) {
  const length = Array.from(password).length;
  const usernameLength = Array.from(username.trim()).length;
  return {
    username: !usernameLength ? '請輸入使用者名稱。'
      : usernameLength < 3 || usernameLength > 100 ? '使用者名稱須為 3～100 個字元。' : '',
    email: emailError(email),
    password: !length ? '請輸入密碼。'
      : length >= 8 && length <= 16 ? '' : '密碼須為 8～16 個字元。',
  };
}

export async function checkEmail(email, { signal } = {}) {
  const result = await requestJson('/api/v1/auth/check-email', {
    method: 'POST', body: { email: email.trim().toLowerCase() }, authRequest: true, signal,
  });
  if (typeof result?.available !== 'boolean') throw new ApiError('invalid_response');
  return result.available;
}

async function writeCredentials(action, email, password, username) {
  const address = typeof email === 'string' ? email.trim().toLowerCase() : '';
  const name = typeof username === 'string' ? username.trim() : '';
  if (!address || address.length > 254 || typeof password !== 'string' || !password.length || password.length > 128
      || (action === 'register' && (!name || Array.from(name).length > 100
        || Object.values(registrationErrors(name, address, password)).some(Boolean)))) {
    throw new ApiError('validation_error');
  }
  const data = await requestJson('/api/v1/auth/' + action, {
    method: 'POST', body: { email: address, password, ...(action === 'register' ? { username: name } : {}) }, authRequest: true,
  });
  if (!validId(data?.user_id) || data.email !== address || (action === 'register' && data.username !== name)
    || !(action === 'register' ? ['customer'] : ['customer', 'admin', 'owner']).includes(data.role)) {
    throw new ApiError('invalid_response', { uncertain: true });
  }
  return data;
}

export const loginLocal = (email, password) => writeCredentials('login', email, password);
export const registerLocal = (username, email, password) => writeCredentials('register', email, password, username);
export async function changeLocalUsername(username) {
  if (typeof username !== 'string' || usernameError(username)) throw new ApiError('validation_error');
  const name = username.trim();
  const data = await requestJson('/api/v1/auth/username', {
    method: 'PUT', authRequest: true, body: { username: name },
  });
  if (!validId(data?.user_id) || data.username !== name || !['customer', 'admin', 'owner'].includes(data.role)) {
    throw new ApiError('invalid_response', { uncertain: true });
  }
  return data.username;
}

export async function changeLocalPassword(currentPassword, newPassword) {
  await requestJson('/api/v1/auth/password', {
    method: 'PUT', authRequest: true, allowNoContent: true,
    body: { current_password: currentPassword, new_password: newPassword },
  });
}

export async function requestPasswordReset(email) {
  return requestJson('/api/v1/auth/password-reset/request', {
    method: 'POST', authRequest: true, body: { email: email.trim().toLowerCase() },
  });
}

export async function confirmPasswordReset(email, code, newPassword) {
  return requestJson('/api/v1/auth/password-reset/confirm', {
    method: 'POST', authRequest: true,
    body: { email: email.trim().toLowerCase(), code, new_password: newPassword },
  });
}

export async function logoutLocal() {
  const data = await requestJson('/api/v1/auth/logout', {
    method: 'POST', authRequest: true, allowNoContent: true,
  });
  if (data !== null) throw new ApiError('invalid_response', { uncertain: true });
}

async function adminGrants(id, grants, signal) {
  const writing = grants !== undefined;
  if (!validId(id) || (writing && !validGrants(grants))) throw new ApiError('validation_error');
  const data = await requestJson('/api/v1/auth/admin-permissions/' + id,
    writing ? { method: 'PUT', body: { permissions: grants }, authRequest: true } : { signal });
  if (data?.user_id !== id || !validGrants(data.permissions)
    || (writing && JSON.stringify([...data.permissions].sort()) !== JSON.stringify([...grants].sort()))) {
    throw new ApiError('invalid_response', { uncertain: writing });
  }
  return [...data.permissions].sort();
}
export const getAdminPermissions = (id, { signal } = {}) => adminGrants(id, undefined, signal);
export const saveAdminPermissions = (id, grants) => adminGrants(id, grants);

export function accountError(error) {
  if (error?.uncertain) return '無法確認操作結果。請先重新查詢帳號或權限狀態，不要直接重送。';
  return ({
    too_many_attempts: '操作過於頻繁，請稍候一分鐘再試。',
    invalid_credentials: 'Email 或密碼錯誤。',
    email_conflict: '此 Email 已註冊。',
    invalid_reset_token: '重設連結已失效，請重新申請。',
    invalid_reset_code: '驗證碼無效或已過期，請重新申請。',
    password_reuse: '新密碼不得與舊密碼重複',
    incorrect_current_password: '目前密碼不正確。',
    validation_error: '資料格式不符，請確認輸入內容。',
    authentication_required: '請重新登入。',
    account_inactive: '帳號已停用。',
    permission_denied: '目前沒有操作權限，或操作來源不符。',
    admin_not_found: '找不到指定的本機管理員。',
    account_not_found: '找不到指定的本機帳號。',
    account_status_changed: '帳號狀態已變更，請重新確認。',
    account_target_changed: '帳號已變更，請重新查詢。',
    account_has_history: '此帳號有訂單或其他歷史紀錄，請改用停用。',
    authentication_unavailable: '帳號服務暫時無法使用。',
  })[error?.code] ?? '操作失敗，請重新查詢後再試。';
}
