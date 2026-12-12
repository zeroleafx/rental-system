import test from 'node:test';
import assert from 'node:assert/strict';
import {
  listAdminBookings, getAdminBooking, listBookingEvents, hasRentalPermission,
  rentalOperation, performRentalOperation, adminWriteBlocked, adminBookingErrorMessage,
} from '../src/api/adminBookingsApi.js';

const header = {
  booking_id: 1, booking_number: 'BK-TEST', total_amount: 1000, status: 'confirmed',
  created_at: '2030-01-01T00:00:00Z', payment_deadline_at: null,
};
const rental = {
  rental_id: 2, equipment_id: 3, equipment_name: '測試器材', daily_rate_at_booking: 1000,
  rental_amount: 1000, start_at: '2030-01-02T01:00:00Z', end_at: '2030-01-03T01:00:00Z',
  rental_days: 1, rental_hours: null, status: 'confirmed',
};
const customer = { user_id: 4, username: 'test-customer' };
const summary = { ...header, ...customer, rental_count: 1 };
const detail = { ...header, ...customer, rentals: [{ ...rental, unit_id: 5, asset_tag: 'CAM-005', unit_status: 'available' }] };
const eventRow = { event_id: 6, booking_id: 1, rental_id: 2, unit_id: 5, asset_tag: 'CAM-005',
  event_type: 'confirmed', occurred_at: '2030-01-01T01:00:00Z', notes: null };
const owner = { role: 'Owner', is_active: true, permissions: [] };
const admin = permissions => ({ role: 'Admin', is_active: true, permissions });
const result = (id, operation) => ({
  ...header, booking_id: id, status: operation === 'checkout' ? 'confirmed' : 'completed',
  rentals: [{ ...rental, status: operation === 'checkout' ? 'checked_out' : 'returned' }],
});
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
const reject = (code, status) => json({ error_code: code, message: 'server' }, status);

test('admin list encodes keyword and status, paginates, and sends no claimed identity', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    const parsed = new URL(url, 'http://localhost');
    assert.equal(parsed.pathname, '/api/v1/admin/bookings');
    assert.deepEqual(Object.fromEntries(parsed.searchParams), {
      limit: '20', offset: '40', booking_status: 'confirmed', keyword: '測試 & /?%',
    });
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.body, undefined);
    return json([summary]);
  });
  assert.deepEqual(await listAdminBookings({ offset: 40, status: 'confirmed', keyword: ' 測試 & /?% ' }), [summary]);
  assert.equal(spy.mock.callCount(), 1);
});

test('empty filters omitted and empty list allowed', async t => {
  t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, '/api/v1/admin/bookings?limit=20&offset=0');
    return json([]);
  });
  assert.deepEqual(await listAdminBookings(), []);
});

test('invalid filters and IDs fail before fetch', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json([]));
  for (const args of [{ limit: 0 }, { limit: 101 }, { offset: -1 }, { offset: 2 ** 53 },
    { status: 'invalid' }, { keyword: 'a'.repeat(101) }, { keyword: 12 }]) await assert.rejects(listAdminBookings(args));
  for (const id of ['1.0', '01', '1/2', 0, 2 ** 53, false]) {
    await assert.rejects(getAdminBooking(id), { code: 'invalid_booking_id' });
    await assert.rejects(listBookingEvents(id), { code: 'invalid_booking_id' });
    await assert.rejects(performRentalOperation(id, 'return', owner), { code: 'invalid_booking_id' });
  }
  await assert.rejects(performRentalOperation(1, 'cancel', owner), { code: 'invalid_operation' });
  assert.equal(spy.mock.callCount(), 0);
});

