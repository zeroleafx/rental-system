import { ApiError, requestJson } from './apiClient.js';

export const LOGIN_URL = '/account/login/?next=%2F';
export const PROFILE_URL = '/account/profile/';
export const LOGOUT_URL = '/account/rental-logout/';

export async function getSessionStatus({ signal } = {}) {
  try {
    const data = await requestJson('/api/v1/auth/me', { signal, timeoutMs: 8000 });
    if (!data || typeof data.username !== 'string' || !data.username.trim()
        || data.username.length > 100 || !['Customer', 'Admin', 'Owner'].includes(data.role)
        || !Array.isArray(data.permissions) || !data.permissions.every(p => typeof p === 'string')
        || new Set(data.permissions).size !== data.permissions.length) {
      return { status: 'unavailable' };
    }
    return { status: 'authenticated', username: data.username, role: data.role,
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
