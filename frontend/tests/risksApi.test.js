import test from 'node:test';
import assert from 'node:assert/strict';
import {
  hasRiskPermission, alertChoices, listAlerts, listPolicies,
  listMaintenanceRecords, getRiskAssessment, buildPolicy, buildMaintenanceRecord,
  updateAlert, scanAlerts, savePolicy, deletePolicy, addMaintenanceRecord, riskWriteBlocked, riskErrorMessage, maintenanceReferenceInput, unitStage,
} from '../src/api/risksApi.js';

const owner = { status: 'authenticated', role: 'Owner', permissions: [] };
const admin = (...permissions) => ({ status: 'authenticated', role: 'Admin', permissions });
const reader = admin('view_risks');
const manager = admin('view_risks', 'manage_risks');
const recorder = admin('view_risks', 'manage_risks', 'view_products_inventory', 'update_equipment');
const now = '2026-01-01T00:00:00Z';
const alert = (id = 20, status = 'open') => ({
  alert_id: id, unit_id: 1, rental_id: null, alert_type: 'service_due',
  severity: 'medium', status, message: '保養逾期', created_at: now,
});
const policy = { category: '相機', calendar_days: 90, usage_days: 30, updated_by: 2, updated_at: now };
const model = { equipment_id: 1, name: 'Camera', category: '相機', policy };
const record = (id = 4, unit = 1) => ({
  maintenance_id: id, unit_id: unit, performed_by: 3, serviced_at: now, created_at: now, notes: null,
});
const unknown = { unit_id: 1, equipment_name: 'Camera', asset_tag: 'CAM-1', category: '相機', unit_status: 'maintenance', as_of: now,
  maintenance_id: null, last_serviced_at: null, calendar_days_since_service: null,
  usage_days_since_service: null, recent_damage: null, historical_max_damage: null,
  policy: null, level: null, reasons: [], missing: ['recent_damage'], service_due: false, recommendation: '人工檢查' };
const json = (data, status = 200) => new Response(JSON.stringify(data), { status });
const mock = (t, data, status) => t.mock.method(globalThis, 'fetch', async () => json(data, status));
const error = code => ({ code });
const page = (items, next_cursor = null) => ({ items, next_cursor });

