import test from 'node:test';
import assert from 'node:assert/strict';
import {
  PAGE_SIZE, bookingStatusLabel, rentalStatusLabel, parseBookingId, listMyBookings,
  getMyBooking, cancellationAction, cancellationBlocked, cancelMyBooking, myBookingErrorMessage,
} from '../src/api/myBookingsApi.js';

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { 'Content-Type': 'application/json' },
});
const header = {
  booking_id: 1, booking_number: 'BK-TEST', total_amount: 1200, status: 'pending_payment',
  created_at: '2099-01-01T00:00:00Z', payment_deadline_at: '2099-01-01T00:15:00Z',
};
const rental = {
  rental_id: 1, equipment_id: 1, equipment_name: '測試相機', daily_rate_at_booking: 1200,
  start_at: '2099-01-10T02:00:00Z', end_at: '2099-01-11T02:00:00Z',
  rental_days: 1, rental_hours: null, rental_amount: 1200, status: 'pending',
};
const detail = (id = 1, status = 'pending_payment', rentalStatus = 'pending') => ({
  ...header, booking_id: id, status, rentals: [{ ...rental, status: rentalStatus }],
});
const summary = { ...header, rental_count: 1, next_pickup_at: null, next_return_at: null, rebook_equipment_id: 1 };
const rejection = (code, status) => json({ error_code: code, message: 'server', details: {} }, status);

test('my bookings list uses paginated same-origin GET without identity or body', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/bookings/me?limit=20&offset=40');
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.headers.Authorization, undefined);
    assert.equal(options.body, undefined);
    return json([summary]);
  });
  assert.equal(PAGE_SIZE, 20);
  assert.deepEqual(await listMyBookings({ offset: 40 }), [summary]);
  assert.equal(spy.mock.callCount(), 1);
});

test('empty list is a successful response', async t => {
  t.mock.method(globalThis, 'fetch', async () => json([]));
  assert.deepEqual(await listMyBookings(), []);
});

test('invalid pagination or IDs fail before reaching private endpoints', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json([]));
  for (const opts of [{ offset: -1 }, { limit: 0 }, { limit: 101 }, { offset: 2 ** 53 }, { limit: '20' }]) {
    await assert.rejects(listMyBookings(opts), { code: 'invalid_pagination' });
  }
  for (const id of ['1.0', '1/2', '01', '1e2', '', 'me', 0, -1, true, 2 ** 53, null]) {
    await assert.rejects(getMyBooking(id), { code: 'invalid_booking_id' });
    await assert.rejects(cancelMyBooking(id), { code: 'invalid_booking_id' });
  }
  assert.equal(parseBookingId('42'), 42);
  assert.equal(spy.mock.callCount(), 0);
});

