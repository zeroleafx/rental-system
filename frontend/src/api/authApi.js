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

// Map only a server-confirmed active session to the existing management UI contract.
// The backend remains the authorization authority for every request.
export function managementIdentity(session) {
  if (session?.status !== 'authenticated'
      || !['Admin', 'Owner'].includes(session.role)
      || !Array.isArray(session.permissions)
      || !session.permissions.every(p => typeof p === 'string')) return null;
  const permissions = session.permissions;
  const parents = {
    checkout_rentals: 'view_rentals', return_rentals: 'view_rentals',
    manage_equipment: 'view_products_inventory', update_equipment: 'view_products_inventory',
  };
  return { role: session.role, is_active: true,
    permissions: permissions.filter(p => !Object.hasOwn(parents, p) || permissions.includes(parents[p])) };
}
