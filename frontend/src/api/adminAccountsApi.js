import { ApiError, requestJson } from './apiClient.js';
import { PAGE_SIZE } from './myBookingsApi.js';

const base = '/api/v1/admin/accounts';
export const accountRoles = Object.freeze({ Customer: '顧客', Admin: '管理員', Owner: '系統擁有者' });

function validAccount(account) {
  return account && Number.isSafeInteger(account.user_id) && account.user_id > 0
    && typeof account.username === 'string' && account.username.trim().length > 0
    && Object.hasOwn(accountRoles, account.role) && typeof account.is_active === 'boolean';
}

export async function listAccounts({ keyword, role, active, offset, signal }) {
  const query = new URLSearchParams({ limit: String(PAGE_SIZE), offset: String(offset) });
  if (keyword.trim()) query.set('keyword', keyword.trim());
  if (role) query.set('role', role);
  if (active) query.set('is_active', active);
  const page = await requestJson(base + '?' + query, { signal });
  if (!Array.isArray(page?.items) || page.items.length > PAGE_SIZE || !page.items.every(validAccount)
      || new Set(page.items.map(row => row.user_id)).size !== page.items.length
      || typeof page.has_more !== 'boolean' || (page.has_more && page.items.length !== PAGE_SIZE)) {
    throw new ApiError('invalid_response');
  }
  return page;
}

export async function setAccountStatus(account) {
  if (!validAccount(account)) throw new ApiError('validation_error');
  const result = await requestJson(`${base}/${account.user_id}`, {
    method: 'PATCH',
    authRequest: true,
    body: { is_active: !account.is_active, expected_active: account.is_active },
  });
  if (!validAccount(result) || result.user_id !== account.user_id || result.role !== account.role
      || result.username !== account.username || result.is_active === account.is_active) {
    throw new ApiError('invalid_response', { uncertain: true });
  }
}

export async function deleteAccount(account) {
  if (!validAccount(account)) throw new ApiError('validation_error');
  await requestJson(`${base}/${account.user_id}`, {
    method: 'DELETE', authRequest: true, allowNoContent: true,
    body: { expected_username: account.username },
  });
}
