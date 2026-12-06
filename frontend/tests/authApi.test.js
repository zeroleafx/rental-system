import test from 'node:test';
import assert from 'node:assert/strict';
import { getSessionStatus, LOGIN_URL, PROFILE_URL, LOGOUT_URL } from '../src/api/authApi.js';

const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
const identity = { username: 'demo', role: 'Admin', permissions: ['view_rentals'] };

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

test('account links stay on the same origin and logout is confirmation only', () => {
  assert.equal(LOGIN_URL, '/account/login/?next=%2F');
  assert.equal(PROFILE_URL, '/account/profile/');
  assert.equal(LOGOUT_URL, '/account/rental-logout/');
});
