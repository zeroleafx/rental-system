import test from 'node:test';
import assert from 'node:assert/strict';
import { getBrowserSession, loginLocal, registerLocal, logoutLocal, getLocalAdmins,
  getAdminPermissions, saveAdminPermissions, toggleGrant, validGrants } from '../src/api/authApi.js';
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });

test('mode is server-selected, local and legacy sessions remain distinct', async t => {
  for (const mode of ['local', 'django']) {
    const spy = t.mock.method(globalThis, 'fetch', async (url) => url.endsWith('/mode')
      ? json({ mode }) : json({ error_code: 'authentication_required' }, 401));
    assert.deepEqual(await getBrowserSession(), { status: 'anonymous', mode });
    assert.equal(spy.mock.callCount(), 2);
    spy.mock.restore();
  }
  const spy = t.mock.method(globalThis, 'fetch', async () => json({ mode: 'bogus' }));
  assert.deepEqual(await getBrowserSession(), { status: 'unavailable' });
  assert.equal(spy.mock.callCount(), 1);
});

test('mode unavailable refuses fallback', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json({ error_code: 'authentication_unavailable' }, 503));
  assert.deepEqual(await getBrowserSession(), { status: 'unavailable' });
  assert.equal(spy.mock.callCount(), 1);
});

test('login and registration post same-origin credentials only, with explicit header', async t => {
  const pwd = 'synthetic-password';
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, calls++ === 0 ? '/api/v1/auth/login' : '/api/v1/auth/register');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.headers['X-Auth-Request'], '1');
    assert.deepEqual(JSON.parse(options.body), { username: 'customer_a', password: pwd });
    return json({ user_id: 1, username: 'customer_a', role: 'customer' }, calls === 1 ? 200 : 201);
  });
  assert.equal(await loginLocal(' customer_a ', pwd), undefined);
  assert.equal(await registerLocal('customer_a', pwd), undefined);
  await assert.rejects(registerLocal('bad name', pwd), { code: 'validation_error' });
  assert.equal(calls, 2);
});

test('login failures are not retried and malformed success is uncertain', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json({ error_code: 'invalid_credentials' }, 401));
  await assert.rejects(loginLocal('fixture', 'password'), { code: 'invalid_credentials', uncertain: false });
  spy.mock.mockImplementation(async () => json({ user_id: 1, username: 'wrong', role: 'owner' }));
  await assert.rejects(loginLocal('fixture', 'password'), { code: 'invalid_response', uncertain: true });
  assert.equal(spy.mock.callCount(), 2);
});

test('logout accepts only bodyless 204 and never sends identity', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/auth/logout'); assert.equal(options.method, 'POST');
    assert.equal(options.body, undefined); assert.equal(options.headers['X-Auth-Request'], '1');
    return new Response(null, { status: 204 });
  });
  await logoutLocal();
  spy.mock.mockImplementation(async () => json(null));
  await assert.rejects(logoutLocal(), { code: 'invalid_response', uncertain: true });
});

test('permission dependencies are enforced and parent removal clears children', () => {
  assert.equal(validGrants(['manage_risks']), false);
  assert.equal(validGrants(['unknown']), false);
  assert.deepEqual(toggleGrant([], 'manage_risks', true), []);
  const grants = toggleGrant(toggleGrant([], 'view_risks', true), 'manage_risks', true);
  assert.deepEqual(grants, ['manage_risks', 'view_risks']);
  assert.deepEqual(toggleGrant(grants, 'view_risks', false), []);
});

test('admin selector and update validate target, grants and response', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url.endsWith('/admin-permissions')) return json([{ user_id: 2, username: 'admin', is_active: true }]);
    assert.equal(url, '/api/v1/auth/admin-permissions/2');
    if (options.method === 'PUT') {
      assert.equal(options.headers['X-Auth-Request'], '1');
      assert.deepEqual(JSON.parse(options.body), { permissions: ['view_risks'] });
      return json({ user_id: 2, permissions: ['view_risks'] });
    }
    return json({ user_id: 2, permissions: [] });
  });
  assert.deepEqual(await getLocalAdmins(), [{ user_id: 2, username: 'admin', is_active: true }]);
  assert.deepEqual(await getAdminPermissions(2), []);
  await assert.rejects(saveAdminPermissions(2, ['manage_risks']), { code: 'validation_error' });
  await assert.rejects(getAdminPermissions('2'), { code: 'validation_error' });
  assert.deepEqual(await saveAdminPermissions(2, ['view_risks']), ['view_risks']);
  assert.equal(spy.mock.callCount(), 3);
  spy.mock.mockImplementation(async () => json({ user_id: 3, permissions: [] }));
  await assert.rejects(saveAdminPermissions(2, ['view_risks']), { code: 'invalid_response', uncertain: true });
});
