import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiError, apiErrorMessage, requestJson } from '../src/api/apiClient.js';
import { buildRentalItem, createBooking, estimateHourlyPrice, formatTaipeiTime, getAvailability, taipeiToIso } from '../src/api/rentalApi.js';

const item = { equipment_id: 1, quantity: 2, start_at: '2099-01-10T02:00:00.000Z', end_at: '2099-01-11T02:00:00.000Z' };
const quote = { ...item, total_units: 3, available_quantity: 2, requested_quantity: 2,
  can_rent: true, rental_days: 1, rental_hours: 24, estimated_unit_amount: 1000, daily_rate: 1000, estimated_total_amount: 2000 };
const booking = { booking_id: 1, booking_number: 'BK-TEST', status: 'pending_payment', total_amount: 2200,
  created_at: '2099-01-01T00:00:00Z', payment_deadline_at: '2099-01-01T00:15:00Z',
  rentals: [1, 2].map(rental_id => ({ rental_id, equipment_id: 1, rental_amount: 1100,
    daily_rate_at_booking: 1100, rental_days: 1, rental_hours: 24 })) };
const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } });

test('Taiwan time is converted explicitly regardless of browser time zone', () => {
  assert.equal(taipeiToIso('2099-01-10T10:00'), item.start_at);
  assert.match(formatTaipeiTime(item.start_at), /10:00/);
  assert.deepEqual(buildRentalItem('1', '2099-01-10T10:00', '2099-01-11T10:00', '2'), item);
});

test('invalid local dates, times, quantity and unsafe IDs rejected', () => {
  for (const value of ['', '2099-02-30T10:00', '2099-01-10T24:00', '2099-01-10T10:00Z']) {
    assert.throws(() => taipeiToIso(value));
  }
  for (const quantity of [0, 1001, 1.2, '1e2', true, '']) {
    assert.throws(() => buildRentalItem(1, '2099-01-10T10:00', '2099-01-11T10:00', quantity));
  }
  for (const id of [0, -1, 2 ** 53, '1.0', true]) {
    assert.throws(() => buildRentalItem(id, '2099-01-10T10:00', '2099-01-11T10:00', 1));
  }
  assert.throws(() => buildRentalItem(1, '2099-01-10T10:00', '2099-01-10T10:00', 1));
  assert.throws(() => buildRentalItem(1, '2000-01-10T10:00', '2000-01-11T10:00', 1));
});

test('availability sends proper same-origin GET and query values', async t => {
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    const parsed = new URL(url, 'http://localhost');
    assert.equal(parsed.pathname, '/api/v1/equipment/1/availability');
    assert.equal(parsed.searchParams.get('start_at'), item.start_at);
    assert.equal(parsed.searchParams.get('end_at'), item.end_at);
    assert.equal(parsed.searchParams.get('quantity'), '2');
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.body, undefined);
    return json(quote);
  });
  assert.deepEqual(await getAvailability(item), quote);
});

test('zero stock is a normal result, not an API error', async t => {
  const unavailable = { ...quote, available_quantity: 0, can_rent: false };
  t.mock.method(globalThis, 'fetch', async () => json(unavailable));
  assert.deepEqual(await getAvailability(item), unavailable);
});

test('unsafe or mismatched quote responses fail closed', async t => {
  for (const bad of [{ equipment_id: 2 }, { requested_quantity: 1 }, { can_rent: 'true' },
    { estimated_total_amount: 2 ** 53 }, { rental_hours: 25 }, { estimated_unit_amount: 999 }, { estimated_total_amount: 1999 }, { start_at: item.end_at }, { available_quantity: 0 }]) {
    const spy = t.mock.method(globalThis, 'fetch', async () => json({ ...quote, ...bad }));
    await assert.rejects(getAvailability(item), { code: 'invalid_response' });
    spy.mock.restore();
  }
});

test('booking sends actual contract without client price, identity or permissions', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/v1/bookings');
    assert.equal(options.method, 'POST');
    assert.deepEqual(JSON.parse(options.body), { items: [item] });
    assert.equal(options.headers.Authorization, undefined);
    return json(booking, 201);
  });
  assert.deepEqual(await createBooking([{ ...item, role: 'Owner', total_amount: 0 }]), booking);
  assert.equal(spy.mock.callCount(), 1);
});

test('invalid booking body rejected before fetch', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json(booking, 201));
  for (const items of [[], [item, item], [{ ...item, quantity: 1001 }],
    [{ ...item, quantity: 1000 }, { ...item, equipment_id: 2 }], [{ ...item, start_at: '2099-01-10T10:00' }]]) {
    await assert.rejects(createBooking(items), { code: 'validation_error' });
  }
  assert.equal(spy.mock.callCount(), 0);
});