test('risk permission requires authenticated role and exact grants', () => {
  for (const identity of [null, { ...owner, status: 'inactive' }, admin('manage_risks'),
    { ...owner, role: 'Customer' }, { ...owner, status: 'loading' }, { ...owner, status: 'unavailable' }]) {
    for (const action of ['read', 'manage', 'record', 'inventory']) assert.equal(hasRiskPermission(identity, action), false);
  }
  for (const action of ['read', 'manage', 'record', 'inventory']) assert.equal(hasRiskPermission(owner, action), true);
  assert.equal(hasRiskPermission(reader), true);
  assert.equal(hasRiskPermission(reader, 'manage'), false);
  assert.equal(hasRiskPermission(manager, 'manage'), true);
  assert.equal(hasRiskPermission(manager, 'record'), false);
  assert.equal(hasRiskPermission(recorder, 'record'), true);
  assert.equal(hasRiskPermission(admin('view_risks', 'view_products_inventory'), 'inventory'), true);
  assert.equal(hasRiskPermission(admin('view_products_inventory'), 'inventory'), false);
  assert.equal(hasRiskPermission(owner, 'unknown'), false);
});
test('alert transitions are restricted and immutable', () => {
  assert.deepEqual(alertChoices('open'), ['investigating', 'resolved']);
  assert.deepEqual(alertChoices('investigating'), ['resolved']);
  assert.deepEqual(alertChoices('resolved'), []);
  assert.deepEqual(alertChoices('__proto__'), []);
  alertChoices('open').pop();
  assert.equal(alertChoices('open').length, 2);
});
test('filtered alert pages use same-origin no-store GET and exact cursor', async t => {
  const result = page([alert(20), alert(19)], 19);
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/alerts?limit=2&cursor=21&status=open&alert_type=service_due');
    assert.equal(options.method, 'GET');
    assert.equal(options.credentials, 'same-origin');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.body, undefined);
    assert.equal(options.headers.Authorization, undefined);
    return json(result);
  });
  assert.deepEqual(await listAlerts({ limit: 2, cursor: 21, status: 'open', type: 'service_due' }), result);
  assert.equal(spy.mock.callCount(), 1);
});
test('reject invalid filters, pagination and IDs before request', async t => {
  const spy = mock(t, []);
  for (const opts of [{ limit: 0 }, { limit: 101 }, { cursor: 0 }, { cursor: '20' }, { limit: 1.5 }])
    await assert.rejects(listAlerts(opts), error('invalid_pagination'));
  for (const opts of [{ status: 'closed' }, { type: 'prototype' }, ...['HIGH', 'unknown', '__proto__', ' high', null, false].map(severity => ({ severity }))])
    await assert.rejects(listAlerts(opts), error('validation_error'));
  for (const id of ['1.0', '01', '1/2', '', 0, 2 ** 53, true, null]) {
    await assert.rejects(getRiskAssessment(id), error('invalid_unit_id'));
    await assert.rejects(listMaintenanceRecords(id), error('invalid_unit_id'));
  }
  assert.equal(spy.mock.callCount(), 0);
});
test('severity filter combines with existing filters and cursor', async t => {
  const high = { ...alert(20), severity: 'high' };
  const result = page([high], 20);
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/alerts?limit=1&cursor=21&status=open&alert_type=service_due&severity=high');
    assert.equal(options.method, 'GET');
    return json(result);
  });
  assert.deepEqual(await listAlerts({ limit: 1, cursor: 21, status: 'open', type: 'service_due', severity: 'high' }), result);
  assert.equal(spy.mock.callCount(), 1);
});
test('severity must match the response and clearing it preserves legacy rows', async t => {
  const spy = mock(t, page([alert()]));
  await assert.rejects(listAlerts({ severity: 'high' }), error('invalid_response'));
  spy.mock.restore();
  const legacy = page([{ ...alert(), severity: 'legacy' }]);
  const read = t.mock.method(globalThis, 'fetch', async path => {
    assert.equal(path, '/api/v1/alerts?limit=20');
    return json(legacy);
  });
  assert.deepEqual(await listAlerts({ severity: '' }), legacy);
  assert.equal(read.mock.callCount(), 1);
});
test('reject malformed, duplicate, unordered or out-of-filter alert pages', async t => {
  for (const data of [[], page([alert(), alert()]), page([alert(19), alert(20)]),
    page([alert(21)]), page([alert()], 20), page([alert(), alert(19)], 18),
    page([alert(20, 'resolved')]), page([{ ...alert(), alert_type: 'damage' }]),
    page([{ ...alert(), unit_id: null }]), page([{ ...alert(), created_at: '2026-01-01' }])]) {
    const spy = mock(t, data);
    await assert.rejects(listAlerts({ limit: 2, cursor: 21, status: 'open', type: 'service_due' }), error('invalid_response'));
    spy.mock.restore();
  }
  mock(t, page([]));
  assert.deepEqual(await listAlerts(), page([]));
});
test('maintenance history checks exact unit and cursor order', async t => {
  const result = page([record(4), record(3)], 3);
  const spy = t.mock.method(globalThis, 'fetch', async path => {
    assert.equal(path, '/api/v1/equipment-units/1/maintenance-records?limit=2&cursor=5');
    return json(result);
  });
  assert.deepEqual(await listMaintenanceRecords('1', { limit: 2, cursor: 5 }), result);
  spy.mock.restore();
  for (const data of [page([record(4, 2)]), page([record(5)]), page([record(4), record(4)]),
    page([{ ...record(), notes: 'x'.repeat(2001) }])]) {
    const other = mock(t, data);
    await assert.rejects(listMaintenanceRecords(1, { limit: 2, cursor: 5 }), error('invalid_response'));
    other.mock.restore();
  }
});
test('assessment preserves unknown fields and service_due independently', async t => {
  const row = { ...unknown, service_due: true };
  const spy = t.mock.method(globalThis, 'fetch', async path => {
    assert.equal(path, '/api/v1/equipment-units/1/risk-assessment');
    return json(row);
  });
  assert.deepEqual(await getRiskAssessment(1), row);
  spy.mock.restore();
  for (const a of [{ ...unknown, unit_id: 2 }, { ...unknown, level: 'low' }, { ...unknown, recent_damage: 4 },
    { ...unknown, maintenance_id: 4 }, { ...unknown, policy: { ...policy, category: '鏡頭' } },
    { ...unknown, missing: null }, { ...unknown, unit_status: 'broken' }]) {
    const other = mock(t, a);
    await assert.rejects(getRiskAssessment(1), error('invalid_response'));
    other.mock.restore();
  }
});
test('model policies preserve separate models in one category', async t => {
  const second = { ...model, equipment_id: 2, name: 'Camera 2', policy: null };
  const spy = t.mock.method(globalThis, 'fetch', async path => {
    assert.equal(path, '/api/v1/equipment-maintenance-policies');
    return json([model, second]);
  });
  assert.deepEqual(await listPolicies(), [model, second]);
  spy.mock.restore();
  for (const rows of [[model, model], [{ ...model, policy: { ...policy, usage_days: 0 } }], {}]) {
    const other = mock(t, rows);
    await assert.rejects(listPolicies(), error('invalid_response'));
    other.mock.restore();
  }
});
test('policy validation uses bounded strict integers, no identity fields', () => {
  assert.deepEqual(buildPolicy({ calendar_days: '90', usage_days: 30, updated_by: 99 }), { calendar_days: 90, usage_days: 30 });
  for (const value of ['', '01', '1e2', '1.0', true, 0, -1, 1.2, 36501, null])
    assert.throws(() => buildPolicy({ calendar_days: value, usage_days: 1 }), error('invalid_policy'));
});
test('maintenance time is Taiwan time and invalid dates fail', () => {

  assert.deepEqual(buildMaintenanceRecord({ serviced_at: '2026-01-01T08:00', notes: '', performed_by: 9 }),
    { serviced_at: '2026-01-01T00:00:00.000Z', notes: null });
  for (const value of ['2026-02-30T08:00', '2026-01-01T24:00', '2026-01-01T08:00Z', ''])
    assert.throws(() => buildMaintenanceRecord({ serviced_at: value }), error('invalid_service_time_format'));
  assert.throws(() => buildMaintenanceRecord({ serviced_at: '2026-01-01T08:00', notes: 'x'.repeat(2001) }), error('validation_error'));
});
test('forbidden mutations never fetch or lock', async t => {
  const spy = mock(t, {});
  await assert.rejects(updateAlert(alert(), 'resolved', reader), error('permission_denied'));
  await assert.rejects(scanAlerts(reader), error('permission_denied'));
  await assert.rejects(savePolicy(1, policy, reader), error('permission_denied'));
  await assert.rejects(addMaintenanceRecord(unknown, { serviced_at: '2026-01-01T08:00' }, manager), error('permission_denied'));
  await assert.rejects(updateAlert(alert(11, 'resolved'), 'open', owner), error('invalid_status_transition'));
  await assert.rejects(addMaintenanceRecord({ ...unknown, unit_status: 'available' }, {}, owner), error('maintenance_record_not_allowed'));
  for (const id of [0, -1, '1', '相機', null]) await assert.rejects(savePolicy(id, policy, owner), error('invalid_equipment_id'));
  assert.equal(spy.mock.callCount(), 0);
  assert.equal(riskWriteBlocked('scan'), false);
});
test('alert update sends status and expected status, retains definite rejection, locks malformed success', async t => {
  const a = alert(31);
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/alerts/31');
    assert.equal(options.method, 'PATCH');
    assert.deepEqual(JSON.parse(options.body), { status: 'resolved', expected_status: 'open' });
    return json(alert(31, 'resolved'));
  });
  assert.deepEqual(await updateAlert(a, 'resolved', manager), alert(31, 'resolved'));
  spy.mock.restore();
  const reject = mock(t, { error_code: 'invalid_status_transition' }, 409);
  await assert.rejects(updateAlert(a, 'resolved', owner), { code: 'invalid_status_transition', uncertain: false });
  assert.equal(riskWriteBlocked('alert:31'), false);
  reject.mock.restore();
  const malformed = mock(t, alert(32, 'resolved'));
  await assert.rejects(updateAlert(a, 'resolved', owner), { code: 'invalid_response', uncertain: true });
  assert.equal(riskWriteBlocked('alert:31'), true);
  await assert.rejects(updateAlert(a, 'resolved', owner), error('operation_blocked'));
  assert.equal(malformed.mock.callCount(), 1);
});
test('policy mutation addresses an equipment model and never submits identity', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/equipment-maintenance-policies/1');
    assert.equal(options.method, 'PUT');
    assert.deepEqual(JSON.parse(options.body), { calendar_days: 90, usage_days: 30 });
    return json(model);
  });
  assert.deepEqual(await savePolicy(1, { ...policy, updated_by: 123 }, manager), model);
  assert.equal(spy.mock.callCount(), 1);
});
test('policy deletion requires manage permission and a confirmed empty policy', async t => {
  const spy = mock(t, { ...model, policy: null });
  await assert.rejects(deletePolicy(1, reader), error('permission_denied'));
  assert.equal(spy.mock.callCount(), 0);
  assert.equal((await deletePolicy(1, manager)).policy, null);
  assert.equal(spy.mock.calls[0].arguments[0], '/api/v1/equipment-maintenance-policies/1');
  assert.equal(spy.mock.calls[0].arguments[1].method, 'DELETE');
  spy.mock.restore();
  mock(t, { ...model, equipment_id: 77 });
  await assert.rejects(deletePolicy(77, manager), { code: 'invalid_response', uncertain: true });
});
test('maintenance record sends exact time and notes; conflicts are definite', async t => {
  const fields = { serviced_at: '2026-01-01T08:00', notes: '', performed_by: 123 };
  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/equipment-units/1/maintenance-records');
    assert.equal(options.method, 'POST');
    assert.deepEqual(JSON.parse(options.body), { serviced_at: '2026-01-01T00:00:00.000Z', notes: null });
    return json(record());
  });
  assert.deepEqual(await addMaintenanceRecord(unknown, fields, recorder), record());
  spy.mock.restore();
  mock(t, { error_code: 'maintenance_record_conflict' }, 409);
  await assert.rejects(addMaintenanceRecord(unknown, fields, recorder), { code: 'maintenance_record_conflict', uncertain: false });
  assert.equal(riskWriteBlocked('record:1'), false);
});
test('scan requires all three count fields; concurrent or unknown write outcome is locked', async t => {
  let resolve;
  const data = { overdue_created: 0, overlap_created: 2, service_due_created: 3 };
  const spy = t.mock.method(globalThis, 'fetch', (path, options) => {
    assert.equal(path, '/api/v1/alerts/scan');
    assert.equal(options.method, 'POST');
    assert.equal(options.body, undefined);
    return new Promise(r => { resolve = r; });
  });
  const first = scanAlerts(owner);
  await assert.rejects(scanAlerts(owner), error('operation_blocked'));
  resolve(json(data));
  assert.deepEqual(await first, data);
  assert.equal(riskWriteBlocked('scan'), false);
  spy.mock.restore();
  const malformed = mock(t, { overdue_created: 1, overlap_created: 0 });
  await assert.rejects(scanAlerts(owner), { uncertain: true });
  await assert.rejects(scanAlerts(owner), error('operation_blocked'));
  assert.equal(malformed.mock.callCount(), 1);
});
test('network failures on writes remain uncertain; read retry still allowed', async t => {
  const spy = t.mock.method(globalThis, 'fetch', async () => { throw new Error('offline'); });
  await assert.rejects(updateAlert(alert(99), 'resolved', owner), { code: 'network_error', uncertain: true });
  assert.equal(riskWriteBlocked('alert:99'), true);
  assert.match(riskErrorMessage({ uncertain: true }), /不要重複送出/);
  spy.mock.restore();
  mock(t, page([]));
  assert.deepEqual(await listAlerts(), page([]));
});


