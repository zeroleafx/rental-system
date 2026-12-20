import test from 'node:test';
import assert from 'node:assert/strict';
import { emailError, getSessionStatus, managementIdentity } from '../src/api/authApi.js';

import { hasRentalPermission } from '../src/api/adminBookingsApi.js';
import { hasEquipmentPermission } from '../src/api/equipmentUnitsApi.js';

const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
const identity = { username: 'demo', email: 'demo@example.com', role: 'Admin', permissions: ['view_rentals'] };

test('session request is same origin, read only, and uses cookie without a client identity', async t => {
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/auth/me');
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.body, undefined);
    assert.equal(options.headers.Authorization, undefined);
    return json(identity);
  });
  assert.deepEqual(await getSessionStatus(), { status: 'authenticated', ...identity });
});

for (const [status, code, expected] of [
  [401, 'authentication_required', 'anonymous'],
  [403, 'account_inactive', 'inactive'],
  [503, 'authentication_unavailable', 'unavailable'],
  [401, 'unknown', 'unavailable'],
  [403, 'permission_denied', 'unavailable'],
]) {
  test('session status ' + status + ' ' + code, async t => {
    t.mock.method(globalThis, 'fetch', async () => json({ error_code: code }, status));
    assert.deepEqual(await getSessionStatus(), { status: expected });
  });
}

test('invalid identity is never accepted', async t => {
  const mock = t.mock.method(globalThis, 'fetch', async () => json({}));
  for (const data of [{}, { ...identity, role: 'owner' }, { ...identity, username: '' },
    { ...identity, permissions: 'Owner' }, { ...identity, permissions: ['view_rentals', 'view_rentals'] }]) {
    mock.mock.mockImplementation(async () => json(data));
    assert.deepEqual(await getSessionStatus(), { status: 'unavailable' });
  }
});

test('network failure remains unavailable', async t => {
  t.mock.method(globalThis, 'fetch', async () => { throw new Error('network'); });
  assert.deepEqual(await getSessionStatus(), { status: 'unavailable' });
});

test('server-confirmed session enables the existing rental and equipment management permission contracts', async t => {
  const grants = ['view_rentals', 'checkout_rentals', 'return_rentals',
    'view_products_inventory', 'manage_equipment', 'update_equipment'];
  const spy = t.mock.method(globalThis, 'fetch', async () => json({ ...identity, permissions: grants }));
  const session = await getSessionStatus();
  const active = managementIdentity(session);
  for (const permission of ['checkout_rentals', 'return_rentals']) assert.equal(hasRentalPermission(active, permission), true);
  for (const permission of ['manage_equipment', 'update_equipment']) assert.equal(hasEquipmentPermission(active, permission), true);
  assert.equal(spy.mock.callCount(), 1);
  assert.equal(hasRentalPermission(managementIdentity({ ...session, permissions: ['checkout_rentals'] }), 'checkout_rentals'), false);
  assert.equal(hasEquipmentPermission(managementIdentity({ ...session, permissions: ['update_equipment'] }), 'update_equipment'), false);
  const owner = managementIdentity({ ...session, role: 'Owner', permissions: [] });
  assert.equal(hasRentalPermission(owner, 'checkout_rentals'), true);
  assert.equal(hasEquipmentPermission(owner, 'update_equipment'), true);
});
test('missing, rejected, inactive and customer sessions cannot activate management writes', () => {
  for (const session of [null, { status: 'loading' }, { status: 'anonymous' },
    { status: 'inactive' }, { status: 'unavailable' },
    { status: 'authenticated', role: 'Customer', permissions: ['checkout_rentals'] },
    { status: 'authenticated', role: 'Admin', permissions: null }]) {
    const active = managementIdentity(session);
    assert.equal(active, null);
    assert.equal(hasRentalPermission(active, 'checkout_rentals'), false);
    assert.equal(hasEquipmentPermission(active, 'update_equipment'), false);
  }
});

test('registration validates email structure before checking availability', () => {
  assert.equal(emailError(' User+tag@Camera.Example.com '), '');
  for (const value of ['a@b', 'a@bad domain.com', 'a..b@example.com', 'a@-test.com', 'a@@example.com']) {
    assert.ok(emailError(value));
  }
});