test('list refuses untrusted response shape, duplicate ID and invalid user fields', async t => {
  for (const response of [{ items: [] }, [summary, summary], [{ ...summary, username: null }],
    [{ ...summary, user_id: 2 ** 53 }], [{ ...summary, rental_count: -1 }]]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(response));
    await assert.rejects(listAdminBookings(), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('admin detail uses admin endpoint and preserves physical equipment information', async t => {
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/admin/bookings/1');
    assert.equal(options.method, 'GET');
    return json(detail);
  });
  assert.deepEqual(await getAdminBooking('1'), detail);
});

test('detail refuses customer-only response, mismatched ID and malformed unit', async t => {
  for (const response of [result(1, 'checkout'), { ...detail, booking_id: 2 },
    { ...detail, rentals: [{ ...detail.rentals[0], unit_id: 0 }] },
    { ...detail, rentals: [{ ...detail.rentals[0], asset_tag: null }] }]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(response));
    await assert.rejects(getAdminBooking(1), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('events use own endpoint and preserve API order and notes', async t => {
  const rows = [eventRow, { ...eventRow, event_id: 7, event_type: 'checked_out', notes: '交接' }];
  t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, '/api/v1/admin/bookings/1/events?limit=20&offset=20');
    return json(rows);
  });
  assert.deepEqual(await listBookingEvents(1, { offset: 20 }), rows);
});

test('events reject wrong booking ID, duplicate events, malformed time and notes', async t => {
  for (const response of [[eventRow, eventRow], [{ ...eventRow, booking_id: 2 }],
    [{ ...eventRow, occurred_at: '2030-01-01T01:00:00' }], [{ ...eventRow, notes: {} }]]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(response));
    await assert.rejects(listBookingEvents(1), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('permission is exact, active, and never inferred from successful reads', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json(detail));
  assert.deepEqual(await getAdminBooking(1), detail);
  for (const identity of [undefined, null, admin(['view_rentals']), { ...owner, is_active: false },
    { role: 'Customer', is_active: true, permissions: ['checkout_rentals'] }]) {
    assert.equal(hasRentalPermission(identity, 'checkout_rentals'), false);
    await assert.rejects(performRentalOperation(1, 'checkout', identity), { code: 'permission_denied' });
  }
  assert.equal(hasRentalPermission(admin(['checkout_rentals']), 'return_rentals'), false);
  assert.equal(hasRentalPermission(admin(['return_rentals']), 'checkout_rentals'), false);
  assert.equal(hasRentalPermission(owner, 'checkout_rentals'), true);
  assert.equal(hasRentalPermission(owner, 'return_rentals'), true);
  assert.equal(hasRentalPermission(owner, 'unrelated'), false);
  assert.equal(spy.mock.callCount(), 1);
});

test('operations follow all rental statuses, not merely booking status', () => {
  assert.equal(rentalOperation(detail), 'checkout');
  assert.equal(rentalOperation({ ...detail, rentals: [{ ...detail.rentals[0], status: 'checked_out' }] }), 'return');
  assert.equal(rentalOperation({ ...detail, rentals: [{ ...detail.rentals[0], unit_status: 'maintenance' }] }), null);
  assert.equal(rentalOperation({ ...detail, rentals: [{ ...detail.rentals[0], status: 'returned' }] }), null);
  assert.equal(rentalOperation({ ...detail, rentals: [] }), null);
  assert.equal(rentalOperation({ ...detail, status: 'cancel_requested' }), null);
  assert.equal(rentalOperation({ ...detail, rentals: [detail.rentals[0], { ...detail.rentals[0], status: 'checked_out' }] }), null);
});

for (const [id, operation, permission] of [[10, 'checkout', 'checkout_rentals'], [11, 'return', 'return_rentals']]) {
  test(`${operation} sends bodyless POST and accepts BookingRead rather than AdminBookingRead`, async t => {
    const data = result(id, operation);
    const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
      assert.equal(url, `/api/v1/admin/bookings/${id}/${operation}`);
      assert.equal(options.method, 'POST');
      assert.equal(options.body, undefined);
      assert.equal(options.credentials, 'same-origin');
      assert.equal(options.headers.Authorization, undefined);
      return json(data);
    });
    assert.deepEqual(await performRentalOperation(id, operation, admin([permission])), data);
    assert.equal(spy.mock.callCount(), 1);
    assert.equal(adminWriteBlocked(id), false);
  });
}

for (const [status, code] of [[401, 'authentication_required'], [403, 'permission_denied'],
  [403, 'account_inactive'], [404, 'booking_not_found'], [409, 'booking_payment_not_verified'],
  [409, 'booking_payment_requires_review'], [409, 'invalid_booking_payment'],
  [409, 'booking_not_checkoutable'], [409, 'booking_not_returnable'], [409, 'rental_not_started'],
  [409, 'rental_period_ended'], [409, 'reserved_unit_conflict'], [409, 'invalid_rental_status'],
  [503, 'authentication_unavailable']]) {
  test(`server rejection ${status} ${code} is surfaced without retry`, async t => {
    const spy = t.mock.method(globalThis, 'fetch', async () => reject(code, status));
    await assert.rejects(performRentalOperation(20, 'checkout', owner), error => {
      assert.equal(error.code, code);
      assert.equal(error.status, status);
      assert.equal(error.uncertain, false);
      assert.ok(adminBookingErrorMessage(error));
      return true;
    });
    assert.equal(spy.mock.callCount(), 1);
    assert.equal(adminWriteBlocked(20), false);
  });
}

test('unknown outcome blocks both write operations for this booking but not GET', async t => {
  for (const [i, response] of [
    async () => { throw Error('lost connection'); },
    async () => reject('booking_checkout_conflict', 409),
    async () => reject('booking_return_conflict', 409),
    async () => json(result(999, 'checkout')),
    async () => json(result(34, 'return')),
    async () => new Response('bad gateway', { status: 502 }),
  ].entries()) {
    const id = 30 + i;
    const spy = t.mock.method(globalThis, 'fetch', response);
    await assert.rejects(performRentalOperation(id, 'checkout', owner), { uncertain: true });
    await assert.rejects(performRentalOperation(id, 'checkout', owner), { code: 'operation_blocked' });
    await assert.rejects(performRentalOperation(id, 'return', owner), { code: 'operation_blocked' });
    assert.equal(spy.mock.callCount(), 1);
    spy.mock.restore();
    const read = t.mock.method(globalThis, 'fetch', async () => json({ ...detail, booking_id: id }));
    assert.equal((await getAdminBooking(id)).booking_id, id);
    assert.equal(adminWriteBlocked(id), true);
    read.mock.restore();
  }
});

test('concurrent checkout and return are mutually excluded', async t => {
  let resolve;
  const spy = t.mock.method(globalThis, 'fetch', () => new Promise(done => { resolve = done; }));
  const first = performRentalOperation(40, 'checkout', owner);
  await assert.rejects(performRentalOperation(40, 'return', owner), { code: 'operation_blocked' });
  assert.equal(spy.mock.callCount(), 1);
  resolve(json(result(40, 'checkout')));
  await first;
  assert.equal(adminWriteBlocked(40), false);
});

test('unavailable authentication is not an empty list or valid detail', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => reject('authentication_unavailable', 503));
  await assert.rejects(listAdminBookings(), { code: 'authentication_unavailable' });
  await assert.rejects(getAdminBooking(1), { code: 'authentication_unavailable' });
  await assert.rejects(listBookingEvents(1), { code: 'authentication_unavailable' });
  assert.equal(spy.mock.callCount(), 3);
});
