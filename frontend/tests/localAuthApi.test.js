import test from 'node:test';
import assert from 'node:assert/strict';
import { checkEmail, getBrowserSession, loginLocal, registerLocal, logoutLocal,
  getAdminPermissions, saveAdminPermissions, toggleGrant, validGrants } from '../src/api/authApi.js';
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });

test('browser session uses the SQLite account session', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, '/api/v1/auth/me');
    return json({ error_code: 'authentication_required' }, 401);
  });
  assert.deepEqual(await getBrowserSession(), { status: 'anonymous', mode: 'local' });
  assert.equal(spy.mock.callCount(), 1);
});

test('unavailable account API remains unavailable', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json({ error_code: 'authentication_unavailable' }, 503));
  assert.deepEqual(await getBrowserSession(), { status: 'unavailable', mode: 'local' });
  assert.equal(spy.mock.callCount(), 1);
});

test('login and registration post same-origin credentials only, with explicit header', async t => {
  const pwd = 'synthetic-pass';
  let calls = 0;
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const login = calls++ === 0;
    assert.equal(url, login ? '/api/v1/auth/login' : '/api/v1/auth/register');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.headers['X-Auth-Request'], '1');
    assert.deepEqual(JSON.parse(options.body), { email: 'a@example.com', password: pwd, ...(login ? {} : { username: 'customer_a' }) });
    return json({ user_id: 1, username: 'customer_a', email: 'a@example.com', role: 'customer' }, login ? 200 : 201);
  });
  assert.equal((await loginLocal(' A@Example.com ', pwd)).role, 'customer');
  assert.equal((await registerLocal('customer_a', 'a@example.com', pwd)).username, 'customer_a');
  await assert.rejects(registerLocal('ab', 'a@example.com', pwd), { code: 'validation_error' });
  await assert.rejects(registerLocal('customer_a', 'not-an-email', pwd), { code: 'validation_error' });
  assert.equal(calls, 2);
});

test('email check normalizes the address and requires a boolean answer', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/auth/check-email');
    assert.equal(options.headers['X-Auth-Request'], '1');
    assert.deepEqual(JSON.parse(options.body), { email: 'a@example.com' });
    return json({ available: false });
  });
  assert.equal(await checkEmail(' A@Example.com '), false);
  spy.mock.mockImplementation(async () => json({}));
  await assert.rejects(checkEmail('a@example.com'), { code: 'invalid_response' });
});

test('login failures are not retried and malformed success is uncertain', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json({ error_code: 'invalid_credentials' }, 401));
  await assert.rejects(loginLocal('fixture@example.com', 'password'), { code: 'invalid_credentials', uncertain: false });
  spy.mock.mockImplementation(async () => json({ user_id: 1, username: 'wrong', role: 'owner' }));
  await assert.rejects(loginLocal('fixture@example.com', 'password'), { code: 'invalid_response', uncertain: true });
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

test('admin permission reads and updates validate target, grants and response', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/auth/admin-permissions/2');
    if (options.method === 'PUT') {
      assert.equal(options.headers['X-Auth-Request'], '1');
      assert.deepEqual(JSON.parse(options.body), { permissions: ['view_risks'] });
      return json({ user_id: 2, permissions: ['view_risks'] });
    }
    return json({ user_id: 2, permissions: [] });
  });
  assert.deepEqual(await getAdminPermissions(2), []);
  await assert.rejects(saveAdminPermissions(2, ['manage_risks']), { code: 'validation_error' });
  await assert.rejects(getAdminPermissions('2'), { code: 'validation_error' });
  assert.deepEqual(await saveAdminPermissions(2, ['view_risks']), ['view_risks']);
  assert.equal(spy.mock.callCount(), 2);
  spy.mock.mockImplementation(async () => json({ user_id: 3, permissions: [] }));
  await assert.rejects(saveAdminPermissions(2, ['view_risks']), { code: 'invalid_response', uncertain: true });
});