test('maintenance time does not depend on browser clock', t => {
  t.mock.method(Date, 'now', () =>
    Date.parse('2026-12-10T07:34:27Z'));

  assert.deepEqual(
    buildMaintenanceRecord({
      serviced_at: '2026-12-10T16:14:00',
      notes: ''
    }),
    {
      serviced_at: '2026-12-10T08:14:00.000Z',
      notes: null
    }
  );
});

test('maintenance future time is validated by backend', async t => {
  t.mock.method(Date, 'now', () =>
    Date.parse('2026-12-10T07:34:27Z'));

  const spy = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v1/equipment-units/1/maintenance-records');
    assert.equal(options.method, 'POST');
    assert.deepEqual(JSON.parse(options.body), {
      serviced_at: '2026-12-10T08:14:00.000Z',
      notes: null
    });

    return new Response(
      JSON.stringify({ error_code: 'invalid_service_time' }),
      {
        status: 422,
        headers: { 'Content-Type': 'application/json' }
      }
    );
  });

  await assert.rejects(
    addMaintenanceRecord(
      unknown,
      { serviced_at: '2026-12-10T16:14:00' },
      recorder
    ),
    { code: 'invalid_service_time', uncertain: false }
  );

  assert.equal(spy.mock.callCount(), 1);
  assert.equal(riskWriteBlocked('record:1'), false);
});


