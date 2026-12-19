import test from 'node:test';
import assert from 'node:assert/strict';
import {
  hasRentalPermission, rentalOperation, performRentalOperation, cancellationReviewable,
  reviewCancellation, adminWriteBlocked, adminBookingErrorMessage,
} from '../src/api/adminBookingsApi.js';

const rental = {
  rental_id: 2, equipment_id: 3, equipment_name: '測試器材', daily_rate_at_booking: 1000,
  rental_amount: 1000, start_at: '2030-01-02T01:00:00Z', end_at: '2030-01-03T01:00:00Z',
  rental_days: 1, rental_hours: 24, status: 'confirmed',
};
const booking = (id, status, rentalStatus = 'confirmed') => ({
  booking_id: id, booking_number: `BK-${id}`, total_amount: 1000, status,
  created_at: '2030-01-01T00:00:00Z', payment_deadline_at: null,
  rentals: [{ ...rental, status: rentalStatus }],
});
const adminDetail = (id, status, rentalStatus) => ({
  ...booking(id, status, rentalStatus), user_id: 4, username: 'customer',
  rentals: [{ ...rental, status: rentalStatus ?? 'confirmed', unit_id: 5, asset_tag: 'CAM-005', unit_status: 'available' }],
});
const owner = { role: 'Owner', is_active: true, permissions: [] };
const admin = permissions => ({ role: 'Admin', is_active: true, permissions });
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
const reject = (code, status) => json({ error_code: code, message: 'server' }, status);

test('cancel_rentals is a recognized grant; Owner needs no grant', () => {
  assert.equal(hasRentalPermission(admin(['cancel_rentals']), 'cancel_rentals'), true);
  assert.equal(hasRentalPermission(admin(['checkout_rentals']), 'cancel_rentals'), false);
  assert.equal(hasRentalPermission(owner, 'cancel_rentals'), true);
  assert.equal(hasRentalPermission({ ...owner, is_active: false }, 'cancel_rentals'), false);
});

test('only cancel_requested bookings with confirmed rentals are reviewable', () => {
  assert.equal(cancellationReviewable(booking(1, 'cancel_requested')), true);
  assert.equal(cancellationReviewable(booking(1, 'confirmed')), false);
  assert.equal(cancellationReviewable(booking(1, 'cancel_requested', 'checked_out')), false);
  assert.equal(cancellationReviewable({ ...booking(1, 'cancel_requested'), rentals: [] }), false);
});

test('rejected cancellations can still be handed over', () => {
  assert.equal(rentalOperation(adminDetail(1, 'cancel_rejected')), 'checkout');
  assert.equal(rentalOperation(adminDetail(1, 'cancel_rejected', 'checked_out')), 'return');
});

test('checkout of a rejected-cancellation booking accepts its unchanged status', async t => {
  t.mock.method(globalThis, 'fetch', async () => json(booking(40, 'cancel_rejected', 'checked_out')));
  const row = await performRentalOperation(40, 'checkout', owner);
  assert.equal(row.status, 'cancel_rejected');
});

for (const [id, decision, status, rentalStatus] of [[41, 'approve', 'canceled', 'canceled'], [42, 'reject', 'cancel_rejected', 'confirmed']]) {
  test(`${decision} POSTs only the decision and validates the result`, async t => {
    const spy = t.mock.method(globalThis, 'fetch', async (url, options) => {
      assert.equal(url, `/api/v1/admin/bookings/${id}/cancellation`);
      assert.equal(options.method, 'POST');
      assert.deepEqual(JSON.parse(options.body), { decision });
      return json(booking(id, status, rentalStatus));
    });
    assert.equal((await reviewCancellation(id, decision, admin(['cancel_rentals']))).status, status);
    assert.equal(spy.mock.callCount(), 1);
    assert.equal(adminWriteBlocked(id), false);
  });
}

test('missing permission or bad decision never reaches the server', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => json({}));
  await assert.rejects(reviewCancellation(50, 'approve', admin(['view_rentals'])), { code: 'permission_denied' });
  await assert.rejects(reviewCancellation(50, 'refund', owner), { code: 'invalid_operation' });
  await assert.rejects(reviewCancellation(50, 'approve', null), { code: 'permission_denied' });
  assert.equal(spy.mock.callCount(), 0);
});

test('definite conflicts do not lock; unknown outcomes do', async t => {
  t.mock.method(globalThis, 'fetch', async () => reject('refund_unavailable', 409));
  await assert.rejects(reviewCancellation(60, 'approve', owner), error => error.code === 'refund_unavailable' && !error.uncertain);
  assert.equal(adminWriteBlocked(60), false);
  assert.match(adminBookingErrorMessage({ code: 'refund_unavailable' }), /人工處理/);

  t.mock.method(globalThis, 'fetch', async () => json(booking(61, 'cancel_requested')));
  await assert.rejects(reviewCancellation(61, 'reject', owner), { uncertain: true });
  assert.equal(adminWriteBlocked(61), true);
  await assert.rejects(reviewCancellation(61, 'reject', owner), { code: 'operation_blocked' });
});

test('refunding bookings can be approved again to retry the refund', () => {
  assert.equal(cancellationReviewable(booking(1, 'refunding')), true);
});

test('refund refusal and unknown refund outcome are definite and keep the server message', async t => {
  t.mock.method(globalThis, 'fetch', async () => json(
    { error_code: 'refund_failed', message: '綠界拒絕退款，訂單維持取消申請中：R: 訂單狀態錯誤' }, 409));
  await assert.rejects(reviewCancellation(80, 'approve', owner), error => {
    assert.equal(error.uncertain, false);
    assert.match(adminBookingErrorMessage(error), /R: 訂單狀態錯誤/);
    return true;
  });
  assert.equal(adminWriteBlocked(80), false);

  t.mock.method(globalThis, 'fetch', async () => json({ error_code: 'refund_uncertain', message: 'x' }, 503));
  await assert.rejects(reviewCancellation(81, 'approve', owner), error => error.code === 'refund_uncertain' && !error.uncertain);
  assert.equal(adminWriteBlocked(81), false);
  assert.match(adminBookingErrorMessage({ code: 'refund_uncertain' }), /再按一次核准/);
});
