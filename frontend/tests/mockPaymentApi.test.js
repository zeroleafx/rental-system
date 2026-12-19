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

import { getPaymentMode, startEcpayCheckout, submitEcpayForm, refreshEcpayPayment } from '../src/api/myBookingsApi.js';

const checkout = id => ({
  action_url: 'https://payment-stage.ecpay.com.tw/Cashier/AioCheckOut/V5',
  fields: { MerchantID: '3002607', MerchantTradeNo: 'RTABC', TotalAmount: '1200',
    CustomField1: String(id), CheckMacValue: 'A'.repeat(64) },
});

test('payment mode is read from the backend and validated', async t => {
  t.mock.method(globalThis, 'fetch', async () => json({ mode: 'ecpay' }));
  assert.equal(await getPaymentMode(), 'ecpay');
  t.mock.method(globalThis, 'fetch', async () => json({ mode: 'paypal' }));
  await assert.rejects(getPaymentMode(), { code: 'invalid_response' });
});

test('ECPay checkout only accepts ECPay hosts and a signed form for this booking', async t => {
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/bookings/70/payments/ecpay');
    assert.equal(options.method, 'POST');
    return json(checkout(70));
  });
  assert.equal((await startEcpayCheckout(70)).fields.MerchantTradeNo, 'RTABC');

  for (const [id, data] of [
    [71, { ...checkout(71), action_url: 'https://evil.example/Cashier/AioCheckOut/V5' }],
    [72, { ...checkout(72), fields: { ...checkout(72).fields, CustomField1: '1' } }],
    [73, { ...checkout(73), fields: { ...checkout(73).fields, CheckMacValue: 'x' } }],
  ]) {
    t.mock.method(globalThis, 'fetch', async () => json(data));
    await assert.rejects(startEcpayCheckout(id), { code: 'invalid_response', uncertain: true });
    assert.equal(paymentBlocked(id), true);
  }
});

test('definite ECPay start rejections do not lock payment', async t => {
  t.mock.method(globalThis, 'fetch', async () => rejection('payment_unavailable', 503));
  await assert.rejects(startEcpayCheckout(74), error => error.code === 'payment_unavailable' && !error.uncertain);
  assert.equal(paymentBlocked(74), false);
});

test('the ECPay form posts every signed field to the checkout URL', () => {
  const created = [];
  let submitted = null;
  const doc = {
    createElement: tag => {
      const el = { tag, children: [], appendChild(child) { this.children.push(child); },
        submit() { submitted = this; }, remove() {} };
      created.push(el);
      return el;
    },
    body: { appendChild() {} },
  };
  const data = checkout(75);
  submitEcpayForm(data, doc);
  assert.equal(submitted.method, 'POST');
  assert.equal(submitted.action, data.action_url);
  assert.deepEqual(Object.fromEntries(submitted.children.map(c => [c.name, c.value])), data.fields);
  assert.ok(submitted.children.every(c => c.type === 'hidden'));
});

test('refresh asks the backend and validates the booking', async t => {
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/bookings/76/payments/ecpay/refresh');
    assert.equal(options.method, 'POST');
    return json(detail(76, 'confirmed', 'confirmed'));
  });
  assert.equal((await refreshEcpayPayment(76)).status, 'confirmed');
});

import { getPaymentSettings, ecpayTestCard } from '../src/api/myBookingsApi.js';

test('stage flag is only true for ECPay stage', async t => {
  t.mock.method(globalThis, 'fetch', async () => json({ mode: 'ecpay', stage: true }));
  assert.deepEqual(await getPaymentSettings(), { mode: 'ecpay', stage: true });
  t.mock.method(globalThis, 'fetch', async () => json({ mode: 'mock', stage: true }));
  assert.deepEqual(await getPaymentSettings(), { mode: 'mock', stage: false });
  t.mock.method(globalThis, 'fetch', async () => json({ mode: 'ecpay', stage: 'yes' }));
  assert.deepEqual(await getPaymentSettings(), { mode: 'ecpay', stage: false });
});

test('test card expiry is always in the future', () => {
  const card = ecpayTestCard(new Date('2026-12-19T00:00:00Z'));
  assert.equal(card.expiry, '12/29');
  assert.equal(card.number, card.display.replaceAll('-', ''));
});

import { openEcpayWindow, notifyEcpayOpener, abandonEcpayPayment, ECPAY_WINDOW } from '../src/api/myBookingsApi.js';

test('ECPay window opens as a named popup and reports a blocked popup as null', () => {
  const calls = [];
  const popup = { document: { title: '', body: { textContent: '' } } };
  const win = { screenX: 0, screenY: 0, outerWidth: 1200, outerHeight: 900,
    open: (...args) => { calls.push(args); return popup; } };
  assert.equal(openEcpayWindow(win), popup);
  assert.equal(calls[0][1], ECPAY_WINDOW);
  assert.match(calls[0][2], /popup,width=520,height=760/);
  assert.match(popup.document.body.textContent, /綠界/);
  assert.equal(openEcpayWindow({ open: () => null }), null);
  assert.equal(openEcpayWindow({ open: () => { throw new Error('blocked'); } }), null);
});

test('ECPay form posts into the popup when a target is given', () => {
  const made = [];
  const doc = {
    body: { appendChild: node => made.push(node) },
    createElement: tag => ({ tag, children: [], appendChild(c) { this.children.push(c); },
      submit() { this.submitted = true; }, remove() { this.removed = true; } }),
  };
  submitEcpayForm({ action_url: 'https://payment-stage.ecpay.com.tw/Cashier/AioCheckOut/V5', fields: { A: '1' } }, doc, ECPAY_WINDOW);
  assert.equal(made[0].target, ECPAY_WINDOW);
  assert.equal(made[0].submitted, true);
  assert.equal(made[0].removed, true);
});

test('popup hands back to its opener only when it is the ECPay window', () => {
  const sent = [];
  let closed = false;
  const opener = { closed: false, postMessage: (data, origin) => sent.push([data, origin]) };
  const win = { name: ECPAY_WINDOW, opener, location: { origin: 'http://127.0.0.1:5173' }, close: () => { closed = true; } };
  assert.equal(notifyEcpayOpener('7', win), true);
  assert.deepEqual(sent, [[{ type: 'ecpay-returned', bookingId: '7' }, 'http://127.0.0.1:5173']]);
  assert.equal(closed, true);
  assert.equal(notifyEcpayOpener('7', { ...win, name: '' }), false);
  assert.equal(notifyEcpayOpener('7', { ...win, opener: null }), false);
});

test('abandon posts to the abandon endpoint', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => json(detail(9, 'pending_payment')));
  assert.equal((await abandonEcpayPayment(9)).status, 'pending_payment');
  assert.match(String(fetch.mock.calls[0].arguments[0]), /\/api\/v1\/bookings\/9\/payments\/ecpay\/abandon$/);
});