test('fresh maintenance reference is Taiwan time, does not round into future or accept a changed cycle', () => {
  const current = { ...unknown, maintenance_cycle: 2, maintenance_started_at: '2026-01-01T00:00:00.900Z' };
  const latest = { ...current, as_of: '2026-01-01T00:00:01.999Z' };
  assert.equal(maintenanceReferenceInput(current, latest), '2026-01-01T08:00:01');
  assert.throws(() => maintenanceReferenceInput(current, { ...latest, as_of: '2026-01-01T00:00:00.999Z' }), error('maintenance_reference_too_early'));
  for (const changed of [{ unit_id: 2 }, { maintenance_cycle: 3 }, { maintenance_started_at: null }, { unit_status: 'available' }])
    assert.throws(() => maintenanceReferenceInput(current, { ...latest, ...changed }), error('maintenance_reference_changed'));
});
test('assessment accepts additive metadata but rejects corrupt or partial metadata', async t => {
  const row = { ...unknown, maintenance_cycle: 1, maintenance_started_at: now };
  const spy = mock(t, row);
  assert.deepEqual(await getRiskAssessment(1), row);
  spy.mock.restore();
  for (const invalid of [{ maintenance_cycle: -1 }, { maintenance_started_at: '2026-01-01T00:00:00' }, { maintenance_cycle: undefined }]) {
    const other = mock(t, { ...row, ...invalid });
    await assert.rejects(getRiskAssessment(1), error('invalid_response'));
    other.mock.restore();
  }
});
test('local format, server time range and rental conflict feedback are distinct', () => {
  assert.match(riskErrorMessage({code:'invalid_service_time_format'}), /格式/);
  assert.match(riskErrorMessage({code:'invalid_service_time', status:422}), /伺服器/);
  assert.match(riskErrorMessage({code:'invalid_service_time', status:409}), /實際租借活動/);
});

