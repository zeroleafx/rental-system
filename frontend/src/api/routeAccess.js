import { managementIdentity } from './authApi.js';
import { hasRiskPermission } from './risksApi.js';

// Visibility only. Every protected backend operation still requires server authorization.
export function routeAccess(session) {
  const authenticated = session?.status === 'authenticated'
    && session.mode === 'local'
    && ['Customer', 'Admin', 'Owner'].includes(session.role)
    && Array.isArray(session.permissions);
  const identity = authenticated ? managementIdentity(session) : null;
  const can = key => !!identity && (identity.role === 'Owner' || identity.permissions.includes(key));
  return {
    owner: identity?.role === 'Owner',
    bookings: authenticated && session.role === 'Customer',
    overview: !!identity,
    adminBookings: can('view_rentals'),
    accounts: session?.mode === 'local' && can('view_users'),
    units: can('view_products_inventory'),
    risks: !!identity && hasRiskPermission(session),
    support: can('handle_support'),
    permissions: !!identity && identity.role === 'Owner' && session.mode === 'local',
  };
}

export function requiredAccess(hash) {
  if (hash === '#account/permissions') return 'permissions';
  if (hash === '#bookings' || hash.startsWith('#bookings/')) return 'bookings';
  if (hash === '#admin/bookings' || hash.startsWith('#admin/bookings/')) return 'adminBookings';
  if (hash === '#admin/accounts') return 'accounts';
  if (hash === '#admin/units' || hash.startsWith('#admin/units/')) return 'units';
  if (hash === '#admin/risks' || hash.startsWith('#admin/risks/')) return 'risks';
  if (hash === '#admin/support' || hash.startsWith('#admin/support/')) return 'support';
  if (hash === '#admin' || hash.startsWith('#admin/')) return 'overview';
  return null;
}