test('malformed lists, duplicates, invalid dates and unsafe values fail closed', async t => {
  for (const data of [{ items: [] }, [summary, summary], [{ ...summary, total_amount: 2 ** 53 }],
    [{ ...summary, created_at: '2099-01-01T00:00:00' }], [{ ...summary, rental_count: -1 }]]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(data));
    await assert.rejects(listMyBookings(), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('detail uses the requested booking ID and historical rental prices', async t => {
  const row = detail(42);
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/bookings/42');
    assert.equal(options.method, 'GET');
    assert.equal(options.body, undefined);
    return json(row);
  });
  assert.deepEqual(await getMyBooking('42'), row);
});

test('detail rejects mismatched IDs, invalid rentals and duplicates', async t => {
  for (const row of [detail(2), { ...detail(), rentals: null },
    { ...detail(), rentals: [rental, rental] },
    { ...detail(), rentals: [{ ...rental, end_at: rental.start_at }] },
    { ...detail(), rentals: [{ ...rental, rental_amount: -1 }] }]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json(row));
    await assert.rejects(getMyBooking(1), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('cancellation affordance follows booking and every rental status', () => {
  assert.equal(cancellationAction(detail()), 'cancel');
  assert.equal(cancellationAction(detail(1, 'confirmed', 'confirmed')), 'request');
  for (const status of ['payment_verifying', 'cancel_requested', 'cancel_rejected', 'refunding', 'canceled', 'expired', 'completed', 'unknown']) {
    assert.equal(cancellationAction(detail(1, status)), null);
  }
  for (const status of ['checked_out', 'returned', 'canceled', 'pending', 'unknown']) {
    assert.equal(cancellationAction(detail(1, 'confirmed', status)), null);
  }
  assert.equal(cancellationAction({ ...detail(), rentals: [] }), null);
  assert.equal(cancellationAction({ ...detail(), rentals: [rental, { ...rental, status: 'checked_out' }] }), null);
  assert.equal(bookingStatusLabel('cancel_requested'), '取消申請中');
  assert.equal(rentalStatusLabel('checked_out'), '已借出');
  assert.equal(bookingStatusLabel('toString'), '未知狀態');
  assert.equal(rentalStatusLabel('unknown'), '未知狀態');
});

for (const [id, status, rentalStatus] of [[10, 'canceled', 'canceled'], [11, 'expired', 'canceled'], [12, 'cancel_requested', 'confirmed']]) {
  test(`cancel preserves the backend result: ${status}`, async t => {
    const row = detail(id, status, rentalStatus);
    const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
      assert.equal(path, `/api/v1/bookings/${id}/cancel`);
      assert.equal(options.method, 'POST');
      assert.equal(options.credentials, 'same-origin');
      assert.equal(options.body, undefined);
      return json(row);
    });
    assert.deepEqual(await cancelMyBooking(id), row);
    assert.equal(cancellationBlocked(id), false);
    assert.equal(spy.mock.callCount(), 1);
  });
}

for (const [status, code] of [[401, 'authentication_required'], [403, 'permission_denied'],
  [403, 'account_inactive'], [404, 'booking_not_found'], [409, 'booking_has_no_rentals'],
  [409, 'booking_already_started'], [409, 'invalid_rental_status'], [409, 'payment_requires_review'],
  [409, 'booking_not_cancelable'], [503, 'authentication_unavailable']]) {
  test(`read and cancellation handle definite rejection: ${status} ${code}`, async t => {
    const spy = t.mock.method(globalThis, 'fetch', async () => rejection(code, status));
    await assert.rejects(getMyBooking(20), { code, status, uncertain: false });
    await assert.rejects(cancelMyBooking(20), error => {
      assert.equal(error.code, code);
      assert.equal(error.status, status);
      assert.equal(error.uncertain, false);
      assert.ok(myBookingErrorMessage(error, 'cancel'));
      return true;
    });
    assert.equal(cancellationBlocked(20), false);
    assert.equal(spy.mock.callCount(), 2);
  });
}

test('unknown write outcome locks cancellation in this SPA; GET remains allowed', async t => {
  const responders = [
    async () => { throw new Error('network'); },
    async () => rejection('booking_conflict', 409),
    async () => new Response('Bad Gateway', { status: 502 }),
    async () => json(detail(999, 'canceled', 'canceled')),
    async () => json(detail(34)),
  ];
  for (const [index, respond] of responders.entries()) {
    const id = 30 + index;
    const spy = t.mock.method(globalThis, 'fetch', respond);
    await assert.rejects(cancelMyBooking(id), { uncertain: true });
    assert.equal(cancellationBlocked(id), true);
    await assert.rejects(cancelMyBooking(id), { code: 'cancel_blocked', uncertain: true });
    assert.equal(spy.mock.callCount(), 1);
    spy.mock.restore();
    const lookup = t.mock.method(globalThis, 'fetch', async () => json(detail(id)));
    assert.deepEqual(await getMyBooking(id), detail(id));
    assert.equal(cancellationBlocked(id), true);
    lookup.mock.restore();
  }
});

test('simultaneous cancellation sends only one POST', async t => {
  let release;
  const spy = t.mock.method(globalThis, 'fetch', () => new Promise(resolve => { release = resolve; }));
  const first = cancelMyBooking(40);
  assert.equal(cancellationBlocked(40), true);
  await assert.rejects(cancelMyBooking(40), { code: 'cancel_blocked' });
  assert.equal(spy.mock.callCount(), 1);
  release(json(detail(40, 'canceled', 'canceled')));
  await first;
  assert.equal(cancellationBlocked(40), false);
});

test('aborted read does not retry or lock cancellation', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (_path, { signal }) =>
    new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new Error('abort')), { once: true })));
  const controller = new AbortController();
  const request = getMyBooking(50, { signal: controller.signal });
  controller.abort();
  await assert.rejects(request, { code: 'request_aborted', uncertain: false });
  assert.equal(spy.mock.callCount(), 1);
  assert.equal(cancellationBlocked(50), false);
});