test('unit alert query sends the unit and rejects rows of other units', async t => {
  const spy = mock(t, { ...page([alert()]), total: 1 });
  await listAlerts({ unitId: '1', unresolved: true });
  assert.equal(spy.mock.calls[0].arguments[0], '/api/v1/alerts?limit=20&unresolved=true&unit_id=1');
  await assert.rejects(listAlerts({ unitId: '2', unresolved: true }), error('invalid_response'));
  await assert.rejects(listAlerts({ unitId: 'x' }), error('invalid_unit_id'));
});

test('unit stage follows inspection, service, re-inspection and release', () => {
  const at = hour => `2026-01-02T${String(hour).padStart(2, '0')}:00:00Z`;
  const unit = { unit_status: 'maintenance', maintenance_cycle: 2, maintenance_started_at: at(8) };
  const check = (hour, damage_level, cycle = 2) => ({ inspected_at: at(hour), damage_level,
    inspection_result: damage_level >= 2 ? 'failed' : 'passed', maintenance_cycle: cycle });
  const stage = (inspections, serviced = null, service_due = false, row = unit) =>
    unitStage(row, inspections, { last_serviced_at: serviced, service_due });
  assert.equal(stage([], null, false, { ...unit, unit_status: 'available' }), 'available');
  assert.equal(stage([], null, false, { ...unit, unit_status: 'retired' }), 'retired');
  assert.equal(stage([]), 'inspect');
  assert.equal(stage([check(7, 0, 1)]), 'inspect'); // an earlier cycle does not count
  assert.equal(stage([check(9, 0)]), 'release');
  assert.equal(stage([check(9, 0)], null, true), 'service'); // over the service threshold
  assert.equal(stage([check(9, 2)]), 'service');
  assert.equal(stage([{ ...check(9, 1), inspection_result: 'failed' }]), 'service');
  assert.equal(stage([check(10, 0), check(9, 2)]), 'service'); // passing alone is not a repair
  assert.equal(stage([check(9, 2)], at(10)), 'reinspect');
  assert.equal(stage([check(11, 0), check(9, 2)], at(10)), 'release');
  assert.equal(stage([check(11, 3), check(9, 2)], at(10)), 'service');
  assert.equal(stage([check(6, 0, 1)], at(7)), 'inspect'); // serviced before this cycle
});