for (const [status, code] of [[401, 'authentication_required'], [403, 'permission_denied'],
  [403, 'account_inactive'], [404, 'equipment_not_found'], [409, 'insufficient_inventory'],
  [422, 'validation_error'], [503, 'authentication_unavailable']]) {
  test(`booking definite rejection: ${status} ${code}`, async t => {
    const spy = t.mock.method(globalThis, 'fetch', async () => json({ error_code: code, message: 'server' }, status));
    await assert.rejects(createBooking([item]), error => {
      assert.equal(error.code, code);
      assert.equal(error.status, status);
      assert.equal(error.uncertain, false);
      assert.ok(apiErrorMessage(error));
      return true;
    });
    assert.equal(spy.mock.callCount(), 1);
  });
}

test('unexpected failures or malformed success must not be automatically retried', async t => {
  for (const respond of [
    async () => { throw new Error('network'); },
    async () => json({ error_code: 'authentication_unavailable' }, 500),
    async () => json({ error_code: 'booking_conflict' }, 409),
    async () => new Response('<html>bad gateway</html>', { status: 502 }),
    async () => json({ ...booking, booking_id: 2 ** 53 }, 201),
    async () => json({}, 201),
  ]) {
    const spy = t.mock.method(globalThis, 'fetch', respond);
    await assert.rejects(createBooking([item]), error => error instanceof ApiError && error.uncertain);
    assert.equal(spy.mock.callCount(), 1);
    spy.mock.restore();
  }
});

test('timeout and cancellation are distinct and do not retry', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (_url, { signal }) =>
    new Promise((_resolve, reject) => signal.addEventListener('abort', () => reject(new Error('abort')), { once: true })));
  await assert.rejects(requestJson('/api/v1/bookings', { method: 'POST', timeoutMs: 5 }), { code: 'request_timeout', uncertain: true });
  const controller = new AbortController();
  const lookup = getAvailability(item, { signal: controller.signal });
  controller.abort();
  await assert.rejects(lookup, { code: 'request_aborted', uncertain: false });
  assert.equal(spy.mock.callCount(), 2);
});

test('external URLs are refused', async () => {
  await assert.rejects(requestJson('https://example.com/api/'), TypeError);
  await assert.rejects(requestJson('//example.com/api/'), TypeError);
});


test('whole-hour selection and per-unit rounding across midnight', async t => {
  const short = buildRentalItem(1, '2099-01-10T23:00', '2099-01-11T00:00', 2);
  const correct = { ...quote, ...short, rental_days: 1, rental_hours: 1,
    estimated_unit_amount: 42, estimated_total_amount: 84 };
  t.mock.method(globalThis, 'fetch', async () => json(correct));
  assert.deepEqual(await getAvailability(short), correct);
  assert.throws(() => buildRentalItem(1, '2099-01-10T23:30', '2099-01-11T00:30', 2));
  await assert.rejects(getAvailability({ ...short, start_at: '2099-01-10T15:00:00.000001Z' }),
    { code: 'validation_error' });
});

test('hourly booking response does not accept daily amount or inconsistent total', async t => {
  const short = buildRentalItem(1, '2099-01-10T23:00', '2099-01-11T00:00', 2);
  const rentals = booking.rentals.map(r => ({ ...r, daily_rate_at_booking: 1000,
    rental_amount: 42, rental_hours: 1 }));
  const correct = { ...booking, rentals, total_amount: 84 };
  const spy = t.mock.method(globalThis, 'fetch', async () => json(correct, 201));
  assert.deepEqual(await createBooking([short]), correct);
  spy.mock.mockImplementation(async () => json({ ...correct, total_amount: 83 }, 201));
  await assert.rejects(createBooking([short]), { code: 'invalid_response', uncertain: true });
});


test('local trial estimate uses identical integer half-up per-unit rounding', () => {
  for (const [rate, hours, expected] of [[0, 1, 0], [1, 1, 0], [12, 1, 1],
    [1000, 1, 42], [1000, 3, 125], [1000, 25, 1042], [1000, 49, 2042]]) {
    assert.deepEqual(estimateHourlyPrice(rate, hours, 2), {
      rental_hours: hours, estimated_unit_amount: expected, estimated_total_amount: expected * 2,
    });
  }
  assert.equal(estimateHourlyPrice(Number.MAX_SAFE_INTEGER, 24, 2), null);
  assert.equal(estimateHourlyPrice(1000, 0, 1), null);
  assert.equal(estimateHourlyPrice(1000, 1.5, 1), null);
});
