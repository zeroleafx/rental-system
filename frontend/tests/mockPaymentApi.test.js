import test from 'node:test';
import assert from 'node:assert/strict';
import {
  paymentAction, paymentBlocked, payMyBookingMock, myBookingErrorMessage,
} from '../src/api/myBookingsApi.js';

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { 'Content-Type': 'application/json' },
});
const rental = {
  rental_id: 1, equipment_id: 1, equipment_name: '測試相機', daily_rate_at_booking: 1200,
  start_at: '2099-01-10T02:00:00Z', end_at: '2099-01-11T02:00:00Z',
  rental_days: 1, rental_hours: 24, rental_amount: 1200, status: 'pending',
};
const detail = (id, status = 'pending_payment', rentalStatus = 'pending', deadline = '2099-01-01T00:15:00Z') => ({
  booking_id: id, booking_number: `BK-${id}`, total_amount: 1200, status,
  created_at: '2099-01-01T00:00:00Z', payment_deadline_at: deadline,
  rentals: [{ ...rental, status: rentalStatus }],
});
const rejection = (code, status) => json({ error_code: code, message: 'server', details: {} }, status);

test('payment is offered only for unexpired pending bookings with pending rentals', () => {
  assert.equal(paymentAction(detail(1)), true);
  assert.equal(paymentAction(detail(1, 'pending_payment', 'pending', null)), true);
  assert.equal(paymentAction(detail(1, 'confirmed', 'confirmed')), false);
  assert.equal(paymentAction(detail(1, 'expired')), false);
  assert.equal(paymentAction(detail(1, 'pending_payment', 'confirmed')), false);
  assert.equal(paymentAction(detail(1, 'pending_payment', 'pending', '2000-01-01T00:00:00Z')), false);
  assert.equal(paymentAction({ ...detail(1), rentals: [] }), false);
  assert.equal(paymentAction(null), false);
});

test('mock payment POSTs only the outcome and returns the confirmed booking', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/bookings/11/payments/mock');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'same-origin');
    assert.deepEqual(JSON.parse(options.body), { outcome: 'success' });
    return json(detail(11, 'confirmed', 'confirmed'));
  });
  assert.equal((await payMyBookingMock(11, 'success')).status, 'confirmed');
  assert.equal(spy.mock.callCount(), 1);
  assert.equal(paymentBlocked(11), false);
});

test('failed mock payment keeps the booking pending', async t => {
  t.mock.method(globalThis, 'fetch', async () => json(detail(12)));
  assert.equal((await payMyBookingMock(12, 'failure')).status, 'pending_payment');
});

test('invalid input never reaches the server', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json(detail(1)));
  await assert.rejects(payMyBookingMock('x', 'success'), { code: 'invalid_booking_id' });
  await assert.rejects(payMyBookingMock(1, 'maybe'), { code: 'validation_error' });
  assert.equal(spy.mock.callCount(), 0);
});

test('known rejections are definite and do not lock payment', async t => {
  let n = 20;
  for (const [code, status] of [['payment_deadline_passed', 409], ['booking_not_payable', 409],
    ['reserved_unit_unavailable', 409], ['booking_not_found', 404], ['payment_unavailable', 503]]) {
    const id = n++;
    t.mock.method(globalThis, 'fetch', async () => rejection(code, status));
    await assert.rejects(payMyBookingMock(id, 'success'), error => error.code === code && !error.uncertain);
    assert.equal(paymentBlocked(id), false);
    assert.notEqual(myBookingErrorMessage({ code, status }, 'pay'), '操作失敗，請稍後再試。');
  }
});

test('unknown outcome locks further payment attempts in this SPA', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => { throw new TypeError('network'); });
  await assert.rejects(payMyBookingMock(30, 'success'), { uncertain: true });
  assert.equal(paymentBlocked(30), true);
  await assert.rejects(payMyBookingMock(30, 'success'), { code: 'payment_blocked' });
  assert.equal(spy.mock.callCount(), 1);
  assert.match(myBookingErrorMessage({ uncertain: true }, 'pay'), /勿重複付款/);
});

test('unexpected status in a 200 response is treated as uncertain', async t => {
  t.mock.method(globalThis, 'fetch', async () => json(detail(31)));
  await assert.rejects(payMyBookingMock(31, 'success'), { code: 'invalid_response', uncertain: true });
  assert.equal(paymentBlocked(31), true);
});

test('simultaneous payments send only one POST', async t => {
  let release;
  const spy = t.mock.method(globalThis, 'fetch', () => new Promise(resolve => {
    release = () => resolve(json(detail(32, 'confirmed', 'confirmed')));
  }));
  const first = payMyBookingMock(32, 'success');
  await assert.rejects(payMyBookingMock(32, 'success'), { code: 'payment_blocked' });
  release();
  assert.equal((await first).status, 'confirmed');
  assert.equal(spy.mock.callCount(), 1);
});
